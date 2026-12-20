"""Universal session MCP server (stdio primary, spec target 2025-11-25).

Same 14 opencode_session_* tools as the Phase-2 plugin, rebuilt for MCP
transports (MCP has no ToolContext, so the current session arrives via an
explicit current_sid param). Phase-1 core (src ro/bounds/redact/fts/search)
plus Phase-2 gates (src curate) are reused verbatim.

Routing honesty for mcpproxy annotation routing:
- read-only tools      -> call_tool_read
- ask-tier writes      -> call_tool_write (+ intent_* fields)
- deny-tier destructive -> call_tool_destructive (+ intent_* fields)

Every output uses flat TOON-friendly keys (sid, mid, ts, role, snip),
is redacted, control-stripped, and hard-capped at 20000 chars.
"""

import json
import os
import sys
import time

_REPO_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))
# SESSORIA_CORE is primary; CHATOP_CORE stays a deprecated fallback.
_SESSORIA_CORE = (os.environ.get("SESSORIA_CORE")
                  or os.environ.get("CHATOP_CORE") or "")
if _SESSORIA_CORE and os.path.isdir(os.path.join(_SESSORIA_CORE, "src")):
    sys.path.insert(0, _SESSORIA_CORE)
else:
    if _SESSORIA_CORE:
        sys.stderr.write("SESSORIA_CORE (or legacy CHATOP_CORE)=%r has no src/;"
                         " using %s\n" % (_SESSORIA_CORE, _REPO_ROOT))
    sys.path.insert(0, _REPO_ROOT)

from fastmcp import FastMCP

from sessoria import bridge as _bridge
from sessoria import cursors as _cursors
from src import curate as _curate
from src import fts as _fts
from src import ro as _ro
from src.bounds import (
    LIMIT_MAX,
    MAX_OUTPUT_CHARS,
    SIDECAR_TTL_SEC,
    cap_json_output,
    cap_output,
    clamp_limit,
    clamp_per_session,
)
from src.bounds import snippet as _snip
from src.redact import redact as _redact
from src.search import search as _core_search

READ_ANNOT = {"readOnlyHint": True, "destructiveHint": False,
              "idempotentHint": True, "openWorldHint": False}
WRITE_ANNOT = {"readOnlyHint": False, "destructiveHint": False,
               "idempotentHint": False, "openWorldHint": True}
DESTROY_ANNOT = {"readOnlyHint": False, "destructiveHint": True,
                 "idempotentHint": False, "openWorldHint": True}

TEXT_LIMIT_MAX = 20
OTHER_LIMIT_MAX = 50
SENSITIVITIES = ("public", "internal", "private", "unknown")
ORDER = "dry_run -> fork (new UUID) -> update (skip-if-unchanged) -> explicit overwrite"

mcp = FastMCP("sessoria")


# ---------------- shared helpers ----------------

def _out(payload):
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    return cap_json_output(_bridge.strip_controls(_redact(text)))


def _err(exc):
    return cap_output(_bridge.strip_controls(_redact("error: %s" % exc)))


def _resolve(sid, current_sid):
    resolved = _curate.resolve_sid(sid, current_sid or "")
    if not resolved:
        raise ValueError("pass sid or current_sid (MCP has no ToolContext)")
    return _bridge.check_id(resolved, "sid")


def _sensitivity(value):
    if (value or "private") not in SENSITIVITIES:
        raise ValueError(
            "intent_data_sensitivity must be public|internal|private|unknown")
    return value or "private"


def _need_reason(intent_reason):
    if not str(intent_reason or "").strip():
        raise _curate.NeedsConfirm("intent_reason required to execute (routing gate)")


def _busy_guard(sid):
    _curate.assert_not_busy(_bridge.status_map(), sid)


def _part_text(part):
    ptype = part.get("type")
    if ptype in ("text", "reasoning"):
        return part.get("text", "")
    if ptype == "tool":
        state = part.get("state", {}) or {}
        return "tool:%s %s" % (part.get("name") or part.get("tool", ""),
                               json.dumps(state.get("input", {}),
                                          ensure_ascii=False))
    if ptype == "patch":
        return "[patch] %s" % json.dumps(part, ensure_ascii=False)[:300]
    return json.dumps(part, ensure_ascii=False)[:300]


PARTS_EMPTY = ("no parts stored for this message (session_part is empty); "
               "part-level edits unavailable")
PART_PAGE_MAX = 200


def _parts_required(mid):
    """Part-level edits need materialised session_part rows for THIS message."""
    sql = ("SELECT 1 FROM %s WHERE message_id=? LIMIT 1" % _ro.T_PART)
    _ro.assert_select_only(sql)
    con = _ro.open_ro()
    try:
        if con.execute(sql, (mid,)).fetchone() is None:
            raise ValueError(PARTS_EMPTY)
    finally:
        con.close()


def _parse_parts(rows, total):
    """([(ordinal, part)], total, truncated) from raw session_part rows."""
    out = []
    for ordinal, raw in rows[:PART_PAGE_MAX]:
        try:
            out.append((ordinal, json.loads(raw)))
        except Exception:
            continue
    return out, total, total > len(out)


def _count_parts(con, mids):
    """{message_id: row_count} for a page of messages (one grouped query)."""
    if not mids:
        return {}
    marks = ",".join("?" * len(mids))
    sql = ("SELECT message_id, COUNT(*) FROM %s WHERE message_id IN (%s) "
           "GROUP BY message_id" % (_ro.T_PART, marks))
    _ro.assert_select_only(sql)
    return {row[0]: int(row[1])
            for row in con.execute(sql, tuple(mids)).fetchall()}


def _message_parts(con, mid, info):
    """Parts for one message: ([(ordinal, part)], total, truncated).

    Prefers materialised session_part rows; when none exist for this message
    (v2 stores parts inline), falls back to session_message.data.
    """
    sql_p = ("SELECT ordinal, data FROM %s WHERE message_id=? "
             "ORDER BY ordinal ASC LIMIT %d" % (_ro.T_PART, PART_PAGE_MAX))
    _ro.assert_select_only(sql_p)
    rows = con.execute(sql_p, (mid,)).fetchall()
    if rows:
        total = _count_parts(con, [mid]).get(mid, len(rows))
        return _parse_parts(rows, total)
    parts = _ro.message_parts(info)
    return parts, len(parts), False


def _message_parts_bulk(con, mids):
    """{mid: (parts, total, truncated)} for a page in two queries total."""
    if not mids:
        return {}
    marks = ",".join("?" * len(mids))
    sql = ("SELECT message_id, ordinal, data FROM %s WHERE message_id IN (%s) "
           "ORDER BY message_id ASC, ordinal ASC" % (_ro.T_PART, marks))
    _ro.assert_select_only(sql)
    rows = con.execute(sql, tuple(mids)).fetchall()
    totals = _count_parts(con, mids)
    grouped = {}
    for mid, ordinal, raw in rows:
        bucket = grouped.setdefault(mid, [])
        if len(bucket) < PART_PAGE_MAX:
            bucket.append((ordinal, raw))
    return {mid: _parse_parts(grouped[mid], totals.get(mid, len(grouped[mid])))
            for mid in mids if mid in grouped}


def _preview(tool, target, sid):
    return _curate.dry_run_preview(tool, target, session_id=sid)


# ---------------- read-only logic (call_tool_read) ----------------

def logic_list(search=None, limit=10, cursor=None, db_path=None):
    """List sessions newest-first with opaque cursor paging (live RO read).

    db_path is a per-call RO override; None = default live DB. No state kept.
    """
    t0 = time.time()
    page_size = min(clamp_limit(limit), TEXT_LIMIT_MAX)
    offset = _cursors.decode_cursor(cursor)
    sql = ("SELECT id, title, directory, time_updated FROM %s"
           % _ro.T_SESSION
           + (" WHERE title LIKE ? ESCAPE '\\'" if search else "")
           + " ORDER BY time_updated DESC LIMIT ? OFFSET ?")
    _ro.assert_select_only(sql)
    params = []
    if search:
        esc = (str(search)[:200].replace("\\", "\\\\")
               .replace("%", "\\%").replace("_", "\\_"))
        params.append("%" + esc + "%")
    params.extend([page_size + 1, offset])
    con = _ro.open_ro(db_path)
    try:
        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()
    hits = [{"sid": r[0], "title": _snip(r[1] or "", 120),
             "ts": r[3] or 0, "dir": r[2] or ""} for r in rows[:page_size]]
    more = len(rows) > page_size
    payload = {"hits": hits, "ms": int((time.time() - t0) * 1000), "fresh": True}
    if more:
        payload["nextCursor"] = _cursors.encode_cursor(offset + page_size)
    return _out(payload)


def logic_search(query, mode="auto", limit=10, per_session=3, cursor=None,
                 db_path=None):
    """FTS5 sidecar search with LIKE fallback; scope prefixes supported.

    db_path is a per-call RO override; its FTS index is isolated per DB.
    """
    _bridge.check_query(query)
    if mode not in ("auto", "fts", "like", "title"):
        raise ValueError("mode must be auto|fts|like|title")
    limit = min(clamp_limit(limit), TEXT_LIMIT_MAX)
    per_session = clamp_per_session(per_session)
    offset = _cursors.decode_cursor(cursor)
    # Fetch one page ahead so nextCursor reflects real remaining hits; the
    # core caps at LIMIT_MAX, which bounds the reachable paging window.
    fetch = min(offset + limit + 1, LIMIT_MAX)
    res = _core_search(query, limit=fetch, mode=mode,
                         per_session=per_session, ensure_sidecar=True,
                         db_path=db_path)
    sc = _fts.sidecar_for(db_path)
    rows = res["hits"]
    page = rows[offset:offset + limit]
    end = offset + len(page)
    nxt = _cursors.encode_cursor(end) if end < len(rows) else None
    payload = {"hits": page, "mode": res["mode"], "ms": res["ms"],
               "fresh": _fts.is_fresh(sidecar=sc), "ttl": SIDECAR_TTL_SEC,
               "db_path": db_path or _ro.default_db_path()}
    if nxt:
        payload["nextCursor"] = nxt
    return _out(payload)


def logic_read(sid=None, messageID=None, force=False, current_sid=None,
               db_path=None):
    """Read one message with bounded parts; compaction skipped w/o force."""
    rsid = _resolve(sid, current_sid)
    mid = _bridge.check_id(messageID or "", "messageID")
    sql_m = ("SELECT id, type, time_created, data FROM %s"
             " WHERE id=? AND session_id=?" % _ro.T_MESSAGE)
    _ro.assert_select_only(sql_m)
    con = _ro.open_ro(db_path)
    try:
        row = con.execute(sql_m, (mid, rsid)).fetchone()
        if row is None:
            raise ValueError("message not found: %s" % mid)
        info = json.loads(row[3])
        parts, total, truncated = _message_parts(con, mid, info)
    finally:
        con.close()
    out_parts = []
    for ordinal, pdata in parts:
        if pdata.get("type") == "compaction" and not force:
            continue
        out_parts.append({"id": "%s:%s" % (mid, ordinal),
                          "ordinal": ordinal,
                          "type": pdata.get("type", "?"),
                          "text": _snip(_part_text(pdata), 4000)})
    clock = info.get("time", {}) or {}
    return _out({"sid": rsid, "mid": mid,
                 "role": _ro.message_role(row[1], info),
                 "ts": clock.get("created") or row[2] or 0,
                 "parts": out_parts, "partsShown": len(out_parts),
                 "partsTotal": total, "partsTruncated": truncated})


def logic_info(sid=None, current_sid=None, db_path=None):
    """Session metadata read (title, timestamps, parent, revert, summary)."""
    rsid = _resolve(sid, current_sid)
    sql = ("SELECT id, title, directory, parent_id, revert, time_created,"
           " time_updated FROM %s WHERE id=?" % _ro.T_SESSION)
    _ro.assert_select_only(sql)
    con = _ro.open_ro(db_path)
    try:
        row = con.execute(sql, (rsid,)).fetchone()
    finally:
        con.close()
    if row is None:
        raise ValueError("session not found: %s" % rsid)
    rev = row[4]
    rev_text = ""
    if rev:
        rev_text = _snip(str(rev), 300)
    return _out({"sid": row[0], "title": row[1], "dir": row[2] or "",
                 "parentID": row[3], "revert": rev_text or None,
                 "ts": row[6] or 0})


def logic_transcript(sid=None, limit=10, cursor=None, force=False,
                     current_sid=None, db_path=None):
    """Bounded transcript newest-first; compaction skipped unless force."""
    rsid = _resolve(sid, current_sid)
    page_size = min(clamp_limit(limit), TEXT_LIMIT_MAX)
    offset = _cursors.decode_cursor(cursor)
    sql = ("SELECT id, type, time_created, data FROM %s WHERE session_id=?"
           " ORDER BY time_created DESC LIMIT ? OFFSET ?" % _ro.T_MESSAGE)
    _ro.assert_select_only(sql)
    con = _ro.open_ro(db_path)
    try:
        rows = con.execute(sql, (rsid, page_size + 1, offset)).fetchall()
        parsed, skipped = [], []
        for mid, mtype, created, mraw in rows[:page_size]:
            try:
                parsed.append((mid, mtype, created, json.loads(mraw)))
            except Exception:
                skipped.append(mid)
        # One parts query for the whole page (no per-message N+1).
        bulk = _message_parts_bulk(con, [row[0] for row in parsed])
        msgs = []
        for mid, mtype, created, info in parsed:
            fallback = _ro.message_parts(info)
            parts, _total, truncated = bulk.get(
                mid, (fallback, len(fallback), False))
            pout = []
            for ordinal, pdata in parts:
                if pdata.get("type") == "compaction" and not force:
                    continue
                pout.append({"ordinal": ordinal,
                             "type": pdata.get("type", "?"),
                             "text": _snip(_part_text(pdata), 160)})
            clock = info.get("time", {}) or {}
            msg = {"sid": rsid, "mid": mid,
                   "ts": clock.get("created") or created or 0,
                   "role": _ro.message_role(mtype, info), "parts": pout}
            if truncated:
                msg["partsTruncated"] = True
            msgs.append(msg)
    finally:
        con.close()
    payload = {"sid": rsid, "messages": msgs}
    if skipped:
        payload["skipped"] = skipped[:20]
        payload["skippedCount"] = len(skipped)
    if len(rows) > page_size:
        payload["nextCursor"] = _cursors.encode_cursor(offset + page_size)
    return _out(payload)


# ---------------- ask-tier logic (call_tool_write) ----------------

def _ask_gate(tool, target, sid, confirm, intent_reason, sensitivity):
    _curate.gate_execute(tool, confirm=bool(confirm), target=target,
                         session_id=sid)
    _sensitivity(sensitivity)
    _need_reason(intent_reason)
    _busy_guard(sid)
    return True


def logic_fork(sid=None, messageID=None, confirm=False, current_sid=None,
               intent_reason="", intent_data_sensitivity="private"):
    """Fork preview by default; confirm executes via serve bridge."""
    rsid = _resolve(sid, current_sid)
    target = {"sessionID": rsid}
    if messageID:
        target["messageID"] = _bridge.check_id(messageID, "messageID")
    try:
        _ask_gate("opencode_session_fork", target, rsid, confirm,
                  intent_reason, intent_data_sensitivity)
    except _curate.NeedsConfirm as exc:
        if not confirm:
            return _preview("opencode_session_fork", target, rsid)
        return _err(exc)
    body = _curate.fork_payload(messageID)
    created = _bridge.bridge_call("POST", "/api/session/%s/fork" % rsid, body)
    inner = created.get("text", created)
    if isinstance(inner, dict):
        return _out({"forked": {"sid": inner.get("id", inner),
                                "title": inner.get("title", "")}, "from": rsid})
    return _out({"forked": {"sid": str(inner)}, "from": rsid})


def logic_rename(sid=None, title=None, confirm=False, current_sid=None,
                 intent_reason="", intent_data_sensitivity="private"):
    """Rename preview by default; confirm PATCHes title (skip-if-unchanged)."""
    rsid = _resolve(sid, current_sid)
    target = {"sessionID": rsid, "title": str(title or "")[:200]}
    try:
        _ask_gate("opencode_session_rename", target, rsid, confirm,
                  intent_reason, intent_data_sensitivity)
    except _curate.NeedsConfirm as exc:
        if not confirm:
            return _preview("opencode_session_rename", target, rsid)
        return _err(exc)
    if not target["title"].strip():
        return _err(ValueError("title must be non-empty"))
    current = _bridge.bridge_call("GET", "/api/session/%s" % rsid)
    inner = current.get("text", current)
    if isinstance(inner, dict) and inner.get("title") == target["title"]:
        return _out({"skipped": "unchanged", "sid": rsid})
    _bridge.bridge_call("PATCH", "/api/session/%s" % rsid, {"title": target["title"]})
    return _out({"renamed": {"sid": rsid, "title": target["title"]}})


def logic_part_update(sid=None, messageID=None, partID=None, text=None,
                      confirm=False, current_sid=None, intent_reason="",
                      intent_data_sensitivity="private"):
    """Text-part update; dry_run shows preview, confirm PATCHes full part."""
    rsid = _resolve(sid, current_sid)
    mid = _bridge.check_id(messageID or "", "messageID")
    _parts_required(mid)
    pid = _bridge.check_id(partID or "", "partID")
    target = {"sessionID": rsid, "messageID": mid, "partID": pid}
    try:
        _ask_gate("opencode_session_part_update", target, rsid, confirm,
                  intent_reason, intent_data_sensitivity)
    except _curate.NeedsConfirm as exc:
        if not confirm:
            prev = dict(target)
            prev["newTextPreview"] = _snip(str(text or ""), 300)
            return _preview("opencode_session_part_update", prev, rsid)
        return _err(exc)
    msg = _bridge.bridge_call("GET", "/api/session/%s/message/%s" % (rsid, mid))
    inner = msg.get("text", msg)
    parts = inner.get("parts", []) if isinstance(inner, dict) else []
    part = next((p for p in parts if p.get("id") == pid), None)
    if part is None:
        return _err(ValueError("part not found: %s" % pid))
    if part.get("type") != "text":
        return _err(ValueError("only text parts supported"))
    if part.get("text") == text:
        return _out({"skipped": "unchanged", "sid": rsid,
                     "mid": mid, "partID": pid})
    updated = _bridge.bridge_call(
        "PATCH", "/api/session/%s/message/%s/part/%s" % (rsid, mid, pid),
        dict(part, text=text))
    inner2 = updated.get("text", updated)
    done_id = inner2.get("id", pid) if isinstance(inner2, dict) else pid
    return _out({"updated": {"sid": rsid, "partID": done_id}})


def _bounded_items(items, budget=3000):
    """Keep whole items until budget; summarise the rest with a _snip marker."""
    out, used = [], 0
    for i, item in enumerate(items):
        text = json.dumps(item, ensure_ascii=False)
        if used + len(text) > budget:
            out.append({"_snip": _snip(text, 200),
                        "_omitted": len(items) - i})
            return out, True
        out.append(item)
        used += len(text)
    return out, False


def logic_todo_update(sid=None, todos=None, confirm=False, current_sid=None,
                      intent_reason="", intent_data_sensitivity="private"):
    """Todo change; serve has GET only, so confirm returns approved payload."""
    rsid = _resolve(sid, current_sid)
    try:
        parsed = json.loads(todos or "")
    except Exception:
        return _err(ValueError("todos must be a JSON array"))
    if not isinstance(parsed, list):
        return _err(ValueError("todos must be a JSON array"))
    for item in parsed:
        if not isinstance(item, dict) or not str(item.get("content", "")).strip():
            return _err(ValueError("each todo needs a content string"))
    target = {"sessionID": rsid, "todos": parsed}
    try:
        _ask_gate("opencode_session_todo_update", target, rsid, confirm,
                  intent_reason, intent_data_sensitivity)
    except _curate.NeedsConfirm as exc:
        if not confirm:
            try:
                current = _bridge.bridge_call("GET", "/api/session/%s/todo" % rsid)
            except Exception as exc2:
                current = {"error": str(exc2)[:200]}
            bounded, cut = _bounded_items(parsed)
            prev = {"sessionID": rsid, "todos": bounded,
                    "todosTruncated": cut, "current": current}
            return _preview("opencode_session_todo_update", prev, rsid)
        return _err(exc)
    return _out({"approved": True,
                 "note": "no serve write endpoint for todos — apply payload"
                         " with the builtin todo tool",
                 "sid": rsid, "todos": parsed})


# ---------------- deny-tier logic (call_tool_destructive) ----------------

def _deny(tool, target, sid, confirm_hash, intent_reason, sensitivity,
          backup_fn, run_fn, current_sid=None, allow_no_backup=False,
          backup_scope="message snapshot", partial_backup=False,
          ack_partial_backup=False):
    if current_sid and sid == current_sid and tool == "opencode_session_remove":
        return _err(ValueError("refusing to delete the current session"))
    try:
        _curate.gate_execute(tool, confirmHash=confirm_hash, target=target,
                             session_id=sid)
    except _curate.Denied as exc:
        if not confirm_hash:
            return _preview(tool, target, sid)
        return _err(exc)
    backup_text = ""
    try:
        _sensitivity(sensitivity)
        _need_reason(intent_reason)
        _busy_guard(sid)
        if partial_backup and not ack_partial_backup:
            return _err(ValueError(
                "partial backup (%s) requires ackPartialBackup=true"
                % backup_scope))
        try:
            backup_text = _curate.export_backup(
                tool.split("opencode_session_")[-1], backup_fn())
        except Exception as exc:
            if not allow_no_backup:
                # Fail closed: never run a destructive op without its backup.
                return _err(ValueError(
                    "backup failed: %s; refusing destructive op "
                    "(pass allowNoBackup=true to override)" % exc))
            backup_text = ("backup-failed: %s (proceeding: allowNoBackup=true)"
                           % exc)
        result = run_fn()
        inner = result.get("text", result) if isinstance(result, dict) else result
        return _out({"executed": tool.split("opencode_session_")[-1],
                     "target": target, "result": inner,
                     "export_backup": backup_text[:2000],
                     "export_backup_note": backup_scope,
                     "order": ORDER})
    except Exception as exc:
        # A destructive step failed after the backup: keep the backup in the
        # error payload so the caller can still restore.
        payload = {"failed": tool.split("opencode_session_")[-1],
                   "target": target, "error": str(exc), "order": ORDER}
        if backup_text:
            payload["export_backup"] = backup_text[:2000]
            payload["export_backup_note"] = backup_scope
        return _out(payload)


def logic_message_remove(sid=None, messageID=None, confirmHash=None,
                         current_sid=None, intent_reason="",
                         intent_data_sensitivity="private",
                         allowNoBackup=False):
    """Delete a message (deny by default; hash plus backup required)."""
    rsid = _resolve(sid, current_sid)
    mid = _bridge.check_id(messageID or "", "messageID")
    target = {"sessionID": rsid, "messageID": mid}
    return _deny("opencode_session_message_remove", target, rsid, confirmHash,
                 intent_reason, intent_data_sensitivity,
                 lambda: _bridge.bridge_call("GET",
                                            "/api/session/%s/message/%s" % (rsid, mid)),
                 lambda: _bridge.bridge_call("DELETE",
                                            "/api/session/%s/message/%s" % (rsid, mid)),
                 allow_no_backup=allowNoBackup)


def logic_part_remove(sid=None, messageID=None, partID=None, confirmHash=None,
                      current_sid=None, intent_reason="",
                      intent_data_sensitivity="private", allowNoBackup=False):
    """Delete a part (deny by default; hash plus backup required)."""
    rsid = _resolve(sid, current_sid)
    mid = _bridge.check_id(messageID or "", "messageID")
    _parts_required(mid)
    pid = _bridge.check_id(partID or "", "partID")
    target = {"sessionID": rsid, "messageID": mid, "partID": pid}
    return _deny("opencode_session_part_remove", target, rsid, confirmHash,
                 intent_reason, intent_data_sensitivity,
                 lambda: _bridge.bridge_call("GET",
                                            "/api/session/%s/message/%s" % (rsid, mid)),
                 lambda: _bridge.bridge_call(
                     "DELETE",
                     "/api/session/%s/message/%s/part/%s" % (rsid, mid, pid)),
                 allow_no_backup=allowNoBackup)


def logic_revert(sid=None, messageID=None, partID=None, confirmHash=None,
                 current_sid=None, intent_reason="",
                 intent_data_sensitivity="private", allowNoBackup=False):
    """Revert session to a message (deny by default; hash required)."""
    rsid = _resolve(sid, current_sid)
    mid = _bridge.check_id(messageID or "", "messageID")
    target = {"sessionID": rsid, "messageID": mid}
    if partID:
        target["partID"] = _bridge.check_id(partID, "partID")
    return _deny("opencode_session_revert", target, rsid, confirmHash,
                 intent_reason, intent_data_sensitivity,
                 lambda: _bridge.bridge_call("GET",
                                            "/api/session/%s/message/%s" % (rsid, mid)),
                 lambda: _bridge.bridge_call("POST", "/api/session/%s/revert" % rsid,
                                            target),
                 allow_no_backup=allowNoBackup)


def logic_unrevert(sid=None, confirmHash=None, current_sid=None,
                   intent_reason="", intent_data_sensitivity="private",
                   allowNoBackup=False):
    """Restore reverted messages (deny by default; hash required)."""
    rsid = _resolve(sid, current_sid)
    target = {"sessionID": rsid}
    return _deny("opencode_session_unrevert", target, rsid, confirmHash,
                 intent_reason, intent_data_sensitivity,
                 lambda: _bridge.bridge_call("GET", "/api/session/%s" % rsid),
                 lambda: _bridge.bridge_call("POST",
                                            "/api/session/%s/unrevert" % rsid, {}),
                 allow_no_backup=allowNoBackup)


def logic_remove(sid=None, confirmHash=None, current_sid=None,
                 intent_reason="", intent_data_sensitivity="private",
                 allowNoBackup=False, ackPartialBackup=False):
    """Delete a whole session (deny by default; never the current one).

    The serve backup is deliberately partial (first 20 messages): pass
    ackPartialBackup=true to proceed. allowNoBackup=true overrides a failed
    backup; without it the delete is refused.
    """
    rsid = _resolve(sid, current_sid)
    target = {"sessionID": rsid}
    return _deny("opencode_session_remove", target, rsid, confirmHash,
                 intent_reason, intent_data_sensitivity,
                 lambda: _bridge.bridge_call(
                     "GET", "/api/session/%s/message?limit=20" % rsid),
                 lambda: _bridge.bridge_call("DELETE", "/api/session/%s" % rsid),
                 current_sid=current_sid,
                 allow_no_backup=allowNoBackup,
                 backup_scope="partial: first 20 messages",
                 partial_backup=True,
                 ack_partial_backup=ackPartialBackup)


# ---------------- tool registration ----------------

@mcp.tool(annotations=READ_ANNOT)
def opencode_session_list(search: str | None = None, limit: int = 10,
                          cursor: str | None = None,
                          db_path: str | None = None) -> str:
    """List sessions newest-first, title filter, bounded paging. Read-only.
    db_path: per-call RO DB override (None = default live DB)."""
    try:
        return logic_list(search=search, limit=limit, cursor=cursor,
                          db_path=db_path)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=READ_ANNOT)
def opencode_session_search(query: str, mode: str = "auto", limit: int = 10,
                            per_session: int = 3,
                            cursor: str | None = None,
                            db_path: str | None = None) -> str:
    """FTS search over history. Scopes: user:/assistant:/thought:/patch:/tool:.
    db_path: per-call RO DB override (None = default live DB)."""
    try:
        return logic_search(query=query, mode=mode, limit=limit,
                            per_session=per_session, cursor=cursor,
                            db_path=db_path)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=READ_ANNOT)
def opencode_session_read(sid: str | None = None, messageID: str | None = None,
                          force: bool = False,
                          current_sid: str | None = None,
                          db_path: str | None = None) -> str:
    """Read one message with parts, bounded and redacted. Read-only.
    db_path: per-call RO DB override (None = default live DB)."""
    try:
        return logic_read(sid=sid, messageID=messageID, force=force,
                          current_sid=current_sid, db_path=db_path)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=READ_ANNOT)
def opencode_session_info(sid: str | None = None,
                          current_sid: str | None = None,
                          db_path: str | None = None) -> str:
    """Session metadata read. Use sid or current_sid for this session.
    db_path: per-call RO DB override (None = default live DB)."""
    try:
        return logic_info(sid=sid, current_sid=current_sid, db_path=db_path)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=READ_ANNOT)
def opencode_session_transcript(sid: str | None = None, limit: int = 10,
                                cursor: str | None = None, force: bool = False,
                                current_sid: str | None = None,
                                db_path: str | None = None) -> str:
    """Bounded transcript newest-first. Compaction skipped w/o force.
    db_path: per-call RO DB override (None = default live DB)."""
    try:
        return logic_transcript(sid=sid, limit=limit, cursor=cursor,
                                force=force, current_sid=current_sid,
                                db_path=db_path)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=WRITE_ANNOT)
def opencode_session_fork(sid: str | None = None, messageID: str | None = None,
                          confirm: bool = False,
                          current_sid: str | None = None,
                          intent_reason: str = "",
                          intent_data_sensitivity: str = "private") -> str:
    """Fork at a message. Dry_run preview; confirm executes a new UUID fork."""
    try:
        return logic_fork(sid=sid, messageID=messageID, confirm=confirm,
                          current_sid=current_sid, intent_reason=intent_reason,
                          intent_data_sensitivity=intent_data_sensitivity)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=WRITE_ANNOT)
def opencode_session_rename(sid: str | None = None, title: str = "",
                            confirm: bool = False,
                            current_sid: str | None = None,
                            intent_reason: str = "",
                            intent_data_sensitivity: str = "private") -> str:
    """Rename title. Dry_run preview; confirm updates skip-if-unchanged."""
    try:
        return logic_rename(sid=sid, title=title, confirm=confirm,
                            current_sid=current_sid, intent_reason=intent_reason,
                            intent_data_sensitivity=intent_data_sensitivity)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=WRITE_ANNOT)
def opencode_session_part_update(sid: str | None = None,
                                 messageID: str | None = None,
                                 partID: str | None = None, text: str = "",
                                 confirm: bool = False,
                                 current_sid: str | None = None,
                                 intent_reason: str = "",
                                 intent_data_sensitivity: str = "private") -> str:
    """Update a text part. Dry_run preview; confirm PATCHes the full part."""
    try:
        return logic_part_update(sid=sid, messageID=messageID, partID=partID,
                                 text=text, confirm=confirm,
                                 current_sid=current_sid,
                                 intent_reason=intent_reason,
                                 intent_data_sensitivity=intent_data_sensitivity)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=WRITE_ANNOT)
def opencode_session_todo_update(sid: str | None = None, todos: str = "[]",
                                 confirm: bool = False,
                                 current_sid: str | None = None,
                                 intent_reason: str = "",
                                 intent_data_sensitivity: str = "private") -> str:
    """Todo change as JSON array. Confirm returns payload for builtin todo."""
    try:
        return logic_todo_update(sid=sid, todos=todos, confirm=confirm,
                                 current_sid=current_sid,
                                 intent_reason=intent_reason,
                                 intent_data_sensitivity=intent_data_sensitivity)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=DESTROY_ANNOT)
def opencode_session_message_remove(sid: str | None = None,
                                    messageID: str | None = None,
                                    confirmHash: str | None = None,
                                    current_sid: str | None = None,
                                    intent_reason: str = "",
                                    intent_data_sensitivity: str = "private",
                                    allowNoBackup: bool = False) -> str:
    """Delete a message. Deny by default; confirmHash plus backup required."""
    try:
        return logic_message_remove(sid=sid, messageID=messageID,
                                    confirmHash=confirmHash,
                                    current_sid=current_sid,
                                    intent_reason=intent_reason,
                                    intent_data_sensitivity=intent_data_sensitivity,
                                    allowNoBackup=allowNoBackup)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=DESTROY_ANNOT)
def opencode_session_part_remove(sid: str | None = None,
                                 messageID: str | None = None,
                                 partID: str | None = None,
                                 confirmHash: str | None = None,
                                 current_sid: str | None = None,
                                 intent_reason: str = "",
                                 intent_data_sensitivity: str = "private",
                                 allowNoBackup: bool = False) -> str:
    """Delete a part. Deny by default; confirmHash plus backup required."""
    try:
        return logic_part_remove(sid=sid, messageID=messageID, partID=partID,
                                 confirmHash=confirmHash, current_sid=current_sid,
                                 intent_reason=intent_reason,
                                 intent_data_sensitivity=intent_data_sensitivity,
                                 allowNoBackup=allowNoBackup)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=DESTROY_ANNOT)
def opencode_session_revert(sid: str | None = None,
                            messageID: str | None = None,
                            partID: str | None = None,
                            confirmHash: str | None = None,
                            current_sid: str | None = None,
                            intent_reason: str = "",
                            intent_data_sensitivity: str = "private",
                            allowNoBackup: bool = False) -> str:
    """Revert session to a message. Deny by default; confirmHash required."""
    try:
        return logic_revert(sid=sid, messageID=messageID, partID=partID,
                            confirmHash=confirmHash, current_sid=current_sid,
                            intent_reason=intent_reason,
                            intent_data_sensitivity=intent_data_sensitivity,
                            allowNoBackup=allowNoBackup)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=DESTROY_ANNOT)
def opencode_session_unrevert(sid: str | None = None,
                              confirmHash: str | None = None,
                              current_sid: str | None = None,
                              intent_reason: str = "",
                              intent_data_sensitivity: str = "private",
                              allowNoBackup: bool = False) -> str:
    """Restore reverted messages. Deny by default; confirmHash required."""
    try:
        return logic_unrevert(sid=sid, confirmHash=confirmHash,
                              current_sid=current_sid, intent_reason=intent_reason,
                              intent_data_sensitivity=intent_data_sensitivity,
                              allowNoBackup=allowNoBackup)
    except Exception as exc:
        return _err(exc)


@mcp.tool(annotations=DESTROY_ANNOT)
def opencode_session_remove(sid: str | None = None,
                            confirmHash: str | None = None,
                            current_sid: str | None = None,
                            intent_reason: str = "",
                            intent_data_sensitivity: str = "private",
                            allowNoBackup: bool = False,
                            ackPartialBackup: bool = False) -> str:
    """Delete a whole session. Deny by default; never the current session.
    Backup is partial (first 20 messages): ackPartialBackup=true is required;
    allowNoBackup=true overrides a failed backup."""
    try:
        return logic_remove(sid=sid, confirmHash=confirmHash,
                            current_sid=current_sid, intent_reason=intent_reason,
                            intent_data_sensitivity=intent_data_sensitivity,
                            allowNoBackup=allowNoBackup,
                            ackPartialBackup=ackPartialBackup)
    except Exception as exc:
        return _err(exc)


TOOL_LIMITS = {
    "opencode_session_list": TEXT_LIMIT_MAX,
    "opencode_session_search": TEXT_LIMIT_MAX,
    "opencode_session_read": TEXT_LIMIT_MAX,
    "opencode_session_info": TEXT_LIMIT_MAX,
    "opencode_session_transcript": TEXT_LIMIT_MAX,
}

TOOL_ANNOTATIONS = {
    "opencode_session_list": READ_ANNOT,
    "opencode_session_search": READ_ANNOT,
    "opencode_session_read": READ_ANNOT,
    "opencode_session_info": READ_ANNOT,
    "opencode_session_transcript": READ_ANNOT,
    "opencode_session_fork": WRITE_ANNOT,
    "opencode_session_rename": WRITE_ANNOT,
    "opencode_session_part_update": WRITE_ANNOT,
    "opencode_session_todo_update": WRITE_ANNOT,
    "opencode_session_message_remove": DESTROY_ANNOT,
    "opencode_session_part_remove": DESTROY_ANNOT,
    "opencode_session_revert": DESTROY_ANNOT,
    "opencode_session_unrevert": DESTROY_ANNOT,
    "opencode_session_remove": DESTROY_ANNOT,
}


def manifest():
    """Tool manifest for scaffold_check (bounds table, verbatim values)."""
    items = []
    for name in sorted(TOOL_ANNOTATIONS):
        fn = globals()[name]
        items.append({
            "name": name,
            "description": (fn.__doc__ or "").strip(),
            "maxOutputChars": MAX_OUTPUT_CHARS,
            "maxPartChars": 4000,
            "limitMax": TOOL_LIMITS.get(name, OTHER_LIMIT_MAX),
            "annotations": dict(TOOL_ANNOTATIONS[name]),
        })
    return items


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--dump-tools":
        print(json.dumps(manifest(), ensure_ascii=False, indent=1))
    else:
        mcp.run()

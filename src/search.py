"""Unified search: title LIKE (parity with session.ts:561,991) + FTS5 sidecar
+ LIKE fallback + SDK stub (Phase 2).

Output records use short TOON-friendly keys: sid, mid, ts, role, snip.
All snippets redacted + bounded. Results grouped max_per_session.
"""

import contextlib
import json
import time
from dataclasses import asdict, dataclass

from . import fts as _fts
from .bounds import (
    MAX_QUERY_CHARS,
    cap_output,
    clamp_limit,
    clamp_per_session,
    clamp_snippet,
    parse_scope,
    snippet,
)
from .redact import redact
from .ro import T_MESSAGE, message_parts, message_role, open_ro


@dataclass
class SearchHit:
    sid: str
    mid: str
    ts: int
    role: str
    snip: str


def _redact_snip(text, length):
    return redact(snippet(text, length))


def search_title(query, limit=10, db_path=None, sidecar=None, snip_len=160):
    """Case-insensitive substring search over session titles via FTS5 trigram."""
    limit = clamp_limit(limit)
    snip_len = clamp_snippet(snip_len)
    q = query.strip()[:MAX_QUERY_CHARS]
    if not q:
        return []
    rows = _fts.query_title_fts(q, limit,
                                sidecar=sidecar or _fts.sidecar_for(db_path))
    return [
        SearchHit(sid=r["sid"], mid="", ts=0, role="session",
                  snip=_redact_snip(r["title"], snip_len))
        for r in rows
    ]


def search_parts_like(query, limit=10, scope=None, snip_len=160, db_path=None,
                      per_session=3):
    """LIKE fallback over part text (used when sidecar missing/stale).

    v2: parts live in session_message.data (inline content/text), so scan
    the newest 12000 messages and walk their embedded parts. Part text comes
    from fts.extract_part, the same extractor the FTS index uses, so scope
    semantics and searched fields match across both backends.

    NOTE: bounded prefilter — scans the latest 12000 messages only.
    Full history needs the FTS5 sidecar.
    """
    limit = clamp_limit(limit)
    per_session = clamp_per_session(per_session)
    snip_len = clamp_snippet(snip_len)
    q = query.strip()[:MAX_QUERY_CHARS]
    if not q:
        return []
    con = open_ro(db_path)
    try:
        rows = con.execute(
            "SELECT id, session_id, type, time_created, data FROM %s"
            " ORDER BY time_created DESC LIMIT 12000" % T_MESSAGE
        ).fetchall()
    finally:
        con.close()
    ql = q.lower()
    hits, per = [], {}
    for mid, sid, mtype, ts, mraw in rows:
        try:
            mdata = json.loads(mraw)
        except Exception:
            continue
        role = message_role(mtype, mdata)
        for _ordinal, pdata in message_parts(mdata):
            got = _fts.extract_part(pdata.get("type", "?"), pdata, role)
            if not got:
                continue
            pscope, text = got
            if scope and pscope != scope:
                continue
            if ql not in text.lower():
                continue
            if per.get(sid, 0) >= per_session:
                continue
            per[sid] = per.get(sid, 0) + 1
            hits.append(SearchHit(sid=sid, mid=mid, ts=ts or 0, role=role,
                                  snip=_redact_snip(text, snip_len)))
            if len(hits) >= limit:
                break
        if len(hits) >= limit:
            break
    return hits


def search_sdk_fallback(query, **kwargs):
    """Phase 2 hook: SDK-backed search (opencode serve / SDK client).

    Stage 1 intentionally raises — documents the handoff contract instead
    of silently returning partial results.
    """
    raise NotImplementedError(
        "SDK fallback lands in Phase 2 (Service/serve write path). "
        f"query={query[:60]!r} kwargs={sorted(kwargs)}"
    )


def search(query, limit=10, mode="auto", scope=None, snip_len=160,
           per_session=3, db_path=None, ensure_sidecar=True):
    """Unified entry.

    mode: title | fts | like | auto (scope-prefix aware, FTS first).
    Returns dict {hits:[...], mode, ms} — payload capped by cap_output
    at serialization time (see to_json).
    """
    t0 = time.time()
    limit = clamp_limit(limit)
    per_session = clamp_per_session(per_session)
    snip_len = clamp_snippet(snip_len)
    auto_scope, rest = parse_scope(query or "")
    scope = scope or auto_scope
    q = rest[:MAX_QUERY_CHARS]
    if not q:
        return {"hits": [], "mode": "empty", "ms": 0}

    used = mode
    hits = []
    per = {}  # per-session hit cap, shared by FTS body + title complement
    sc = _fts.sidecar_for(db_path)
    if mode in ("title",):
        hits = search_title(q, limit, db_path, sc, snip_len)
    elif mode in ("like",):
        hits = search_parts_like(q, limit, scope, snip_len, db_path, per_session)
    elif mode in ("fts", "auto"):
        if ensure_sidecar and not _fts.is_fresh(sidecar=sc):
            with contextlib.suppress(Exception):
                _fts.build(db_path, sidecar=sc)
            # on failure fall through to the LIKE fallback
        rows = _fts.query_fts(q, limit, scope, sidecar=sc)
        if rows:
            used = "fts"
            for r in rows:
                if per.get(r["sid"], 0) >= per_session:
                    continue
                per[r["sid"]] = per.get(r["sid"], 0) + 1
                try:
                    ts = int(r.get("ts") or 0)
                except (TypeError, ValueError):
                    ts = 0
                hits.append(SearchHit(sid=r["sid"], mid=r["mid"], ts=ts,
                                      role=r["role"],
                                      snip=redact(snippet(r["snip"] or "", 300))))
                if len(hits) >= limit:
                    break
        # Complement with session-title search: finds sessions whose match
        # is only in the title, not in the part body. Skip sessions already
        # present from the FTS body hits (no duplicate sid entries).
        if len(hits) < limit:
            seen = {h.sid for h in hits}
            title_hits = search_title(q, limit - len(hits), db_path, sc, snip_len)
            for th in title_hits:
                if th.sid in seen or per.get(th.sid, 0) >= per_session:
                    continue
                hits.append(th)
                seen.add(th.sid)
                per[th.sid] = per.get(th.sid, 0) + 1
                if len(hits) >= limit:
                    break
        if not hits:
            used = "like" if mode == "auto" else mode
            if mode == "auto":
                hits = search_parts_like(q, limit, scope, snip_len, db_path, per_session)
    ms = int((time.time() - t0) * 1000)
    return {"hits": [asdict(h) for h in hits], "mode": used, "ms": ms}


def to_json(result):
    """Serialize with global output cap."""
    import json as _j

    return cap_output(_j.dumps(result, ensure_ascii=False, indent=1))

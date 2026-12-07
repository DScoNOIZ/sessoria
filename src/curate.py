"""Curator-edit guard core (Phase 2).

Pure-logic gate layer for session curator tools. NO SQL, NO sqlite import,
NO filesystem writes — actual mutations go only through the opencode serve
bridge (SDK client: session/part/message/revert endpoints). This module
decides *whether* a mutation may proceed and builds bounded+redacted
previews/backups.

Permission tiers (mirror permission/index.ts evaluate + mcp-auditor #3):
  ALLOW (read-only, no ask):  list, search, read, info, transcript
  ASK   (write, human gate):  fork, rename, part_update, todo_update
  DENY  (destructive, deny-by-default): message_remove, part_remove,
          revert, unrevert, remove

Conflict order (serve-bridge.md, verbatim):
  dry_run -> fork (new UUID) -> update (skip-if-unchanged) -> explicit overwrite

Rules enforced here (tripwire-tested in tests/test_stage2.py):
  - ASK-tier execute without confirm=True        -> NeedsConfirm (deny)
  - DENY-tier without matching confirmHash      -> Denied
  - summary/compaction touched without force    -> Denied ("summary without force")
  - busy session (status map says busy)         -> BusyError (mirror run-state assertNotBusy)
  - fork payload carries no rewritten ids: server-side fork preserves
    parentID/tail_start_id (session.ts:691-732); client sends messageID only.
  - every output bounded (cap_output, <=20000 chars) + redacted.
"""

import hashlib
import json

from .bounds import MAX_OUTPUT_CHARS, cap_output
from .redact import redact

ALLOW_TOOLS = frozenset({"list", "search", "read", "info", "transcript"})
ASK_TOOLS = frozenset({"fork", "rename", "part_update", "todo_update"})
DENY_TOOLS = frozenset({"message_remove", "part_remove", "revert", "unrevert", "remove"})

# permission names used with Permission.ask(session_edit / session_destroy)
PERMISSION_EDIT = "session_edit"
PERMISSION_DESTROY = "session_destroy"

TIER_PERMISSION = {t: PERMISSION_EDIT for t in ASK_TOOLS}
TIER_PERMISSION.update({t: PERMISSION_DESTROY for t in DENY_TOOLS})


class NeedsConfirm(Exception):
    """ASK-tier execute attempted without confirm=True (dry_run preview only)."""


class Denied(Exception):
    """Deny-by-default gate refused the operation."""


class BusyError(Exception):
    """Mirror of Session.BusyError: session is running, mutate later."""

    def __init__(self, session_id):
        super().__init__(f"session busy: {session_id}")
        self.session_id = session_id


def tier(tool):
    """Return 'allow' | 'ask' | 'deny' for a curator tool name (prefix stripped)."""
    name = tool.split("opencode_session_")[-1]
    if name in ALLOW_TOOLS:
        return "allow"
    if name in ASK_TOOLS:
        return "ask"
    if name in DENY_TOOLS:
        return "deny"
    raise ValueError(f"unknown curator tool: {tool!r}")


def confirm_hash(target):
    """Stable sha256 over canonical target JSON. Shown in dry_run, required to confirm.

    Full 64-char hex digest (no truncation); plugin/guards.ts must match.
    """
    canon = json.dumps(target, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def resolve_sid(sid_or_alias, current_session_id):
    """'current' alias resolves to ToolContext.sessionID; else passthrough."""
    if sid_or_alias in (None, "", "current"):
        return current_session_id
    return sid_or_alias


def assert_not_busy(status_map, session_id):
    """status_map: {sid: 'busy'|'idle'|'retry'|...} from serve /session/status.

    Mirrors plugin/guards.ts assertNotBusy: serve states are idle | retry |
    busy; anything that is not explicitly idle blocks writes (retry means an
    in-flight request). Entries may be {"type": ...} objects; read the type.
    An absent/empty status counts as unknown-idle, like guards.ts.
    """
    state = (status_map or {}).get(session_id)
    if state is None:
        return True
    if isinstance(state, dict):
        state = state.get("type", "")
    state = str(state).strip().lower()
    if state and state != "idle":
        raise BusyError(session_id)
    return True


def _has_summary_payload(value):
    """True only for payloads that carry summary/compaction content.

    Mirrors plugin/guards.ts hasSummaryPayload: inspects keys and part types,
    never free-text mentions (a title "summary of work" is allowed).
    """
    if isinstance(value, list):
        return any(_has_summary_payload(v) for v in value)
    if not isinstance(value, dict):
        return False
    for key, val in value.items():
        k = str(key).lower()
        if k == "summary" and val is not None:
            return True
        if k == "type" and isinstance(val, str) and val.lower() in ("compaction", "summary"):
            return True
        if k == "include" and isinstance(val, str) and (
                "compaction" in val.lower() or "summary" in val.lower()):
            return True
        if _has_summary_payload(val):
            return True
    return False


def check_no_summary_without_force(payload, force=False):
    """Compaction/summary parts are skipped unless force=True (else Denied)."""
    if force:
        return True
    if _has_summary_payload(payload):
        raise Denied("summary/compaction path requires force=true")
    return True


def gate_execute(tool, *, confirm=False, confirmHash=None, target=None,
                 status_map=None, session_id=None, force=False):
    """Pre-execution gate. Returns {'permission': ...} when execution may proceed.

    - allow-tier: always proceeds (read-only via core + SDK GET).
    - ask-tier: requires confirm=True (dry_run preview otherwise -> NeedsConfirm).
    - deny-tier: requires confirmHash == confirm_hash(target) (else Denied).
    - all write tiers: assert_not_busy first, then confirm/hash, then the
      no-summary-without-force guard (a summary payload never bypasses the
      confirm requirement).
    """
    name = tool.split("opencode_session_")[-1]
    t = tier(tool)
    if t == "allow":
        return {"permission": "allow", "tool": name}
    sid = session_id or (target or {}).get("sessionID") or ""
    assert_not_busy(status_map or {}, sid)
    if t == "ask":
        if not confirm:
            raise NeedsConfirm(
                f"{name}: dry_run preview only — re-invoke with confirm=true "
                f"(skip-if-unchanged applies; overwrite needs explicit flag)")
        check_no_summary_without_force(target or {}, force=force)
        return {"permission": PERMISSION_EDIT, "tool": name}
    # deny tier: confirm hash first, then the summary guard
    expected = confirm_hash(target or {})
    if not confirmHash or confirmHash != expected:
        raise Denied(
            f"{name}: deny-by-default — re-invoke with confirmHash={expected} "
            f"plus export-backup attached")
    check_no_summary_without_force(target or {}, force=force)
    return {"permission": PERMISSION_DESTROY, "tool": name}


def dry_run_preview(tool, target, *, session_id=None):
    """Bounded+redacted preview payload (never mutates). Includes expected confirmHash."""
    name = tool.split("opencode_session_")[-1]
    body = {
        "tool": name,
        "sid": session_id or (target or {}).get("sessionID", ""),
        "target": target or {},
        "confirmHash": confirm_hash(target or {}),
        "order": "dry_run -> fork -> update(skip-if-unchanged) -> overwrite(explicit)",
    }
    return cap_output(redact(json.dumps(body, ensure_ascii=False, indent=1)))


def export_backup(kind, payload):
    """Build a bounded+redacted export-backup string attached before destructive execute."""
    doc = {"backup_kind": kind, "payload": payload}
    text = redact(json.dumps(doc, ensure_ascii=False, indent=1))
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS] + "\n[truncated:backup-cap]"
    return text


def fork_payload(message_id=None):
    """Client sends messageID only — server fork preserves parentID/tail_start_id."""
    return {"messageID": message_id} if message_id else {}


def bounded_output(text):
    """Final output gate: redact + hard cap."""
    return cap_output(redact(text))

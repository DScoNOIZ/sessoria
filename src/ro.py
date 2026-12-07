"""Read-only SQLite access to opencode.db.

- Default path: ~/.local/share/opencode/opencode.db
  (core/database path reference; DatabasePath in core).
- Opens with mode=ro first: WAL-aware, so uncheckpointed rows of the live
  app are visible, while the connection itself never writes. Falls back to
  immutable=1 only when mode=ro fails (e.g. read-only media where SQLite
  cannot create or lock -shm). TRADE-OFF: immutable=1 makes SQLite ignore
  -wal entirely, so a live WAL database read through the fallback is a
  stale snapshot; never rely on it for a database that is being written.
- The path is percent-encoded into a file: URI via pathlib; paths that
  contain '?' or '#' are rejected (they would retarget the URI).
- assert_select_only() tripwire: only SELECT / WITH...SELECT / EXPLAIN
  statements pass; everything else raises. No raw SQL WRITE, ever.
"""

import json
import os
import re
import sqlite3
from pathlib import Path

# --- v2 schema mapping (single source of truth) -----------------------------
# The live opencode.db is schema v2: legacy tables session/message/part are
# gone. session_v2 replaces session, session_message replaces message, and
# session_part replaces part with identity (message_id, ordinal) — it has no
# `id` column. Some v2 builds materialise no part rows at all, storing parts
# inline in session_message.data (assistant: data.content list, others:
# data.text / data.summary).
T_SESSION = "session_v2"
T_MESSAGE = "session_message"
T_PART = "session_part"

_WRITE_RX = re.compile(
    r"^\s*(WITH\b.*?)?\s*(SELECT|EXPLAIN)\b", re.I | re.S
)
# Defense in depth only: this keyword tripwire cannot see everything SQLite
# accepts. The proper long-term guard is a connection-level authorizer
# (sqlite3.Connection.set_authorizer) that denies anything but reads.
_FORBIDDEN_RX = re.compile(
    r"\b(INSERT|UPDATE|DELETE|REPLACE|DROP|ALTER|CREATE|ATTACH|DETACH|VACUUM|"
    r"REINDEX|PRAGMA\s+\w+\s*=|PRAGMA_\w+|LOAD_EXTENSION)\b",
    re.I,
)


def default_db_path():
    return os.path.expanduser("~/.local/share/opencode/opencode.db")


def _db_uri(path):
    """Percent-encoded file: URI base for path (no query string).

    Rejects '?' and '#': SQLite would parse them as URI query/fragment and
    silently open a different file.
    """
    if "?" in path or "#" in path:
        raise ValueError(f"RO path must not contain '?' or '#': {path!r}")
    return Path(path).resolve().as_uri()


def assert_select_only(sql):
    """Raise ValueError if sql is not a read-only SELECT."""
    head = sql.strip().lstrip("(").strip()
    if not _WRITE_RX.match(head):
        raise ValueError(f"RO-guard: only SELECT allowed, got: {head[:60]!r}")
    # strip string literals before forbidden-word scan to avoid false positives
    nos = re.sub(r"'(?:''|[^'])*'", "''", sql)
    if _FORBIDDEN_RX.search(nos):
        raise ValueError("RO-guard: write/PRAGMA keyword blocked")
    return True


def open_ro(path=None):
    """Open opencode.db strictly read-only. Returns sqlite3.Connection."""
    path = str(path or default_db_path())
    if not os.path.exists(path):
        raise FileNotFoundError(f"opencode.db not found: {path}")
    base = _db_uri(path)  # raises ValueError on '?'/'#' before any connect
    last_err = None
    # mode=ro first (WAL-aware, never writes); immutable=1 only as fallback
    # for read-only media, where it trades freshness for openability.
    for params in ("?mode=ro", "?immutable=1"):
        try:
            con = sqlite3.connect(base + params, uri=True, timeout=10,
                                  check_same_thread=False)
            try:
                con.execute("SELECT 1").fetchone()
            except Exception:
                con.close()  # never leak the connection on probe failure
                raise
            con.row_factory = sqlite3.Row
            return con
        except Exception as e:  # noqa: BLE001 — fallback to next URI form
            last_err = e
    raise RuntimeError(f"cannot open RO db {path}: {last_err}")


def message_role(type_col, data=None):
    """Message role: v2 keeps it in session_message.type (data has no role)."""
    if isinstance(type_col, str) and type_col:
        return type_col
    return (data or {}).get("role", "?")


def message_parts(data):
    """Normalise one session_message.data blob to [(ordinal, part_dict)].

    v2 builds may leave session_part empty; the payload itself carries the
    parts: assistant -> data.content list, user/system/synthetic -> data.text,
    compaction -> data.summary. Accepts a parsed dict or raw JSON text.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            return []
    if not isinstance(data, dict):
        return []
    content = data.get("content")
    if isinstance(content, list) and content:
        return [(i, part) for i, part in enumerate(content)
                if isinstance(part, dict)]
    if isinstance(data.get("summary"), str) and data["summary"].strip():
        return [(0, {"type": "compaction", "text": data["summary"]})]
    text = data.get("text")
    if isinstance(text, str) and text.strip():
        return [(0, {"type": "text", "text": text})]
    return []


def parts_stored(path=None):
    """True when session_part has materialised rows (part-level edits possible)."""
    sql = f"SELECT 1 FROM {T_PART} LIMIT 1"
    assert_select_only(sql)
    con = open_ro(path)
    try:
        return con.execute(sql).fetchone() is not None
    finally:
        con.close()


def ro_query(path, sql, params=(), limit=50):
    """Convenience: guarded SELECT with LIMIT clamp. Returns list[dict]."""
    from .bounds import clamp_limit  # local import: no cycles

    assert_select_only(sql)
    limit = clamp_limit(limit)
    con = open_ro(path)
    try:
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        out = []
        for row in cur.fetchmany(limit):
            out.append(dict(zip(cols, row)))
        return out
    finally:
        con.close()

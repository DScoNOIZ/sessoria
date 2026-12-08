"""FTS5 sidecar — derived index OUTSIDE opencode.db (never writes there).

Location: ~/.cache/sessoria/search_sidecar.db
Schema: docs(id) + part_fts FTS5(id, sid, mid, role, scope, text)
  - trigram tokenizer for substring/fuzzy-ish match (joeyism pattern),
    porter for stemming. Falls back to plain FTS5 if trigram missing.
TTL: rebuild when stale (> SIDECAR_TTL_SEC) or forced.
Indexed part types: text, reasoning (non-empty), tool (name+input summary,
output truncated 500ch — token economy), patch (file paths), file (names).
Skips: step-start/step-finish noise (~70% rows, forstjiri pattern).
"""

import fcntl
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing, suppress

from .bounds import SIDECAR_MAX_AGE_SEC, SIDECAR_TTL_SEC
from .ro import T_MESSAGE, T_PART, T_SESSION, message_parts, open_ro

SIDECAR_DIR = os.environ.get("SESSORIA_SIDECAR_DIR") or os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
    "sessoria")
SIDECAR_PATH = os.path.join(SIDECAR_DIR, "search_sidecar.db")
TOOL_OUTPUT_KEEP = 500
TMP_MAX_AGE_SEC = 3600  # leftover half-builds older than this are pruned


def sidecar_for(db_path=None):
    """Per-DB sidecar path; custom DB never touches the shared default index."""
    if not db_path:
        return SIDECAR_PATH
    key = os.path.abspath(os.path.expanduser(str(db_path)))
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return os.path.join(os.path.dirname(SIDECAR_PATH),
                        "search_sidecar_%s.db" % digest)


def _prune_locked(db_path):
    """Unlink db_path + its lock only when no live process holds the lock."""
    lock_path = db_path + ".lock"
    try:
        lock_fh = open(lock_path, "a+")
    except OSError:
        return
    try:
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return  # lock held by a live build/query -> skip
        with suppress(OSError):
            os.remove(db_path)
        with suppress(OSError):
            os.remove(lock_path)
    finally:
        with suppress(OSError):
            fcntl.flock(lock_fh, fcntl.LOCK_UN)
        lock_fh.close()


def prune_sidecars(directory=None):
    """Best-effort prune of stale per-DB sidecars and leftover temp builds.

    Never raises: cleanup must not break searches or builds. The shared
    default index (search_sidecar.db) is never pruned.
    """
    try:
        directory = os.path.abspath(os.path.expanduser(
            str(directory or os.path.dirname(SIDECAR_PATH))))
        names = os.listdir(directory)
    except OSError:
        return
    now = time.time()
    for name in names:
        path = os.path.join(directory, name)
        try:
            if name == "search_sidecar.db":
                continue  # shared default index is never pruned
            if name.startswith("search_sidecar_") and name.endswith(".db"):
                if now - os.path.getmtime(path) > SIDECAR_MAX_AGE_SEC:
                    _prune_locked(path)
            elif name.startswith("search_sidecar") and ".tmp." in name:
                if now - os.path.getmtime(path) > TMP_MAX_AGE_SEC:
                    with suppress(OSError):
                        os.remove(path)
        except OSError:
            continue


def extract_part(ptype, data, role):
    """Return (scope, text) or None if noise/empty.

    Single part -> (scope, text) extractor shared by the FTS builder and the
    LIKE fallback, so both search exactly the same fields.
    """
    if ptype == "text":
        t = data.get("text", "")
        return ("user" if role == "user" else "assistant", t) if t.strip() else None
    if ptype == "reasoning":
        t = data.get("text", "")
        return ("thought", t) if t.strip() else None
    if ptype == "tool":
        name = data.get("name") or data.get("tool", "?")
        st = data.get("state", {}) or {}
        inp = st.get("input", {})
        out = st.get("output", "")
        bits = [f"tool:{name}", json.dumps(inp, ensure_ascii=False)[:300]]
        if isinstance(out, str) and out.strip():
            bits.append(out[:TOOL_OUTPUT_KEEP])
        return ("tool", "\n".join(bits))
    if ptype == "patch":
        files = data.get("files", [])
        names = []
        if isinstance(files, list):
            for f in files:
                if isinstance(f, dict):
                    names.append(f.get("filename") or f.get("path") or "")
        text = "\n".join([n for n in names if n]) or data.get("title", "")
        return ("patch", text) if text else None
    if ptype == "file":
        fn = data.get("filename", "")
        return ("patch", fn) if fn else None
    return None  # step-start/step-finish/compaction/shell noise skipped


def is_fresh(sidecar=SIDECAR_PATH, ttl=SIDECAR_TTL_SEC):
    if not os.path.exists(sidecar):
        return False
    try:
        with closing(sqlite3.connect(sidecar)) as con:
            meta = con.execute(
                "SELECT v FROM meta WHERE k='built_at'").fetchone()
            if not meta:
                return False
            return (time.time() - float(meta[0])) < ttl
    except Exception:
        return False


def _sidecar_ready(sidecar):
    """True only when a completed build wrote the meta row."""
    if not os.path.exists(sidecar):
        return False
    try:
        with closing(sqlite3.connect(sidecar)) as con:
            return con.execute(
                "SELECT 1 FROM meta WHERE k='built_at'").fetchone() is not None
    except (sqlite3.Error, OSError):
        return False


def _count_docs(sidecar):
    with closing(sqlite3.connect(sidecar)) as con:
        row = con.execute("SELECT count(*) FROM part_fts").fetchone()
    return int(row[0]) if row else 0


def build(db_path=None, sidecar=SIDECAR_PATH, force=True):
    """(Re)build sidecar from opencode.db RO. Returns doc count.

    Atomic and serialized: the index is built in a temp file next to the
    sidecar while holding an exclusive flock, then swapped in with
    os.replace. Concurrent builds cannot remove each other's file and
    readers never see a half-built index (queries gate on the meta row).
    force=False reuses a ready sidecar; any build that runs is a full one.
    """
    sidecar = os.path.abspath(os.path.expanduser(str(sidecar)))
    parent = os.path.dirname(sidecar)
    if parent:  # bare filename -> dirname is '' (no makedirs(''))
        os.makedirs(parent, exist_ok=True)
    lock_path = sidecar + ".lock"
    tmp = f"{sidecar}.tmp.{os.getpid()}"
    with open(lock_path, "a+") as lock_fh:
        fcntl.flock(lock_fh, fcntl.LOCK_EX)  # kernel drops it on crash
        try:
            if not force and _sidecar_ready(sidecar):
                return _count_docs(sidecar)
            if os.path.exists(tmp):
                os.remove(tmp)
            n = _build_into(db_path, tmp)
            os.replace(tmp, sidecar)  # atomic swap for concurrent readers
            try:
                prune_sidecars(parent or ".")
            except Exception:  # pruning must never fail a build
                pass
            return n
        finally:
            if os.path.exists(tmp):
                with suppress(OSError):
                    os.remove(tmp)
            fcntl.flock(lock_fh, fcntl.LOCK_UN)


def _build_into(db_path, sidecar):
    """Build a complete sidecar at sidecar; caller holds the build lock."""
    con = open_ro(db_path)
    con.row_factory = None
    sc = sqlite3.connect(sidecar)
    try:
        sc.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        try:
            sc.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS part_fts USING fts5("
                "id UNINDEXED, sid UNINDEXED, mid UNINDEXED, role UNINDEXED, "
                "scope UNINDEXED, ts UNINDEXED, text, tokenize='trigram')"
            )
        except Exception:
            sc.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS part_fts USING fts5("
                "id UNINDEXED, sid UNINDEXED, mid UNINDEXED, role UNINDEXED, "
                "scope UNINDEXED, ts UNINDEXED, text)"
            )
        # Session titles indexed separately for case-insensitive substring search
        # (SQLite LOWER() does not work for Cyrillic, so FTS trigram is used).
        try:
            sc.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS title_fts USING fts5("
                "id UNINDEXED, sid UNINDEXED, title, tokenize='trigram')"
            )
        except Exception:
            sc.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS title_fts USING fts5("
                "id UNINDEXED, sid UNINDEXED, title)"
            )
        # v2: role lives in session_message.type; parts are either
        # materialised in session_part (identity message_id+ordinal) or
        # embedded in session_message.data. Support both.
        has_parts = con.execute(
            "SELECT 1 FROM %s LIMIT 1" % T_PART).fetchone() is not None
        source = []  # (pid, sid, mid, role, ts, part_dict)
        if has_parts:
            roles = {}
            for mid, sess, mtype, tsc in con.execute(
                    "SELECT id, session_id, type, time_created FROM %s"
                    % T_MESSAGE):
                roles[mid] = (mtype or "?", sess, tsc or 0)
            for mid, ordinal, tsc, raw in con.execute(
                    "SELECT message_id, ordinal, time_created, data FROM %s"
                    % T_PART):
                try:
                    pdata = json.loads(raw)
                except Exception:
                    continue
                role, sess, mts = roles.get(mid, ("?", "?", 0))
                source.append(("%s:%s" % (mid, ordinal), sess, mid, role,
                               tsc or mts, pdata))
        else:
            for mid, sess, mtype, tsc, raw in con.execute(
                    "SELECT id, session_id, type, time_created, data FROM %s"
                    % T_MESSAGE):
                try:
                    mdata = json.loads(raw)
                except Exception:
                    continue
                role = mtype or "?"
                for ordinal, pdata in message_parts(mdata):
                    source.append(("%s:%s" % (mid, ordinal), sess, mid, role,
                                   tsc or 0, pdata))
        n = 0
        batch = []
        for pid, sess, mid, role, ts, data in source:
            ptype = data.get("type", "?")
            got = extract_part(ptype, data, role)
            if not got:
                continue
            scope, text = got
            if not text or not text.strip():
                continue
            batch.append((pid, sess, mid, role, scope, str(ts or 0), text[:4000]))
            if len(batch) >= 1000:
                sc.executemany(
                    "INSERT INTO part_fts(id,sid,mid,role,scope,ts,text) VALUES(?,?,?,?,?,?,?)",
                    batch,
                )
                n += len(batch)
                batch = []
        if batch:
            sc.executemany(
                "INSERT INTO part_fts(id,sid,mid,role,scope,ts,text) VALUES(?,?,?,?,?,?,?)",
                batch,
            )
            n += len(batch)
        # Index session titles for case-insensitive substring search.
        title_batch = []
        for sid, title, directory in con.execute(
            "SELECT id, title, directory FROM %s" % T_SESSION
        ):
            if title and title.strip():
                title_batch.append((sid, sid, f"{title} :: {directory}"))
        if title_batch:
            sc.executemany(
                "INSERT INTO title_fts(id,sid,title) VALUES(?,?,?)",
                title_batch,
            )
        sc.execute("INSERT INTO meta(k,v) VALUES('built_at',?)", (str(time.time()),))
        sc.commit()
        return n
    finally:
        con.close()
        sc.close()


def query_fts(query, limit=10, scope=None, sidecar=SIDECAR_PATH):
    """BM25-ranked FTS5 lookup. Returns list of dicts (raw, unredacted)."""
    if not os.path.exists(sidecar):
        return []
    # sanitize FTS5 query: quote, strip double quotes
    q = query.replace('"', " ").strip()
    if not q:
        return []
    match = " ".join(f'"{tok}"' for tok in q.split()[:10])  # AND of terms
    sc = sqlite3.connect(sidecar)
    sc.row_factory = sqlite3.Row
    # NOTE: snippet(fts,5 args) arity differs across SQLite builds
    # (3.53 wants 6 args) — use highlight()+substr, window in Python.
    base = ("SELECT id,sid,mid,role,scope,ts,"
            "substr(highlight(part_fts,6,'\u2039','\u203a'),1,300) AS snip,"
            " bm25(part_fts) AS r FROM part_fts WHERE part_fts MATCH ?")
    try:
        # meta row is written last: a half-built index has none
        if not sc.execute("SELECT 1 FROM meta WHERE k='built_at'").fetchone():
            return []
        if scope:
            rows = sc.execute(
                base + " AND scope=? ORDER BY r LIMIT ?",
                (match, scope, limit * 3),
            ).fetchall()
        else:
            rows = sc.execute(
                base + " ORDER BY r LIMIT ?",
                (match, limit * 3),
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []
    finally:
        sc.close()


def query_title_fts(query, limit=10, sidecar=SIDECAR_PATH):
    """Case-insensitive substring search over session titles via FTS5 trigram."""
    if not os.path.exists(sidecar):
        return []
    q = query.replace('"', " ").strip()
    if not q:
        return []
    match = " ".join('"'+tok+'"' for tok in q.split()[:10])
    sc = sqlite3.connect(sidecar)
    sc.row_factory = sqlite3.Row
    try:
        # meta row is written last: a half-built index has none
        if not sc.execute("SELECT 1 FROM meta WHERE k='built_at'").fetchone():
            return []
        rows = sc.execute(
            "SELECT id,sid,title FROM title_fts WHERE title_fts MATCH ? "
            "ORDER BY bm25(title_fts) LIMIT ?",
            (match, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []
    finally:
        sc.close()

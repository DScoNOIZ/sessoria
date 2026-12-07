"""Stage 1 gates: bounds, redaction, RO-guard, LIVE RO probes, FTS sidecar."""

import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import importlib as _il

from src import bounds, fts, ro

R = _il.import_module("src.redact")
S = _il.import_module("src.search")

DB = os.path.expanduser("~/.local/share/opencode/opencode.db")


def _make_v2_db(path, sessions=(), messages=()):
    """Minimal v2-schema DB: sessions [(sid, title)], messages [(mid, sid, type, ts, data)]."""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE session_v2(id TEXT PRIMARY KEY, title TEXT, "
                "directory TEXT, time_updated INTEGER)")
    con.execute("CREATE TABLE session_message(id TEXT PRIMARY KEY, "
                "session_id TEXT, type TEXT, time_created INTEGER, data TEXT)")
    con.execute("CREATE TABLE session_part(message_id TEXT, ordinal INTEGER, "
                "time_created INTEGER, data TEXT)")
    for sid, title in sessions:
        con.execute("INSERT INTO session_v2 VALUES(?,?,'/x',1)", (sid, title))
    for mid, sid, mtype, ts, data in messages:
        con.execute("INSERT INTO session_message VALUES(?,?,?,?,?)",
                    (mid, sid, mtype, ts,
                     data if isinstance(data, str) else json.dumps(data)))
    con.commit()
    con.close()


class TestBounds(unittest.TestCase):
    def test_clamps(self):
        self.assertEqual(bounds.clamp_limit(0), 1)
        self.assertEqual(bounds.clamp_limit(999), 50)
        self.assertEqual(bounds.clamp_limit(10), 10)
        self.assertEqual(bounds.clamp_limit("x"), 10)
        self.assertEqual(bounds.clamp_per_session(99), 5)
        self.assertEqual(bounds.clamp_per_session(0), 1)

    def test_scope_parse(self):
        self.assertEqual(bounds.parse_scope("tool:grep foo"), ("tool", "grep foo"))
        self.assertEqual(bounds.parse_scope("plain query"), (None, "plain query"))

    def test_cap(self):
        self.assertTrue(len(bounds.cap_output("x" * 30000)) <= 20001 + 30)


class TestRedact(unittest.TestCase):
    def test_patterns(self):
        s = R.redact(
            "key sk-abcdef1234567890 and ghp_abcdefgh1234 "
            "AKIAIOSFODNN7EXAMPLE token=deadbeef")
        self.assertNotIn("sk-abcdef", s)
        self.assertNotIn("ghp_abcdef", s)
        self.assertNotIn("AKIAIOSFODNN7", s)
        self.assertNotIn("deadbeef", s)

    def test_begin_key(self):
        s = R.redact("-----BEGIN PRIVATE KEY-----\nABC\n-----END PRIVATE KEY-----")
        self.assertIn("[redacted-key]", s)


class TestROGuard(unittest.TestCase):
    def test_select_ok(self):
        ro.assert_select_only("SELECT id FROM session LIMIT 1")

    def test_write_blocked(self):
        for sql in ["DELETE FROM session", "UPDATE session SET title='x'",
                    "INSERT INTO session VALUES(1)", "DROP TABLE session",
                    "PRAGMA journal_mode=WAL", "ATTACH DATABASE 'x' AS y"]:
            with self.assertRaises(ValueError, msg=sql):
                ro.assert_select_only(sql)


class TestLiveRO(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(DB), "no live opencode.db")
    def test_probe_title_like(self):
        # probe 1: title LIKE (parity session.ts:561) — v2 table
        rows = ro.ro_query(DB, "SELECT id,title FROM %s WHERE title LIKE ?"
                           % ro.T_SESSION, ("%opencode%",), limit=5)
        self.assertIsInstance(rows, list)

    @unittest.skipUnless(os.path.exists(DB), "no live opencode.db")
    def test_probe_parts_stats(self):
        # probe 2: inline part-type distribution (v2 stores parts in
        # session_message.data; session_part may be empty)
        rows = ro.ro_query(DB, "SELECT id, data FROM %s LIMIT 80"
                           % ro.T_MESSAGE, (), limit=80)
        types = set()
        for r in rows:
            for _ordinal, part in ro.message_parts(r["data"]):
                types.add(part.get("type"))
        self.assertIn("text", types)

    @unittest.skipUnless(os.path.exists(DB), "no live opencode.db")
    def test_probe_unified_title(self):
        # probe 3: unified search title mode on live DB
        res = S.search("opencode", mode="title", limit=5, ensure_sidecar=False)
        self.assertIn("hits", res)
        self.assertEqual(res["mode"], "title")


class TestFTS(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(DB), "no live opencode.db")
    def test_build_and_query(self):
        with tempfile.TemporaryDirectory(prefix="sessoria_sidecar_") as td:
            sidecar = os.path.join(td, "search_sidecar.db")
            n = fts.build(db_path=DB, sidecar=sidecar, force=True)
            self.assertGreater(n, 100)
            rows = fts.query_fts("opencode", limit=5, sidecar=sidecar)
            self.assertIsInstance(rows, list)
        res = S.search("tool:grep", limit=5, mode="fts")
        self.assertIn("mode", res)

    def test_sdk_stub(self):
        with self.assertRaises(NotImplementedError):
            S.search_sdk_fallback("hello")


class TestScopedSearchRegression(unittest.TestCase):
    """Regression: scoped query with zero FTS body rows must not crash on the
    title-complement path (was UnboundLocalError: 'per')."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sessoria_test_")
        self.db = os.path.join(self.tmp, "opencode.db")
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE session_v2(id TEXT PRIMARY KEY, title TEXT, "
                    "directory TEXT, time_updated INTEGER)")
        con.execute("CREATE TABLE session_message(id TEXT PRIMARY KEY, "
                    "session_id TEXT, type TEXT, time_created INTEGER, data TEXT)")
        con.execute("CREATE TABLE session_part(message_id TEXT, ordinal INTEGER, "
                    "time_created INTEGER, data TEXT)")
        con.execute("INSERT INTO session_v2 VALUES('ses_t','batch experiments','/x',1)")
        con.execute("INSERT INTO session_message VALUES('msg_1','ses_t','user',1,?)",
                    (json.dumps({"text": "hello world"}),))
        con.commit()
        con.close()
        self._old_sidecar = fts.SIDECAR_PATH
        fts.SIDECAR_PATH = os.path.join(self.tmp, "search_sidecar.db")

    def tearDown(self):
        fts.SIDECAR_PATH = self._old_sidecar
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scoped_query_no_body_rows_does_not_crash(self):
        # "batch" is only in the session title, not in any user-scoped part:
        # FTS body query returns zero rows, title complement still runs.
        res = S.search("user:batch", db_path=self.db)
        self.assertEqual([h["sid"] for h in res["hits"]], ["ses_t"])


class TestROFindings(unittest.TestCase):
    """Regressions: WAL-aware open order, URI encoding, probe leak, guard."""

    def test_open_ro_sees_uncheckpointed_wal_rows(self):
        # immutable=1 ignores -wal; mode=ro must be tried first.
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "wal.db")
            writer = sqlite3.connect(db)
            try:
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("PRAGMA wal_autocheckpoint=0")
                writer.execute("CREATE TABLE t(x)")
                writer.execute("INSERT INTO t VALUES (1)")
                writer.commit()
                writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                writer.execute("INSERT INTO t VALUES (42)")
                writer.commit()
                con = ro.open_ro(db)
                try:
                    rows = con.execute("SELECT count(*) FROM t").fetchone()[0]
                finally:
                    con.close()
            finally:
                writer.close()
            self.assertEqual(rows, 2)

    def test_open_ro_rejects_uri_metachar_paths(self):
        with tempfile.TemporaryDirectory() as td:
            for name in ("a?mode=rwc", "a#b.db"):
                path = os.path.join(td, name)
                sqlite3.connect(path).close()
                with self.assertRaises(ValueError, msg=name):
                    ro.open_ro(path)

    def test_open_ro_closes_connection_when_probe_fails(self):
        closed = []

        class FakeCon:
            row_factory = None

            def execute(self, *args, **kwargs):
                raise RuntimeError("probe fail")

            def close(self):
                closed.append(1)

        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "x.db")
            open(db, "w").close()
            orig = ro.sqlite3.connect
            ro.sqlite3.connect = lambda *a, **k: FakeCon()
            try:
                with self.assertRaises(RuntimeError):
                    ro.open_ro(db)
            finally:
                ro.sqlite3.connect = orig
        self.assertEqual(len(closed), 2)  # one per attempted URI form

    def test_guard_blocks_pragma_functions_and_load_extension(self):
        for sql in ("SELECT * FROM pragma_wal_checkpoint",
                    "SELECT load_extension('evil.so')"):
            with self.assertRaises(ValueError, msg=sql):
                ro.assert_select_only(sql)
        ro.assert_select_only("(SELECT 1)")


class TestFTSFindings(unittest.TestCase):
    """Regressions: meta gate, atomic locked rebuild, close, IF NOT EXISTS."""

    def test_query_ignores_sidecar_without_meta(self):
        with tempfile.TemporaryDirectory() as td:
            sc = os.path.join(td, "half.db")
            con = sqlite3.connect(sc)
            con.execute("CREATE VIRTUAL TABLE part_fts USING fts5("
                        "id UNINDEXED, sid UNINDEXED, mid UNINDEXED, "
                        "role UNINDEXED, scope UNINDEXED, ts UNINDEXED, text)")
            con.execute("INSERT INTO part_fts VALUES"
                        "('1','s','m','user','user','0','needle')")
            con.commit()
            con.close()
            self.assertEqual(fts.query_fts("needle", sidecar=sc), [])
            self.assertEqual(fts.query_title_fts("needle", sidecar=sc), [])

    def test_concurrent_builds_leave_complete_sidecar(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "src.db")
            _make_v2_db(db, [("ses_a", "alpha")],
                        [("m1", "ses_a", "user", 1, {"text": "needle body"})])
            sc = os.path.join(td, "sidecar.db")
            errors, counts = [], []

            def worker():
                try:
                    counts.append(fts.build(db_path=db, sidecar=sc, force=True))
                except Exception as e:  # noqa: BLE001
                    errors.append(e)

            threads = [threading.Thread(target=worker) for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            self.assertEqual(set(counts), {1})
            self.assertEqual(len(fts.query_fts("needle", sidecar=sc)), 1)

    def test_is_fresh_closes_connection(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "src.db")
            _make_v2_db(db, [("ses_a", "alpha")])
            sc = os.path.join(td, "sidecar.db")
            fts.build(db_path=db, sidecar=sc)
            closed = []

            class TrackCon:
                def __init__(self, con):
                    self.con = con

                def execute(self, *a, **k):
                    return self.con.execute(*a, **k)

                def close(self):
                    closed.append(1)
                    self.con.close()

            orig = fts.sqlite3.connect
            fts.sqlite3.connect = lambda *a, **k: TrackCon(orig(*a, **k))
            try:
                self.assertTrue(fts.is_fresh(sidecar=sc))
            finally:
                fts.sqlite3.connect = orig
            self.assertEqual(len(closed), 1)

    def test_build_force_false_on_existing_sidecar(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "src.db")
            _make_v2_db(db, [("ses_a", "alpha")],
                        [("m1", "ses_a", "user", 1, {"text": "needle body"})])
            sc = os.path.join(td, "sidecar.db")
            n1 = fts.build(db_path=db, sidecar=sc, force=True)
            n2 = fts.build(db_path=db, sidecar=sc, force=False)
            self.assertEqual(n1, n2)
            self.assertEqual(len(fts.query_fts("needle", sidecar=sc)), 1)

    def test_build_bare_filename_sidecar(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "src.db")
            _make_v2_db(db, [("ses_a", "alpha")],
                        [("m1", "ses_a", "user", 1, {"text": "needle body"})])
            with contextlib.chdir(td):
                n = fts.build(db_path=db, sidecar="bare.db", force=True)
            self.assertEqual(n, 1)


class TestSearchFindings(unittest.TestCase):
    """Regressions: title dedupe, LIKE/FTS extractor parity, snip_len, cap."""

    def _patched(self, td):
        return mock.patch.object(fts, "SIDECAR_PATH",
                                 os.path.join(td, "search_sidecar.db"))

    def test_title_complement_does_not_duplicate_session(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "dup.db")
            _make_v2_db(db, [("ses_t", "batch experiments")],
                        [("m1", "ses_t", "user", 1, {"text": "batch hello"})])
            with self._patched(td):
                res = S.search("batch", db_path=db, limit=10)
            self.assertEqual([h["sid"] for h in res["hits"]], ["ses_t"])

    def test_like_fallback_matches_fts_extractor(self):
        blob = {"content": [
            {"type": "patch", "files": [{"filename": "needle_patch.py"}]},
            {"type": "file", "filename": "needle_file.py"},
            {"type": "tool", "name": "g",
             "state": {"input": {}, "output": "needle_toolout"}},
        ]}
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "div.db")
            _make_v2_db(db, [("ses_d", "div")],
                        [("m1", "ses_d", "assistant", 1, blob)])
            with self._patched(td):
                like_patch = S.search_parts_like("needle", scope="patch", db_path=db)
                like_tool = S.search_parts_like("needle_toolout", scope="tool",
                                                db_path=db)
                fts_patch = S.search("needle", scope="patch", db_path=db)["hits"]
                fts_tool = S.search("needle_toolout", scope="tool", db_path=db)["hits"]
            self.assertEqual(len(like_patch), 2)  # patch + file parts
            self.assertEqual(len(like_tool), 1)  # tool output searched
            self.assertEqual(len(fts_patch), len(like_patch))
            self.assertEqual(len(fts_tool), len(like_tool))

    def test_title_mode_respects_snip_len(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "titles.db")
            _make_v2_db(db, [("ses_long", "x" * 300)])
            with self._patched(td):
                fts.build(db_path=db, sidecar=fts.sidecar_for(db))
                res = S.search("xxx", mode="title", db_path=db, snip_len=20)
            self.assertEqual(res["mode"], "title")
            self.assertTrue(res["hits"])
            self.assertLessEqual(len(res["hits"][0]["snip"]), 21)

    def test_cap_output_includes_suffix_in_cap(self):
        out = bounds.cap_output("x" * 30000)
        self.assertEqual(len(out), bounds.MAX_OUTPUT_CHARS)
        self.assertTrue(out.endswith("[truncated:output-cap]"))


class TestCliSearchLayout(unittest.TestCase):
    def test_cli_search_works_outside_src_dir(self):
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as td:
            pkg = os.path.join(td, "pkg")
            os.makedirs(pkg)
            shutil.copy(os.path.join(repo, "src", "cli_search.py"), pkg)
            os.symlink(os.path.join(repo, "src"), os.path.join(td, "src"))
            proc = subprocess.run(
                [sys.executable, os.path.join(pkg, "cli_search.py"), "--help"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)

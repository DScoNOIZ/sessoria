"""Regressions for reviewer findings in the MCP server/bridge layer.

Covers backup fail-closed, paging, partial-backup acknowledgement, probe/auth
discipline, redaction, malformed rows, parts truncation, JSON-safe capping,
per-message part checks, batched parts queries, LIKE escaping, SESSORIA_CORE
fallback (legacy CHATOP_CORE still honored) and portable deployment examples.
"""

import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "mcp"))

from sessoria import bridge  # noqa: E402
from sessoria import server as S  # noqa: E402

from src import bounds, curate  # noqa: E402
from src.redact import redact  # noqa: E402


def _make_db(path, sessions=(), messages=(), parts=()):
    """Minimal v2-schema DB for offline MCP logic tests."""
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
    for mid, ordinal, ts, data in parts:
        con.execute("INSERT INTO session_part VALUES(?,?,?,?)",
                    (mid, ordinal, ts,
                     data if isinstance(data, str) else json.dumps(data)))
    con.commit()
    con.close()


class TestBackupFailClosed(unittest.TestCase):
    """Findings 1, 3, 9: backups gate destructive execution and survive errors."""

    target = {"sessionID": "ses_b", "messageID": "msg_1"}
    tool = "opencode_session_message_remove"

    def _deny(self, backup, run, **kw):
        with mock.patch.object(bridge, "status_map", return_value={}):
            return S._deny(self.tool, self.target, "ses_b",
                           curate.confirm_hash(self.target), "reason",
                           "private", backup, run, **kw)

    def test_backup_failure_aborts(self):
        ran = []
        out = self._deny(lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                         lambda: ran.append(1) or {"text": "deleted"})
        self.assertFalse(ran)
        self.assertIn("backup failed", out)
        self.assertIn("allowNoBackup", out)

    def test_allow_no_backup_is_explicit_override(self):
        ran = []
        self._deny(lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                   lambda: ran.append(1) or {"text": "deleted"},
                   allow_no_backup=True)
        self.assertTrue(ran)

    def test_partial_backup_requires_ack(self):
        ran = []
        out = self._deny(lambda: {"x": 1}, lambda: ran.append(1),
                         backup_scope="partial: first 20 messages",
                         partial_backup=True)
        self.assertFalse(ran)
        self.assertIn("ackPartialBackup", out)
        self._deny(lambda: {"x": 1}, lambda: ran.append(1),
                   backup_scope="partial: first 20 messages",
                   partial_backup=True, ack_partial_backup=True)
        self.assertTrue(ran)

    def test_run_failure_keeps_backup_in_error(self):
        out = self._deny(lambda: {"payload": "keep-me"},
                         lambda: (_ for _ in ()).throw(RuntimeError("delete boom")))
        body = json.loads(out)
        self.assertIn("delete boom", body["error"])
        self.assertIn("keep-me", body["export_backup"])


class TestSearchPaging(unittest.TestCase):
    """Finding 2: cursor must advance past the first page."""

    def test_pages_advance_to_end(self):
        hits = [{"sid": "s%d" % i, "mid": "m%d" % i, "ts": 0,
                 "role": "user", "snip": "x"} for i in range(25)]

        def fake_core(query, limit=10, **kw):
            return {"hits": hits[:limit], "mode": "fts", "ms": 1}

        with mock.patch.object(S, "_core_search", side_effect=fake_core), \
                mock.patch.object(S._fts, "is_fresh", return_value=True):
            p1 = json.loads(S.logic_search("q", limit=10))
            self.assertEqual(len(p1["hits"]), 10)
            self.assertIn("nextCursor", p1)
            p2 = json.loads(S.logic_search("q", limit=10,
                                           cursor=p1["nextCursor"]))
            self.assertEqual([h["mid"] for h in p2["hits"]],
                             ["m%d" % i for i in range(10, 20)])
            self.assertIn("nextCursor", p2)
            p3 = json.loads(S.logic_search("q", limit=10,
                                           cursor=p2["nextCursor"]))
            self.assertEqual(len(p3["hits"]), 5)
            self.assertNotIn("nextCursor", p3)


class TestTodoPreview(unittest.TestCase):
    """Finding 5: dry-run never re-parses sliced JSON."""

    def test_long_todos_preview_does_not_crash(self):
        todos = json.dumps([{"content": "task %d" % i} for i in range(400)])
        with mock.patch.object(bridge, "bridge_call", return_value={"text": {}}):
            out = S.logic_todo_update(sid="ses_t", todos=todos)
        body = json.loads(out)
        self.assertTrue(body["target"]["todosTruncated"])
        self.assertTrue(any("_snip" in item
                            for item in body["target"]["todos"]))


class TestSummaryGateAtMcpLevel(unittest.TestCase):
    """Finding 6: structural gate at the MCP tool layer."""

    def test_free_text_summary_title_allowed(self):
        with mock.patch.object(bridge, "status_map", return_value={}), \
                mock.patch.object(bridge, "bridge_call",
                                  return_value={"text": {"title": "old"}}):
            out = S.logic_rename(sid="ses_s", title="summary of things",
                                 confirm=True, intent_reason="r")
        self.assertNotIn("summary/compaction", out)
        self.assertIn("renamed", out)

    def test_free_text_todo_allowed(self):
        with mock.patch.object(bridge, "status_map", return_value={}):
            out = S.logic_todo_update(
                sid="ses_s", confirm=True, intent_reason="r",
                todos=json.dumps([{"content": "summary of work"}]))
        self.assertTrue(json.loads(out)["approved"])

    def test_real_compaction_payload_denied(self):
        with self.assertRaises(curate.Denied):
            S._ask_gate("opencode_session_todo_update",
                        {"sessionID": "ses_s",
                         "todos": [{"type": "compaction"}]},
                        "ses_s", True, "r", "private")


class TestRedactJsonSecrets(unittest.TestCase):
    """Finding 7: JSON-style secrets and Basic auth are redacted."""

    def test_json_token_stays_valid_json(self):
        out = redact('{"token": "abcd1234"}')
        self.assertNotIn("abcd1234", out)
        self.assertEqual(json.loads(out), {"token": "***"})

    def test_basic_auth_header(self):
        out = redact("Authorization: Basic dXNlcjpwYXNz")
        self.assertNotIn("dXNlcjpwYXNz", out)
        self.assertIn("basic ***", out)


class TestStatusMapRobust(unittest.TestCase):
    """Finding 8: odd status values degrade instead of raising."""

    def test_non_dict_status_degrades(self):
        payload = {"text": {"a": 5, "b": {"type": "busy"},
                            "c": "idle", "d": None}}
        with mock.patch.object(bridge, "bridge_call", return_value=payload):
            out = bridge.status_map()
        self.assertEqual(out, {"a": "idle", "b": "busy",
                               "c": "idle", "d": "idle"})


class TestTransportErrors(unittest.TestCase):
    """Finding 10: HTTPException becomes ConnectionError and drops the cache."""

    def test_http_exception_becomes_connection_error(self):
        class Boom(http.client.HTTPConnection):
            def __init__(self, *a, **k):
                pass

            def request(self, *a, **k):
                pass

            def getresponse(self):
                raise http.client.BadStatusLine("garbage")

            def close(self):
                pass

        bridge._SERVE_CACHE["base"] = "http://127.0.0.1:4096"
        with (mock.patch.object(bridge.http.client, "HTTPConnection", Boom),
              self.assertRaises(ConnectionError)):
            bridge.bridge_call("GET", "/x",
                               base_url="http://127.0.0.1:4096")
        self.assertIsNone(bridge._SERVE_CACHE["base"])


class TestServeProbe(unittest.TestCase):
    """Finding 4: no auth to arbitrary listeners; serve marker required."""

    class FakeResp:
        def __init__(self, status, ctype, body):
            self.status, self.ctype, self.body = status, ctype, body

        def read(self, n):
            return self.body

        def getheader(self, name):
            return self.ctype

    class FakeConn:
        calls = []
        responses = []

        def __init__(self, host, port, timeout=None):
            pass

        def request(self, method, path, headers=None):
            type(self).calls.append(headers or {})

        def getresponse(self):
            return type(self).responses.pop(0)

        def close(self):
            pass

    def setUp(self):
        TestServeProbe.FakeConn.calls = []
        TestServeProbe.FakeConn.responses = []
        self.patch = mock.patch.object(
            bridge.http.client, "HTTPConnection", TestServeProbe.FakeConn)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_any_http_response_is_not_enough(self):
        self.FakeConn.responses = [self.FakeResp(404, "text/html", b"nope")]
        self.assertFalse(bridge._probe_alive("http://127.0.0.1:5555"))

    def test_json_200_is_serve_marker(self):
        self.FakeConn.responses = [
            self.FakeResp(200, "application/json", b'[{"id": "ses_x"}]')]
        self.assertTrue(bridge._probe_alive("http://127.0.0.1:5555"))

    def test_auth_only_with_evidence(self):
        creds = {"OPENCODE_SERVER_USERNAME": "u",
                 "OPENCODE_SERVER_PASSWORD": "p"}
        with mock.patch.dict(os.environ, creds):
            self.FakeConn.responses = [
                self.FakeResp(401, "text/plain", b"no"),
                self.FakeResp(200, "application/json", b"[]")]
            self.assertFalse(bridge._probe_alive("http://127.0.0.1:5555",
                                                may_auth=False))
            self.assertEqual(len(self.FakeConn.calls), 1)
            self.assertNotIn("Authorization", self.FakeConn.calls[0])
            self.FakeConn.calls = []
            self.FakeConn.responses = [
                self.FakeResp(401, "text/plain", b"no"),
                self.FakeResp(200, "application/json", b"[]")]
            self.assertTrue(bridge._probe_alive("http://127.0.0.1:5555",
                                               may_auth=True))
            self.assertEqual(len(self.FakeConn.calls), 2)
            self.assertIn("Authorization", self.FakeConn.calls[1])


class TestTranscript(unittest.TestCase):
    """Findings 11, 16: skipped rows are reported; parts are batched."""

    def test_unparseable_message_reported(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "t.db")
            _make_db(db, sessions=[("ses_t", "t")],
                     messages=[("m_good", "ses_t", "user", 1,
                                {"text": "hello"}),
                               ("m_bad", "ses_t", "user", 2, "{not json")])
            out = json.loads(S.logic_transcript(sid="ses_t", limit=10,
                                               db_path=db))
        self.assertEqual(out["skipped"], ["m_bad"])
        self.assertEqual([m["mid"] for m in out["messages"]], ["m_good"])

    def test_one_parts_query_per_page(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "t.db")
            messages = [("m%d" % i, "s", "assistant", i, {"content": []})
                        for i in range(1, 4)]
            parts = [("m%d" % i, 0, 1, {"type": "text", "text": "p"})
                     for i in range(1, 4)]
            _make_db(db, sessions=[("s", "t")], messages=messages,
                     parts=parts)
            orig = S._ro.open_ro
            counter = {"n": 0}

            class Counting:
                def __init__(self, con):
                    self._con = con

                def execute(self, sql, params=()):
                    if "session_part" in sql and "message_id IN" in sql \
                            and "COUNT(*)" not in sql:
                        counter["n"] += 1
                    return self._con.execute(sql, params)

                def close(self):
                    self._con.close()

            with mock.patch.object(S._ro, "open_ro",
                                   lambda path=None: Counting(orig(db))):
                out = json.loads(S.logic_transcript(sid="s", limit=10,
                                                   db_path=db))
            self.assertEqual(counter["n"], 1)
            self.assertEqual(len(out["messages"]), 3)


class TestParts(unittest.TestCase):
    """Findings 12, 15: truncation is reported; part check is per message."""

    def test_parts_total_and_truncation(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "t.db")
            parts = [("m1", i, 1, {"type": "text", "text": "p%d" % i})
                     for i in range(205)]
            _make_db(db, sessions=[("s", "t")],
                     messages=[("m1", "s", "assistant", 1, {"content": []})],
                     parts=parts)
            out = json.loads(S.logic_read(sid="s", messageID="m1",
                                         db_path=db))
        self.assertEqual(out["partsShown"], 200)
        self.assertEqual(out["partsTotal"], 205)
        self.assertTrue(out["partsTruncated"])

    def test_parts_required_checks_requested_message(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "t.db")
            _make_db(db, parts=[("m_a", 0, 1,
                                 {"type": "text", "text": "x"})])
            orig = S._ro.open_ro
            with mock.patch.object(S._ro, "open_ro",
                                   lambda path=None: orig(db)):
                S._parts_required("m_a")
                with self.assertRaises(ValueError):
                    S._parts_required("m_b")


class TestOutputCap(unittest.TestCase):
    """Finding 13: capped structured output stays parseable."""

    def test_out_always_parseable(self):
        out = S._out({"x": "y" * 40000})
        body = json.loads(out)
        self.assertTrue(body["truncated"])
        self.assertLessEqual(len(out), bounds.MAX_OUTPUT_CHARS)


class TestListLikeEscaping(unittest.TestCase):
    """Finding 17: LIKE metacharacters are literal."""

    def test_percent_and_underscore(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "t.db")
            _make_db(db, sessions=[("s1", "100% done"), ("s2", "100x done"),
                                   ("s3", "a_b"), ("s4", "axb")])
            pct = json.loads(S.logic_list(search="100%", db_path=db))
            self.assertEqual([h["sid"] for h in pct["hits"]], ["s1"])
            us = json.loads(S.logic_list(search="a_", db_path=db))
            self.assertEqual([h["sid"] for h in us["hits"]], ["s3"])


class TestSessoriaCoreFallback(unittest.TestCase):
    """Finding 18: invalid SESSORIA_CORE falls back to the repo root."""

    def _run(self, core, var="SESSORIA_CORE"):
        env = dict(os.environ)
        env.pop("SESSORIA_CORE", None)
        env.pop("CHATOP_CORE", None)
        env[var] = core
        env["PYTHONPATH"] = os.path.join(ROOT, "mcp")
        return subprocess.run(
            [sys.executable, "-c", "import sessoria.server; print('ok')"],
            cwd=tempfile.gettempdir(), env=env, capture_output=True,
            text=True, timeout=120)

    def test_stale_env_falls_back(self):
        proc = self._run("/nonexistent/sessoria-core")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ok", proc.stdout)
        self.assertIn("has no src/", proc.stderr)

    def test_legacy_env_kept(self):
        proc = self._run(ROOT, var="CHATOP_CORE")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ok", proc.stdout)
        self.assertNotIn("has no src/", proc.stderr)


class TestPortableExamples(unittest.TestCase):
    """Finding 19: committed examples carry no local absolute paths."""

    def test_no_local_paths(self):
        for name in ("hub_add_server.json", "profile_patch.json"):
            path = os.path.join(ROOT, "mcp", name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            json.loads(text)
            self.assertNotIn("/home/", text, name)
            self.assertNotRegex(text, "[А-Яа-яЁё]", name)
        with open(os.path.join(ROOT, "mcp", "quarantine-note.md"),
                  encoding="utf-8") as fh:
            note = fh.read()
        self.assertNotIn("/home/", note)
        self.assertNotRegex(note, "[А-Яа-яЁё]")


class TestBridgePortStreaming(unittest.TestCase):
    """Bounded reads preserve discovery output and streaming order."""

    def test_tail_ports_preserves_newest_first_unique_order(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "opencode.log")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("127.0.0.1:1234\n"
                         "127.0.0.1:2345\n"
                         "127.0.0.1:1234\n"
                         "localhost:3456\n")
            self.assertEqual(bridge._tail_ports(path), [3456, 2345, 1234])

    def test_tail_ports_reads_only_capped_tail(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "opencode.log")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("127.0.0.1:1234\n" + "x" * 128 + "\n"
                         "127.0.0.1:2345\n")
            self.assertEqual(bridge._tail_ports(path, cap=32), [2345])

    def test_proc_listener_ports_streams_lines_without_whole_read(self):
        class NoWholeRead(io.StringIO):
            def read(self, *args, **kwargs):
                raise AssertionError("read() called")

        tcp = (
            "  sl  local_address rem_address   st\n"
            "   0: 0100007F:1F90 00000000:0000 0A\n"
            "   1: 0100007F:1F91 00000000:0000 0A\n"
            "   2: 0100007F:1F90 00000000:0000 0A\n"
            "   3: 0100007F:1F92 00000000:0000 01\n"
            "   4: 0200007F:1F93 00000000:0000 0A\n"
            "malformed\n"
        )
        tcp6 = (
            "  sl  local_address rem_address   st\n"
            "   0: 00000000000000000000000001000000:1F92 "
            "00000000000000000000000000000000:0000 0A\n"
        )

        def fake_open(path, *args, **kwargs):
            if path == "/proc/net/tcp":
                return NoWholeRead(tcp)
            if path == "/proc/net/tcp6":
                return NoWholeRead(tcp6)
            raise OSError(path)

        with mock.patch("builtins.open", fake_open):
            self.assertEqual(bridge._proc_listener_ports(),
                             [8080, 8081, 8082])

    def test_proc_listener_ports_skips_failed_file_and_continues(self):
        class NoWholeRead(io.StringIO):
            def read(self, *args, **kwargs):
                raise AssertionError("read() called")

        tcp6 = (
            "header\n"
            "   0: 00000000000000000000000001000000:1F90 "
            "00000000000000000000000000000000:0000 0A\n"
        )

        def fake_open(path, *args, **kwargs):
            if path == "/proc/net/tcp":
                raise OSError("unavailable")
            return NoWholeRead(tcp6)

        with mock.patch("builtins.open", fake_open):
            self.assertEqual(bridge._proc_listener_ports(), [8080])


class TestManifestParity(unittest.TestCase):
    """Finding 20: tools.json matches the current server manifest."""

    def test_tools_json_equals_manifest(self):
        with open(os.path.join(ROOT, "mcp", "tools.json"),
                  encoding="utf-8") as fh:
            disk = json.load(fh)
        self.assertEqual(disk, S.manifest())


if __name__ == "__main__":
    unittest.main(verbosity=2)

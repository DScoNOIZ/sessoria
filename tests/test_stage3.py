"""Stage 3 gates: MCP cursors/bridge/bounds/tools-manifest + LIVE RO probes."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "mcp"))

from sessoria import bridge, cursors
from sessoria import server as S

from src import ro

DB = os.path.expanduser("~/.local/share/opencode/opencode.db")


class TestCursors(unittest.TestCase):
    def test_roundtrip(self):
        c = cursors.encode_cursor(20)
        self.assertEqual(cursors.decode_cursor(c), 20)
        self.assertEqual(cursors.decode_cursor(None), 0)

    def test_invalid_is_32602(self):
        with self.assertRaises(ValueError) as ctx:
            cursors.decode_cursor("not-a-cursor!!")
        self.assertIn("-32602", str(ctx.exception))

    def test_paging(self):
        rows = list(range(45))
        page, nxt = cursors.page_slice(rows, None, page_size=20)
        self.assertEqual(len(page), 20)
        self.assertIsNotNone(nxt)
        page2, nxt2 = cursors.page_slice(rows, nxt, page_size=20)
        self.assertEqual(page2, list(range(20, 40)))
        _, nxt3 = cursors.page_slice(rows, nxt2, page_size=20)
        self.assertIsNone(nxt3)


class TestBridge(unittest.TestCase):
    def test_allowlist(self):
        with self.assertRaises(PermissionError):
            bridge.check_origin("https://example.com/mcp")
        self.assertTrue(bridge.check_origin("http://127.0.0.1:4096"))

    def test_id_shape(self):
        self.assertEqual(bridge.check_id("ses_abc123", "sid"), "ses_abc123")
        for bad in ["../../etc/passwd", "a;b", "", "x" * 200]:
            with self.assertRaises(ValueError):
                bridge.check_id(bad, "sid")

    def test_query_caps(self):
        with self.assertRaises(ValueError):
            bridge.check_query("x" * 1001)
        with self.assertRaises(ValueError):
            bridge.check_query("(a+)+ exploit")
        self.assertTrue(bridge.check_query("hello world"))


class TestManifest(unittest.TestCase):
    def test_fourteen_tools(self):
        names = sorted(t["name"] for t in S.manifest())
        self.assertEqual(len(names), 14)
        self.assertEqual(set(names), set(S.TOOL_ANNOTATIONS))

    def test_routing_annotations(self):
        by_name = {t["name"]: t for t in S.manifest()}
        for name in ["opencode_session_list", "opencode_session_search",
                     "opencode_session_read", "opencode_session_info",
                     "opencode_session_transcript"]:
            self.assertTrue(by_name[name]["annotations"]["readOnlyHint"], name)
        for name in ["opencode_session_fork", "opencode_session_rename",
                     "opencode_session_part_update", "opencode_session_todo_update"]:
            ann = by_name[name]["annotations"]
            self.assertFalse(ann["readOnlyHint"], name)
            self.assertFalse(ann["destructiveHint"], name)
        for name in ["opencode_session_message_remove", "opencode_session_part_remove",
                     "opencode_session_revert", "opencode_session_unrevert",
                     "opencode_session_remove"]:
            self.assertTrue(by_name[name]["annotations"]["destructiveHint"], name)

    def test_manifest_file_parity(self):
        path = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "mcp", "tools.json")
        with open(path, encoding="utf-8") as fh:
            disk = json.load(fh)
        self.assertEqual(sorted(t["name"] for t in disk),
                         sorted(t["name"] for t in S.manifest()))


class TestGateParity(unittest.TestCase):
    def test_fork_dry_run_preview(self):
        out = S.logic_fork(sid="ses_x")
        body = json.loads(out)
        self.assertIn("confirmHash", body)

    def test_fork_confirm_needs_reason(self):
        out = S.logic_fork(sid="ses_x", confirm=True, intent_reason="")
        self.assertIn("intent_reason", out)

    def test_destructive_preview_then_hash(self):
        from src import curate
        preview = S.logic_message_remove(sid="ses_x", messageID="msg_y")
        self.assertIn("confirmHash", preview)
        target = {"sessionID": "ses_x", "messageID": "msg_y"}
        with self.assertRaises(Exception):
            curate.gate_execute("opencode_session_message_remove",
                                confirmHash="wrong", target=target,
                                session_id="ses_x")

    def test_remove_refuses_current(self):
        out = S.logic_remove(sid="ses_x", current_sid="ses_x",
                             confirmHash="deadbeef", intent_reason="test")
        self.assertIn("current session", out)

    def test_no_direct_sqlite_in_sessoria(self):
        from pathlib import Path
        root = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for name in ["bridge.py", "cursors.py", "server.py"]:
            text = (root / "mcp" / "sessoria" / name).read_text()
            self.assertNotIn("sqlite3.connect", text, name)
            self.assertNotIn("os.system", text, name)
            self.assertNotIn("subprocess", text, name)


class TestLiveRO(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(DB), "no live opencode.db")
    def test_list_search_read_info_transcript(self):
        listed = json.loads(S.logic_list(limit=3))
        self.assertGreater(len(listed["hits"]), 0)
        sid = listed["hits"][0]["sid"]
        found = json.loads(S.logic_search("opencode", mode="auto", limit=5))
        self.assertIn("hits", found)
        self.assertIn(found["mode"], ("fts", "like"))
        info = json.loads(S.logic_info(sid=sid))
        self.assertEqual(info["sid"], sid)
        # one real message id for read/transcript
        import sqlite3
        con = sqlite3.connect("file:%s?immutable=1" % DB, uri=True)
        try:
            mid = con.execute(
                "SELECT id FROM %s WHERE session_id=? LIMIT 1"
                % ro.T_MESSAGE,
                (sid,)).fetchone()[0]
        finally:
            con.close()
        read = json.loads(S.logic_read(sid=sid, messageID=mid))
        self.assertEqual(read["mid"], mid)
        trans = json.loads(S.logic_transcript(sid=sid, limit=3))
        self.assertEqual(trans["sid"], sid)
        for payload in [listed, found, info, read, trans]:
            self.assertLess(len(json.dumps(payload, ensure_ascii=False)), 20000)

    @unittest.skipUnless(os.path.exists(DB), "no live opencode.db")
    def test_search_keys_flat(self):
        found = json.loads(S.logic_search("tool:grep", limit=3))
        for hit in found["hits"]:
            self.assertEqual(sorted(hit), ["mid", "role", "sid", "snip", "ts"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

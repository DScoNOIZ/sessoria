"""Stage 2 gates: curator tiers, confirmHash, busy, force, no-SQL-write, LIVE probes."""

import importlib as _il
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import curate, ro

R = _il.import_module("src.redact")
S = _il.import_module("src.search")

DB = os.path.expanduser("~/.local/share/opencode/opencode.db")


class TestTiers(unittest.TestCase):
    def test_allow(self):
        for t in ["list", "search", "read", "info", "transcript",
                  "opencode_session_search"]:
            self.assertEqual(curate.tier(t), "allow")

    def test_ask(self):
        for t in ["fork", "rename", "part_update", "todo_update"]:
            self.assertEqual(curate.tier(t), "ask")

    def test_deny(self):
        for t in ["message_remove", "part_remove", "revert", "unrevert", "remove"]:
            self.assertEqual(curate.tier(t), "deny")

    def test_unknown(self):
        with self.assertRaises(ValueError):
            curate.tier("drop_database")


class TestTripwires(unittest.TestCase):
    def test_update_without_confirm_denied(self):
        # TRIPWIRE: ASK-tier execute without confirm -> NeedsConfirm (deny)
        with self.assertRaises(curate.NeedsConfirm):
            curate.gate_execute("opencode_session_fork", target={"sessionID": "ses_x"})

    def test_confirm_allows_ask_tier(self):
        out = curate.gate_execute("opencode_session_rename", confirm=True,
                                  target={"sessionID": "ses_x", "title": "t"},
                                  session_id="ses_x")
        self.assertEqual(out["permission"], "session_edit")

    def test_summary_without_force_denied(self):
        # TRIPWIRE: compaction/summary path without force -> Denied
        with self.assertRaises(curate.Denied):
            curate.gate_execute("opencode_session_fork", confirm=True,
                                target={"sessionID": "ses_x",
                                        "part": {"type": "compaction"}},
                                session_id="ses_x", force=False)

    def test_busy_denied(self):
        # TRIPWIRE: busy session -> BusyError (mirror run-state assertNotBusy)
        with self.assertRaises(curate.BusyError):
            curate.gate_execute("opencode_session_fork", confirm=True,
                                target={"sessionID": "ses_busy"},
                                status_map={"ses_busy": "busy"}, session_id="ses_busy")

    def test_destructive_without_hash_denied(self):
        # TRIPWIRE: DENY-tier without confirmHash -> Denied
        with self.assertRaises(curate.Denied):
            curate.gate_execute("opencode_session_remove",
                                target={"sessionID": "ses_x"}, session_id="ses_x")

    def test_destructive_with_hash_allowed(self):
        target = {"sessionID": "ses_x"}
        h = curate.confirm_hash(target)
        out = curate.gate_execute("opencode_session_remove", confirmHash=h,
                                  target=target, session_id="ses_x")
        self.assertEqual(out["permission"], "session_destroy")

    def test_wrong_hash_denied(self):
        with self.assertRaises(curate.Denied):
            curate.gate_execute("opencode_session_revert", confirmHash="deadbeef",
                                target={"sessionID": "s", "messageID": "m"},
                                session_id="s")


class TestGuards(unittest.TestCase):
    def test_no_sql_in_curate(self):
        from pathlib import Path
        src = Path(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "src", "curate.py")).read_text()
        self.assertNotIn("sqlite3", src.lower())
        self.assertNotIn("import sqlite", src.lower())
        self.assertNotIn(".execute(", src)
        for kw in ["INSERT", "UPDATE ", "DELETE", "DROP TABLE"]:
            self.assertNotIn(kw, src)

    def test_current_alias(self):
        self.assertEqual(curate.resolve_sid("current", "ses_abc"), "ses_abc")
        self.assertEqual(curate.resolve_sid("ses_x", "ses_abc"), "ses_x")

    def test_fork_payload_preserves_ids(self):
        # client sends messageID only; parentID/tail_start_id stay server-side
        self.assertEqual(curate.fork_payload("msg_1"), {"messageID": "msg_1"})
        self.assertEqual(curate.fork_payload(), {})

    def test_preview_bounded_redacted(self):
        p = curate.dry_run_preview("opencode_session_part_update",
                                   {"sessionID": "s", "token": "sk-abcdef1234567890"},
                                   session_id="s")
        self.assertNotIn("sk-abcdef", p)
        self.assertLessEqual(len(p), 20000 + 64)
        body = json.loads(p)
        self.assertIn("confirmHash", body)

    def test_backup_capped(self):
        b = curate.export_backup("transcript", {"x": "y" * 50000})
        self.assertLessEqual(len(b), 20000 + 64)

    def test_hash_stable(self):
        t = {"sessionID": "s", "messageID": "m"}
        self.assertEqual(curate.confirm_hash(t), curate.confirm_hash(dict(t)))


class TestCurateFindings(unittest.TestCase):
    """Regressions: busy sid from target, non-idle states, structural summary
    gate ordering, untruncated confirm hash."""

    def test_busy_gate_uses_target_session_id(self):
        with self.assertRaises(curate.BusyError):
            curate.gate_execute("opencode_session_fork", confirm=True,
                                target={"sessionID": "ses_busy"},
                                status_map={"ses_busy": "busy"})

    def test_non_idle_states_block(self):
        for state in ("busy", "retry", {"type": "busy"}, "weird"):
            with self.assertRaises(curate.BusyError, msg=repr(state)):
                curate.assert_not_busy({"ses_b": state}, "ses_b")
        curate.assert_not_busy({"ses_b": "idle"}, "ses_b")
        curate.assert_not_busy({}, "ses_b")

    def test_summary_gate_matches_structure_not_substrings(self):
        curate.check_no_summary_without_force({"title": "summary of work"})
        for payload in ({"summary": "x"}, {"part": {"type": "compaction"}},
                        {"include": "skip-compaction"}, [{"type": "summary"}]):
            with self.assertRaises(curate.Denied, msg=repr(payload)):
                curate.check_no_summary_without_force(payload)

    def test_confirm_checked_before_summary(self):
        target = {"sessionID": "s", "part": {"type": "compaction"}}
        with self.assertRaises(curate.NeedsConfirm):
            curate.gate_execute("opencode_session_fork", target=target,
                                session_id="s")
        with self.assertRaises(curate.Denied) as ctx:
            curate.gate_execute("opencode_session_remove", target=target,
                                session_id="s")
        self.assertIn("deny-by-default", str(ctx.exception))

    def test_confirm_hash_not_truncated(self):
        self.assertEqual(len(curate.confirm_hash({"a": 1})), 64)


class TestLiveRO(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(DB), "no live opencode.db")
    def test_live_list_search_read(self):
        # LIVE 1: list-like (latest sessions) -> search -> read one hit session
        import sqlite3
        con = sqlite3.connect(f"file:{DB}?immutable=1", uri=True)
        try:
            rows = con.execute(
                "SELECT id,title FROM %s ORDER BY time_updated DESC LIMIT 3"
                % ro.T_SESSION).fetchall()
        finally:
            con.close()
        self.assertGreater(len(rows), 0)
        sid = rows[0][0]
        res = S.search("opencode", mode="auto", limit=5, ensure_sidecar=False)
        self.assertIn("hits", res)
        got = S.search("opencode", mode="title", limit=3, ensure_sidecar=False)
        self.assertEqual(got["mode"], "title")
        # read: messages of most recent session (RO)
        con = sqlite3.connect(f"file:{DB}?immutable=1", uri=True)
        try:
            msgs = con.execute(
                "SELECT id FROM %s WHERE session_id=? "
                "ORDER BY time_created DESC LIMIT 5" % ro.T_MESSAGE,
                (sid,)).fetchall()
        finally:
            con.close()
        self.assertIsInstance(msgs, list)


if __name__ == "__main__":
    unittest.main(verbosity=2)

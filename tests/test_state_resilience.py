"""One broken part never blanks the page: the rest still opens, and the broken part says what went wrong."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import app, winclient

ROWS = [{"record_id": "rec1", "编号": 1, "标题": "写周报", "状态": ["进行中"], "执行方": ["我"]},
        {"record_id": "rec2", "编号": 2, "标题": "坏掉的一条", "状态": ["进行中"], "原话引用": "BAD"},
        {"record_id": "rec3", "编号": 3, "标题": "定发布日期", "状态": ["待确认"]}]


class PageData(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "state").mkdir()
        winclient.ensure_config(self.root)   # a first start, like the Windows client's
        patch("agent_matrix.snapshot._snapshot", return_value={"rows": ROWS}).start()
        patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"}).start()
        # The release poll runs independently and can outlive this temporary profile.
        patch("agent_matrix.update.check_soon").start()
        self.addCleanup(patch.stopall)

    def test_fresh_windows_install_does_not_restart_a_live_listener_without_meetings(self):
        from datetime import datetime
        from agent_matrix import monitor
        from agent_matrix.state import State
        from agent_matrix.timeutil import TZ
        now = datetime(2026, 11, 26, 15, tzinfo=TZ)
        state = State(self.root / "state/state.db")
        try:
            state.set("listen:heartbeat", now.isoformat())
        finally:
            state.close()
        view = monitor.build(self.root, now)
        self.assertFalse(view["auto_restart_listener"])
        self.assertNotIn("AI 员工没在检查", [issue["title"] for issue in view["issues"]])

    def test_a_part_that_fails_is_named_and_the_rest_still_shows(self):
        with patch("agent_matrix.local_sessions.view", side_effect=OSError("no such folder")):
            state = app.build_state(self.root)
        self.assertEqual([i["n"] for i in state["items"]], [1, 2, 3])
        self.assertIn("本机 AI 会话", state["broken"])
        self.assertIn("暂时没能显示", state["broken"]["本机 AI 会话"])
        self.assertEqual(state["local_sessions"], [])

    def test_settings_reader_reuses_connection_and_sees_commits_in_its_workspace(self):
        from agent_matrix import thread
        other = self.root / "another"
        thread.set_setting(other, "engine", "other")
        with thread.settings_reader(self.root):
            with patch.object(thread, "_db", wraps=thread._db) as opened:
                self.assertEqual(thread.setting(self.root, "engine", "default"), "default")
                self.assertIsNone(thread.setting(self.root, "guide_version"))
                opened.assert_not_called()
                self.assertEqual(thread.setting(other, "engine"), "other")
                opened.assert_called_once_with(other)
            thread.set_setting(self.root, "engine", "chosen")
            self.assertEqual(thread.setting(self.root, "engine"), "chosen")
        with patch.object(thread, "_db", wraps=thread._db) as opened:
            self.assertEqual(thread.setting(self.root, "engine"), "chosen")
            opened.assert_called_once_with(self.root)

    def test_signed_out_state_does_not_open_workspace_settings(self):
        with patch("agent_matrix.account_gate.status", return_value={"allowed": False, "state": "login"}), \
                patch("agent_matrix.thread.settings_reader", side_effect=AssertionError("read private data")):
            self.assertFalse(app.build_state(self.root)["gate"]["allowed"])

    def test_one_broken_item_is_left_out_and_the_others_stay(self):
        real = app._clean
        with patch.object(app, "_clean", side_effect=lambda v: (_ for _ in ()).throw(ValueError("odd quote")) if v == "BAD" else real(v)):
            state = app.build_state(self.root)
        self.assertEqual([i["n"] for i in state["items"]], [1, 3])
        self.assertIn("事项 #2", state["broken"])

    def test_a_healthy_page_has_nothing_broken(self):
        self.assertEqual(app.build_state(self.root)["broken"], {})


class OneCopy(unittest.TestCase):
    """Two copies starting at once (the installer's start next to the owner's) must not split the page from its data."""

    def test_two_copies_making_the_token_at_once_end_up_with_one_token(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            real_open = os.open

            def other_copy_first(path, flags, mode=0o777):
                if flags & os.O_EXCL and not Path(path).exists():
                    Path(path).write_text("a" * 32)      # the other copy wrote its token a moment earlier
                return real_open(path, flags, mode)
            with patch("os.open", side_effect=other_copy_first):
                self.assertEqual(app.token(root), "a" * 32)
            self.assertEqual(app.token(root), "a" * 32)

    def test_a_second_background_program_for_the_same_data_stops_at_once(self):
        from agent_matrix import listen
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "config.yaml").write_text("{}", encoding="utf-8")
            first, second = listen.Listener(Path(d) / "config.yaml"), listen.Listener(Path(d) / "config.yaml")
            self.assertTrue(first.only_copy())
            self.assertFalse(second.only_copy())
            first._only.close()                           # the first one ends: the next start may serve
            self.assertTrue(second.only_copy())
            second._only.close()

    def test_a_second_server_cannot_take_a_port_already_served(self):
        import os
        import socket
        self.assertEqual(app._Server.allow_reuse_address, os.name != "nt")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "state").mkdir()
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            # This test owns only the server socket, not a background command queue.
            with patch("agent_matrix.commands.Commands"):
                first = app.make_server(d, port)
            try:
                with self.assertRaises(OSError):
                    app.make_server(d, port)
            finally:
                first.server_close()


if __name__ == "__main__":
    unittest.main()


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()

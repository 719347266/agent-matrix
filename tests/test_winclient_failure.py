import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_matrix import winclient as w


class WinclientFailure(unittest.TestCase):
    def test_exit_code_and_log_tail_are_reported(self):
        root = Path(tempfile.mkdtemp())
        (root / "logs").mkdir()
        (root / "logs/listen.log").write_text("Traceback\nImportError: boom\n", encoding="utf-8")
        proc = subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])
        proc.wait()
        state, tail = w.failure_text(root, proc)
        self.assertIn("退出码 3", state)
        self.assertIn("ImportError: boom", tail)

    def test_port_taken_by_another_program_is_named(self):
        root = Path(tempfile.mkdtemp())
        (root / "logs").mkdir()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            url = f"http://127.0.0.1:{s.getsockname()[1]}/"
            state, _ = w.failure_text(root, None, url)
        self.assertIn("占用", state)

    def test_start_gives_up_at_once_when_listener_died(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        keeper = w.Keeper(tempfile.mkdtemp(), "http://127.0.0.1:9/")
        keeper.proc = dead
        orig, w.serving = w.serving, lambda url: False
        try:
            w.start_listener, saved = (lambda root: dead), w.start_listener
            self.assertFalse(keeper.start(wait=30))
        finally:
            w.serving, w.start_listener = orig, saved



class ConfigTolerance(unittest.TestCase):
    def test_unknown_key_and_bad_value_do_not_stop_startup(self):
        from agent_matrix.config import load
        root = Path(tempfile.mkdtemp())
        (root / "config.yaml").write_text("app_port: 47999\nremoved_in_this_version: true\nchat_extract_from: [1]\n", encoding="utf-8")
        config = load(root / "config.yaml")
        self.assertEqual(config.app_port, 47999)
        note = (root / "config-ignored.txt").read_text(encoding="utf-8")
        self.assertIn("removed_in_this_version", note)
        self.assertIn("chat_extract_from", note)
        self.assertIn("removed_in_this_version", (root / "config.yaml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

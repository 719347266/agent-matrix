import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from agent_matrix import app, winclient, winstartup


class Startup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_ready_requires_same_data_root(self):
        server = app.make_server(self.root, 0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/"
        self.assertEqual(winstartup.probe(self.root, url), "ready")
        other = self.root/"other"
        (other/"state").mkdir(parents=True)
        (other/"state/app-token").write_text("1"*32)
        self.assertEqual(winstartup.probe(other, url), "occupied")

    def test_reuse_and_timeout(self):
        receipt = winstartup.Receipt(self.root,"a"*32)
        proc = Mock(pid=10)
        proc.poll.return_value = None
        keeper = winclient.Keeper(self.root,"http://127.0.0.1:49999/")
        with patch.object(winstartup,"probe",return_value="ready"),patch.object(winclient,"start_listener") as run:
            self.assertTrue(keeper.start(receipt=receipt))
            run.assert_not_called()
        with patch.object(winstartup,"probe",return_value="down"),patch.object(winclient,"start_listener",return_value=proc):
            self.assertFalse(keeper.start(wait=0,receipt=receipt))
            self.assertEqual(keeper.failure,"timeout")

    def test_steps_append_while_window_has_file_open(self):
        receipt = winstartup.Receipt(self.root, "c" * 32)
        with receipt.path.open(encoding="ascii") as reader:
            self.assertEqual(json.loads(reader.readline())["step"], 0)
            receipt.mark("checked", 1)
            self.assertEqual(json.loads(reader.readline())["step"], 1)

    def test_shareable_diagnostics_exclude_free_text(self):
        path = self.root/"logs/listen.log"
        path.parent.mkdir()
        path.write_text("private@example.test token=sample\nFileNotFoundError: private-fixture-name\n", encoding="utf8")
        self.assertEqual(winstartup.safe_tail(self.root),["FileNotFoundError"])
        with self.assertRaises(ValueError):
            winstartup.Receipt(self.root,"../bad")

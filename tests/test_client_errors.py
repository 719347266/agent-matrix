"""Errors the page reports land in logs/debug.log: once per repeat window, rate-limited, nothing of the items."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from agent_matrix import app, client_errors


class ClientErrors(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        client_errors._SEEN.clear()
        client_errors._TIMES.clear()

    def log(self):
        path = self.root / "logs" / "debug.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def test_written_once_with_where_version_and_view(self):
        body = {"where": "render:page:all", "message": "x is not a function", "stack": "TypeError: x is not a function\n  at allPage (items.js:12:3)\n  at draw (frame.js:40:1)",
                "page": "abc123", "view": "all", "tab": "", "detail": True, "agent": "Mozilla/5.0 AppleWebKit"}
        self.assertTrue(client_errors.record(self.root, body, now=1000))
        self.assertFalse(client_errors.record(self.root, body, now=1100), "the same error again within ten minutes is not written twice")
        self.assertTrue(client_errors.record(self.root, body, now=1000 + client_errors.SAME_GAP + 1))
        line = self.log().splitlines()[0]
        for part in ["[client-error]", "where=render:page:all", "page=abc123", "view=all", "item_open=yes", "message=x is not a function",
                     "at allPage (items.js:12:3) | at draw (frame.js:40:1)"]:
            self.assertIn(part, line)

    def test_rate_limited_and_empty_skipped(self):
        self.assertFalse(client_errors.record(self.root, {"where": "x"}, now=1))
        written = sum(client_errors.record(self.root, {"where": "w", "message": f"error {i}"}, now=2) for i in range(client_errors.PER_MINUTE + 10))
        self.assertEqual(written, client_errors.PER_MINUTE)
        self.assertTrue(client_errors.record(self.root, {"where": "w", "message": "later"}, now=70))

    def test_route_needs_the_token_but_not_a_sign_in(self):
        server = app.make_server(self.root, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(headers):
            c = http.client.HTTPConnection("127.0.0.1", server.server_port)
            c.request("POST", "/api/client-error", json.dumps({"where": "render", "message": "boom", "view": "sys"}), {"Content-Type": "application/json", **headers})
            r = c.getresponse()
            data = r.read()
            c.close()
            return r.status, data

        self.assertEqual(post({})[0], 403, "no token, no write")
        status, data = post({"X-Xinxiang-Token": server.token})
        self.assertEqual(status, 200, "reported even when nobody is signed in on this computer")
        self.assertTrue(json.loads(data)["written"])
        self.assertIn("message=boom", self.log())


if __name__ == "__main__":
    unittest.main()

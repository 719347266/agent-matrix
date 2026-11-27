"""API Key 驱动: the owner's own address and key, in Anthropic's format (Claude Code) or OpenAI's (Codex, Responses API);
the provider's own model list is fetched for the menus."""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from agent_matrix import modelcheck
from agent_matrix.engines import ApiRun, api_format, failure_text
from agent_matrix.models import Config


class FakeProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer good":
            self.send_response(401)
            self.end_headers()
            return
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "chat-b"}, {"id": "text-embedding-3-small"}, {"id": "chat-a"}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class ApiFormatTest(unittest.TestCase):
    def openai(self, **kw):
        return Config(worker_api_provider="custom", worker_api_format="openai", worker_api_base_url="https://relay.example/v1/",
                      worker_api_key="sk-x", worker_api_model="m1", **kw)

    def test_format_follows_choice_then_provider(self):
        self.assertEqual(api_format(Config(worker_api_provider="deepseek")), "anthropic")
        self.assertEqual(api_format(Config(worker_api_provider="openai")), "openai")
        self.assertEqual(api_format(Config(worker_api_provider="custom")), "anthropic")
        self.assertEqual(api_format(self.openai()), "openai")

    def test_openai_format_runs_codex_with_the_owners_provider(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("agent_matrix.engines.codex_binary", return_value="/bin/codex"):
            run = ApiRun(self.openai(), Path(d), ephemeral=True)
            argv, env = run.argv(), run.env()
        self.assertTrue(run.openai)
        self.assertEqual(argv[:2], ["/bin/codex", "exec"])
        self.assertIn('model_providers.xiaobo_api.wire_api="responses"', argv)
        self.assertIn('model_providers.xiaobo_api.base_url="https://relay.example/v1"', argv)
        self.assertEqual(argv[argv.index("-m") + 1], "m1")
        self.assertEqual(env["XIAOBO_API_KEY"], "sk-x")
        self.assertNotIn("sk-x", " ".join(argv), "the key goes by the environment, not the command line")

    def test_a_subclass_made_around_it_keeps_its_own_steps(self):
        seen = []

        class Probe(ApiRun):
            def _event(self, line, on_event):
                seen.append(line)
                super()._event(line, on_event)

        with tempfile.TemporaryDirectory() as d, mock.patch("agent_matrix.engines.codex_binary", return_value="/bin/codex"):
            run = Probe(self.openai(), Path(d), ephemeral=True)
            run._event(json.dumps({"type": "thread.started", "thread_id": "t-1"}), None)
        self.assertEqual(len(seen), 1)
        self.assertEqual(run.thread, "t-1", "Codex's events are read the Codex way")

    def test_a_conversation_begun_in_the_other_format_starts_afresh(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            claude = Config(worker_api_provider="deepseek", worker_api_key="k")
            self.assertEqual(ApiRun(claude, folder, thread="c-1").thread, "c-1")
            self.assertEqual((folder / ".api-format").read_text(), "anthropic")
            self.assertIsNone(ApiRun(self.openai(), folder, thread="c-1").thread)
            self.assertEqual(ApiRun(self.openai(), folder, thread="o-1").thread, "o-1")
        with tempfile.TemporaryDirectory() as d:   # begun before formats were told apart: Claude's
            self.assertIsNone(ApiRun(self.openai(), Path(d), thread="old").thread)

    def test_chat_completions_only_is_explained(self):
        text = failure_text("api", ["ERROR: unexpected status 404 Not Found: POST https://api.deepseek.com/v1/responses"])
        self.assertIn("Responses", text)
        self.assertIn("/anthropic", text)


class ApiSetupInTerminalTest(unittest.TestCase):
    """「让小波来接」 with an API Key: the terminal runs 小波's own command, which opens that AI with the key in its
    environment; the key is never typed into the terminal."""

    def test_terminal_line_has_no_key(self):
        from agent_matrix import local_sessions
        cfg = Config(worker_api_provider="deepseek", worker_api_key="sk-secret")
        with tempfile.TemporaryDirectory() as d, mock.patch("agent_matrix.engines.claude_binary", return_value="/bin/claude"), \
                mock.patch("agent_matrix.setupshim._cmd", return_value="/x/xinxiang-setup"), \
                mock.patch("agent_matrix.local_sessions._windows", return_value=False), \
                mock.patch("agent_matrix.sessions.open_terminal") as opened:
            local_sessions.setup_in_terminal(Path(d), cfg, "api", "wechat")
        line = opened.call_args[0][0]
        self.assertEqual(line, "/x/xinxiang-setup connect wechat")
        self.assertNotIn("sk-secret", line)

    def test_interactive_session_carries_key_in_environment(self):
        from agent_matrix.engines import api_interactive
        with mock.patch("agent_matrix.engines.codex_binary", return_value="/bin/codex"):
            argv, env = api_interactive(Config(worker_api_provider="custom", worker_api_format="openai",
                                               worker_api_base_url="https://r/v1", worker_api_key="sk-o", worker_api_model="m"), "接微信")
        self.assertEqual((argv[0], argv[-1]), ("/bin/codex", "接微信"))
        self.assertNotIn("exec", argv)
        self.assertNotIn("sk-o", " ".join(argv))
        self.assertEqual(env["XIAOBO_API_KEY"], "sk-o")

    def test_windows_opens_a_console_window_not_osascript(self):
        from agent_matrix import local_sessions
        with tempfile.TemporaryDirectory() as d, mock.patch("agent_matrix.local_sessions._windows", return_value=True), \
                mock.patch("subprocess.Popen") as popen, \
                mock.patch("agent_matrix.workenv.claude_binary", return_value="C:/bin/claude.cmd"), \
                mock.patch("agent_matrix.sessions.open_terminal") as mac:
            local_sessions.setup_in_terminal(Path(d), Config(), "claude", "feishu")
        mac.assert_not_called()
        argv = popen.call_args[0][0]
        self.assertEqual(argv[0], "C:/bin/claude.cmd")
        self.assertIn("飞书", argv[1])

    def test_missing_key_is_said_before_a_terminal_opens(self):
        from agent_matrix import local_sessions
        from agent_matrix.models import MatrixError
        with mock.patch("agent_matrix.sessions.open_terminal") as opened, mock.patch("subprocess.Popen") as popen, \
                tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(MatrixError, "API Key 还没填好"):
                local_sessions.setup_in_terminal(Path(d), Config(worker_api_provider="deepseek"), "api", "feishu")
        opened.assert_not_called()
        popen.assert_not_called()


class ApiModelListTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeProvider)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def cfg(self, base, key="good", fmt="openai"):
        return Config(worker_api_provider="custom", worker_api_format=fmt, worker_api_base_url=base, worker_api_key=key)

    def test_lists_chat_models_sorted(self):
        self.assertEqual(modelcheck.api_fetch(self.cfg(self.base)), (["chat-a", "chat-b"], ""))

    def test_anthropic_address_lists_at_the_providers_root(self):
        names, _ = modelcheck.api_fetch(self.cfg(self.base + "/anthropic", fmt="anthropic"))
        self.assertEqual(names, ["chat-a", "chat-b"])

    def test_wrong_key_is_said_plainly(self):
        names, error = modelcheck.api_fetch(self.cfg(self.base, key="bad"))
        self.assertEqual(names, [])
        self.assertIn("API Key 不对", error)

    def test_kept_with_the_key_it_was_fetched_for(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            out = modelcheck.api_list(root, self.cfg(self.base))
            self.assertEqual([m["value"] for m in out["models"]], ["chat-a", "chat-b"])
            self.assertEqual(modelcheck.known(root, "api")["sig"], modelcheck.api_sig(self.cfg(self.base)))
            self.assertNotEqual(modelcheck.api_sig(self.cfg(self.base, key="other")), out["sig"])


if __name__ == "__main__":
    unittest.main()

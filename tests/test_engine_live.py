"""边想边出字：三种本机 AI 的事件，都变成「说的话」和「做的一步」，页面照着显示。"""
import unittest
import unittest.mock

from agent_matrix.engines import ClaudeRun, CodexRun, GeminiRun, engine_name, failure_text, step_label
from agent_matrix.models import Config
from agent_matrix.workenv import parse_scutil_proxy


class LiveTests(unittest.TestCase):
    def test_claude_words_as_they_come_and_its_steps(self):
        delta = {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "我先"}}}
        self.assertEqual(ClaudeRun.live(delta), [("text+", "我先")])
        said = {"type": "assistant", "message": {"content": [{"type": "text", "text": "我先查一下"},
                                                             {"type": "tool_use", "name": "Grep", "input": {"pattern": "#118"}}]}}
        self.assertEqual(ClaudeRun.live(said), [("text", "我先查一下"), ("step", "搜 #118")])
        helper = {**said, "parent_tool_use_id": "t1"}
        self.assertEqual(ClaudeRun.live(helper), [], "a helper's own steps stay inside the helper")
        self.assertEqual(ClaudeRun.live({"type": "result", "result": "x"}), [])

    def test_only_a_conversation_asks_claude_for_words_as_they_come(self):
        with unittest.mock.patch("agent_matrix.engines.claude_binary", lambda c: "/bin/claude"), \
                unittest.mock.patch("agent_matrix.engines.owner_claude_memory", lambda: "/tmp/m"):
            self.assertIn("--include-partial-messages", ClaudeRun(Config(), "/tmp", stream=True).argv())
            self.assertNotIn("--include-partial-messages", ClaudeRun(Config(), "/tmp").argv())

    def test_claude_sandbox_reaches_local_ports_only_when_allowed(self):
        import json
        def network(config):
            argv = ClaudeRun(config, "/tmp").argv()
            sandbox = json.loads(argv[argv.index("--settings") + 1])["sandbox"]
            self.assertTrue(sandbox["enabled"], "the sandbox stays on either way")
            return sandbox["network"]
        with unittest.mock.patch("agent_matrix.engines.claude_binary", lambda c: "/bin/claude"), \
                unittest.mock.patch("agent_matrix.engines.owner_claude_memory", lambda: "/tmp/m"):
            self.assertNotIn("localhost", network(Config())["allowedDomains"])
            opened = network(Config(worker_sandbox_local=True))
            self.assertIn("localhost", opened["allowedDomains"])
            self.assertTrue(opened["allowLocalBinding"])
            self.assertNotIn("localhost", network(Config())["allowedDomains"], "the class default is not changed")

    def test_codex_messages_and_commands(self):
        cmd = {"type": "item.started", "item": {"type": "command_execution", "command": "/bin/zsh -lc 'rg -n 118 计划'"}}
        self.assertEqual(CodexRun.live(cmd), [("step", "执行一步操作")])
        spaced = {"type": "item.started", "item": {"type": "command_execution",
                                                   "command": '/Users/a/Application Support/rt/zsh -lc "sed -n \'2p\' note.md"'}}
        self.assertEqual(CodexRun.live(spaced), [("step", "执行一步操作")])
        done = {"type": "item.completed", "item": {"type": "agent_message", "text": "好的。"}}
        self.assertEqual(CodexRun.live(done), [("text", "好的。")])
        files = {"type": "item.started", "item": {"type": "file_change", "changes": [{"path": "/a/动作.json"}]}}
        self.assertEqual(CodexRun.live(files), [("step", "改 动作.json")])
        self.assertEqual(CodexRun.live({"type": "item.completed", "item": {"type": "command_execution"}}), [])

    def test_gemini(self):
        self.assertEqual(GeminiRun.live({"type": "message", "role": "assistant", "content": "嗯", "delta": True}), [("text+", "嗯")])
        self.assertEqual(GeminiRun.live({"type": "tool_use", "tool_name": "read_file", "parameters": {"file_path": "/a/b.md"}}),
                         [("step", "读 b.md")])

    def test_step_labels_read_like_a_person(self):
        self.assertEqual(step_label("WebFetch", {"url": "https://feishu.cn/docx/abc"}), "看网页 feishu.cn")
        self.assertEqual(step_label("mcp__lark__docs_fetch", {}), "调用工具")
        self.assertEqual(step_label("Bash", {"command": "x" * 200}), "执行一步操作")
        self.assertEqual(step_label("Weird", None), "用 Weird")

    def test_claude_gets_the_macs_proxy_when_started_from_xinxiang(self):
        out = """<dictionary> {
  ExceptionsList : <array> {
    0 : captive.apple.com
    1 : *.local
    2 : 10.0.0.0/8
  }
  HTTPEnable : 1
  HTTPPort : 1082
  HTTPProxy : 127.0.0.1
  HTTPSEnable : 1
  HTTPSPort : 1083
  HTTPSProxy : 127.0.0.1
}"""
        self.assertEqual(parse_scutil_proxy(out), {"HTTPS_PROXY": "http://127.0.0.1:1083", "HTTP_PROXY": "http://127.0.0.1:1082",
                                                   "NO_PROXY": "localhost,127.0.0.1,captive.apple.com,.local"})
        self.assertEqual(parse_scutil_proxy("<dictionary> {\n  HTTPEnable : 0\n}"), {})
        proxy = {"HTTPS_PROXY": "http://127.0.0.1:1083"}
        with unittest.mock.patch("agent_matrix.engines.system_proxy", lambda: proxy), \
                unittest.mock.patch("agent_matrix.engines._env", lambda c: {"PATH": "/bin"}):
            self.assertEqual(ClaudeRun(Config(), "/tmp").env()["HTTPS_PROXY"], "http://127.0.0.1:1083")
        with unittest.mock.patch("agent_matrix.engines.system_proxy", lambda: proxy), \
                unittest.mock.patch("agent_matrix.engines._env", lambda c: {"https_proxy": "http://own:1"}):
            self.assertNotIn("HTTPS_PROXY", ClaudeRun(Config(), "/tmp").env(), "a proxy the owner set wins")

    def test_why_there_was_no_answer(self):
        self.assertEqual(engine_name(type("Probe", (ClaudeRun,), {})), "claude")
        self.assertEqual(engine_name(object), "")
        self.assertIn("没登录", failure_text("claude", ["Not logged in · Please run /login"]))
        self.assertEqual(failure_text("codex", [], True, "6 分钟"), "超时了（6 分钟没回）")
        self.assertIn("API Key", failure_text("api", ["Error: 401 Unauthorized"]))



if __name__ == "__main__":
    unittest.main()

"""用户看得见的文字不出现命令行名、本机路径、提示词文件名、内部模块名、堆栈；技术细节只进调试日志。"""
import json
import tempfile
import unittest
from pathlib import Path

from agent_matrix import activity, engines, inbox, redact, thread, xiaobo_chat

NASTY = [
    "Traceback (most recent call last):\n  File \"/Users/miles/code/agent_matrix/engines.py\", line 88, in run\nKeyError: 'x'",
    "找不到 GPT 命令行（codex）。在 config.yaml 的 worker_codex 写上它的路径。",
    "exec failed: codex exec --json -m gpt-5 in /Users/miles/Library/Application Support/Superlist/state/xiaobo",
    "读取 prompts/talk.md 失败",
    "agent_matrix.xiaobo_chat.answer() 出错 (xiaobo_chat.py:812)",
    "claude -p --output-format stream-json 退出码 1",
    "C:\\Users\\Lin\\AppData\\Local\\Superlist\\state\\items.db is locked",
    "lark-cli docs +fetch 返回了 401",
    "subprocess.CalledProcessError: Command '['/usr/bin/git']' returned non-zero",
    "token sk-abcdefghijklmnop1234 leaked",
]


class Words(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_every_nasty_text_comes_out_clean_and_the_original_goes_to_the_debug_log(self):
        for text in NASTY:
            self.assertIsNotNone(redact.leaks(text), text)
            out = redact.user_text(text, root=self.root)
            self.assertIsNone(redact.leaks(out), f"{text!r} → {out!r}")
        log = (self.root / "logs/debug.log").read_text(encoding="utf-8")
        self.assertIn("Traceback", log)
        self.assertIn("/Users/miles", log)

    def test_ordinary_words_are_left_alone(self):
        for text in ["AI 正在执行", "本机 Claude 的额度用完了，18:30 恢复", "改 方案.docx", "已照办：118 + 先不做原型"]:
            self.assertEqual(redact.user_text(text, root=self.root), text)

    def test_engine_failures_never_show_what_the_program_printed(self):
        raw = ["Traceback (most recent call last):", '  File "/Users/miles/x/engines.py", line 3, in <module>', "ValueError: boom at /Users/miles/secret"]
        got = engines.diagnose("codex", raw)
        self.assertIsNone(redact.leaks(got["text"]), got["text"])
        got = engines.diagnose("claude", ["error: claude -p failed in /Users/miles/p"])
        self.assertIsNone(redact.leaks(got["text"]), got["text"])
        for engine in ("codex", "claude", "gemini"):
            for fn in (engines.CodexRun, engines.ClaudeRun, engines.GeminiRun):
                pass
        self.assertIsNone(redact.leaks(engines.step_label("Bash", {"command": "claude -p 'hi' > /Users/miles/out.txt"})))
        self.assertIsNone(redact.leaks(engines.step_label("Read", {"file_path": "/Users/miles/prompts/talk.md"})))
        self.assertIsNone(redact.leaks(engines.step_label("mcp__lark__send", {})))

    def test_engine_install_messages_are_product_words(self):
        import re
        src = Path(engines.__file__).read_text(encoding="utf-8")
        for msg in re.findall(r'MatrixError\((?:f)?"([^"]+)"', src):
            self.assertIsNone(redact.leaks(msg), msg)
            self.assertNotIn("config.yaml", msg)

    def test_the_places_a_person_reads_go_through_it(self):
        thread.add(self.root, "rec1", "ai", "step", "运行 python3 -m agent_matrix.worker in /Users/miles/x")
        thread.add(self.root, "rec1", "ai", "error", "Traceback (most recent call last):\nValueError")
        for m in thread.history(self.root)["rec1"]["messages"]:
            self.assertIsNone(redact.leaks(m["text"]), m["text"])
        thread.add(self.root, "rec1", "me", "say", "帮我看 /Users/miles/方案.docx")   # the owner's own words are theirs
        self.assertIn("/Users/miles/方案.docx", thread.history(self.root)["rec1"]["messages"][-1]["text"])
        activity.log(self.root, "error", "领活出错 agent_matrix.drive", detail="KeyError: 'x' at /Users/miles/p")
        events = json.dumps(activity.recent(self.root) if hasattr(activity, "recent") else [], ensure_ascii=False)
        self.assertIsNone(redact.leaks(events), events)
        inbox.add(self.root, "job-failed:x:1", "做事失败：Traceback (most recent call last): File \"/Users/miles/a.py\", line 1", kind="system")
        for m in inbox.messages(self.root):
            self.assertIsNone(redact.leaks(m["title"] + m.get("summary", "")), m)

    def test_api_answers(self):
        from agent_matrix import app
        got = app._product_words({"ok": False, "error": "ValueError: bad /Users/miles/x", "reply": "出错了：KeyError"}, 500)
        self.assertEqual(got["error"], redact.GENERIC)
        self.assertIsNone(redact.leaks(got["reply"]))
        self.assertEqual(app._product_words({"text": "改 /Users/miles/a.py"}, 200)["text"], "改 /Users/miles/a.py", "chat text is not touched")

    def test_the_log_page_drops_stacks_and_paths(self):
        lines = redact.clean_lines(["10:00 listener started http://127.0.0.1:47865/", "Traceback (most recent call last):",
                                    '  File "/Users/miles/a.py", line 3, in f', "ValueError: x", "10:01 读 /Users/miles/Library/x 出错"])
        self.assertEqual(len(lines), 2)
        for l in lines:
            self.assertIsNone(redact.leaks(l), l)


if __name__ == "__main__":
    unittest.main()

"""和小波说话：本人问，小波带着手上的事回答；本人明确要它办的，它去办，办了什么写在回复下面；同一天接着聊。"""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from agent_matrix import xiaobo, xiaobo_chat
from agent_matrix.models import Config

ROWS = [{"record_id": "r118", "编号": 118, "标题": "人生模拟器开脑洞", "状态": "待验收", "执行方": "AI", "截止日": "2026-11-28"},
        {"record_id": "r52", "编号": 52, "标题": "发送新的招聘JD", "状态": "未开始", "执行方": "我"}]


class FakeRun:
    THREAD_FILE = ".fake-session"
    seen = []
    reply = {"say": "好。", "actions": []}

    def __init__(self, config, folder, thread=None, timeout_minutes=None, **k):
        self.folder, self.thread = Path(folder), thread

    def run(self, prompt):
        FakeRun.seen.append((self.thread, prompt))
        (self.folder / "回复.json").write_text(json.dumps(FakeRun.reply, ensure_ascii=False), encoding="utf-8")
        (self.folder / self.THREAD_FILE).write_text("session-1", encoding="utf-8")
        return self


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for p in (patch("agent_matrix.snapshot._snapshot", lambda root: {"rows": ROWS}),
                  patch("agent_matrix.workenv.scratch", lambda root, *parts: self._dir(*parts))):
            p.start()
            self.addCleanup(p.stop)
        FakeRun.seen = []

    def _dir(self, *parts):
        d = self.root / "scratch" / Path(*parts)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def test_it_knows_which_item_is_meant(self):
        self.assertEqual(xiaobo_chat.mentioned(ROWS, [{"text": "#118 现在怎样了？52 也看看，预算 300 元"}]), [118, 52])
        self.assertEqual(xiaobo_chat.mentioned(ROWS, [{"text": "这件呢", "n": 118}]), [118], "asked from the item's own page")
        text = xiaobo_chat.context(self.root, [{"text": "#118 怎样了"}])
        for part in ("本人主要做", "## 等本人的", "#118 人生模拟器开脑洞 · 待验收", "## #118 的详情"):
            self.assertIn(part, text)

    def test_an_answer_does_what_the_owner_asked_and_says_so(self):
        sent = []
        FakeRun.reply = {"say": "好，#118 只写玩法说明，我按这个重写计划。",
                         "actions": [{"type": "command", "text": "118 + 不做原型，只写玩法说明"}, {"type": "command", "text": "随便做点什么"}]}
        msg = xiaobo_chat.answer(self.root, Config(), [{"text": "#118 先别做原型"}], submit=sent.append, run=FakeRun)
        self.assertEqual(sent, [{"kind": "cmd", "text": "118 + 不做原型，只写玩法说明"}])
        self.assertEqual([a["ok"] for a in msg["actions"]], [True, False], "a command without an item number is not run")
        self.assertIn("小波", FakeRun.seen[0][1], "the first turn carries who 小波 is and how to answer")
        self.assertIsNone(FakeRun.seen[0][0])
        xiaobo_chat.answer(self.root, Config(), [{"text": "那 52 呢"}], submit=sent.append, run=FakeRun)
        self.assertEqual(FakeRun.seen[1][0], "session-1", "the same day the conversation goes on")
        self.assertIn("本人刚说", FakeRun.seen[1][1])

    def test_a_plan_can_be_agreed_from_the_conversation(self):
        plan, _ = xiaobo.validate({"project": {"name": "人生模拟器", "kind": "项目", "sure": "高"}, "tier": "先给你看", "goal": "定玩法",
                                   "reader": "本人", "done_when": ["写清为什么做"], "steps": ["读资料"]})
        xiaobo.save(self.root, "r118", "v1", plan)
        with patch("agent_matrix.workenv.kick"):
            done = xiaobo_chat.apply(self.root, [{"type": "approve_plan", "n": 118}, {"type": "approve_plan", "n": 52}])
        self.assertEqual([d["ok"] for d in done], [True, False])
        self.assertEqual(xiaobo.status(self.root, "r118", "v1"), "ok")

    def test_asking_runs_in_the_background_and_the_answer_arrives(self):
        FakeRun.reply = {"say": "今天有 1 件等你：#118 待验收。", "actions": []}
        xiaobo_chat.ask(self.root, Config(), "今天有什么要我处理的？", run=FakeRun)
        for _ in range(50):
            if not xiaobo_chat.thinking(self.root) and any(m["from"] == "xiaobo" for m in xiaobo_chat.messages(self.root)):
                break
            time.sleep(0.05)
        said = xiaobo_chat.messages(self.root)
        self.assertEqual([m["from"] for m in said], ["me", "xiaobo"])
        self.assertIn("#118 待验收", said[-1]["text"])
        with self.assertRaises(ValueError):
            xiaobo_chat.ask(self.root, Config(), "   ")


if __name__ == "__main__":
    unittest.main()

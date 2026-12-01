"""Doing an item, lighter: two ways (done in the background / a few steps then the owner), a one-page brief, the
instructions split by kind of work, fewer checks, short results read in the conversation, and the conversation
written down when the job starts."""
from contextlib import contextmanager
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import drive, itemwork, pastwork, sessions, thread, xiaobo
from agent_matrix.instance_command import command
from agent_matrix.models import Config

BRIEF = {"background": "王客户在群里问发票什么时候开。", "deliver": "回王客户一句：发票周五前开好。", "status": "还没回。", "gaps": []}


def plan(**over):
    p = {"brief": dict(BRIEF), "project": {"name": "客户A", "kind": "客户", "sure": "高", "why": ""}, "tier": "计划后直接做",
         "goal": "让王客户知道发票什么时候开", "reader": "王客户", "done_when": ["回复里写清周五前开好"], "basis": [],
         "assumptions": [], "steps": ["查开票进度", "写回复"], "skills": [], "folders": [], "links": [], "question": "",
         "handoff": {"mode": "后台做完"}, "kind": "回复"}
    p.update(over)
    return p


class TwoWays(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_the_plan_says_which_way_and_the_owner_can_change_it(self):
        good, problems = xiaobo.validate(plan())
        self.assertEqual((problems, good["handoff"]["mode"], good["kind"]), ([], "后台做完", "回复"))
        _, problems = xiaobo.validate(plan(kind="随便"))
        self.assertTrue(any(p.startswith("kind 只能是") for p in problems))
        rec = xiaobo.save(self.root, "r1", "v1", good)
        xiaobo.approve(self.root, "r1", xiaobo.plan_revision(rec))
        self.assertTrue(xiaobo.set_route(self.root, "r1", "先做几步再交给你"))
        h = xiaobo.plan_of(self.root, "r1")["plan"]["handoff"]
        self.assertEqual((h["mode"], h["stop_at"]), ("先做几步再交给你", xiaobo.DEFAULT_STOP), "where to stop is said even when the owner switched")
        self.assertIn("只做到：" + xiaobo.DEFAULT_STOP, xiaobo.render(xiaobo.plan_of(self.root, "r1")["plan"]))
        said, _ = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你", "stop_at": "列出两个方向后交给本人。"}))
        self.assertNotIn("。。", xiaobo.render(said), "a stop point that already ends in 。 is not doubled")
        self.assertFalse(xiaobo.set_route(self.root, "r1", "先做几步再交给你"), "nothing to change")
        self.assertTrue(xiaobo.set_route(self.root, "r1", "后台做完"))
        self.assertEqual(xiaobo.route_of(xiaobo.plan_of(self.root, "r1")["plan"]), "后台做完")
        with self.assertRaises(ValueError):
            xiaobo.set_route(self.root, "r1", "随便")
        self.assertEqual(xiaobo.route_of({"handoff": {"mode": "AI 做完"}}), "后台做完", "the old name")

    def test_the_brief_is_one_page_with_the_four_questions(self):
        good, _ = xiaobo.validate(plan(question="发票抬头用哪个？", basis=[{"text": "财务说周五开", "from": "11-28 财务群 15:02"}]))
        text = xiaobo.render(good)
        order = [text.index(h) for h in ("## 要做什么", "## 为什么", "## 已经知道什么", "## 要本人定什么")]
        self.assertEqual(order, sorted(order))
        self.assertIn("- 财务说周五开（出处：11-28 财务群 15:02）", text)
        self.assertIn("- 发票抬头用哪个？", text)

    def test_each_kind_of_work_reads_only_its_own_part(self):
        self.assertEqual(pastwork.work_kind({"标题": "回复王客户发票的事"}), "回复")
        self.assertEqual(pastwork.work_kind({"标题": "修复登录接口报错"}), "代码")
        self.assertEqual(pastwork.work_kind({"标题": "核对 11 月投放数据"}), "调研")
        self.assertEqual(pastwork.work_kind({"标题": "人生模拟器开脑洞"}), "想法")
        self.assertEqual(pastwork.work_kind({"标题": "写会员积分需求"}), "文档")
        row = {"编号": 7, "标题": "回复王客户发票的事"}
        reply, code = itemwork.work_text(self.root, row, "回复"), itemwork.work_text(self.root, row, "代码")
        self.assertIn('"reply"', reply)
        self.assertNotIn("git grep", reply)
        self.assertIn("git grep", code)
        self.assertNotIn('"reply"', code)
        self.assertIn(command(self.root) + " back --n 7", reply, "the number is filled in")


class ShortResults(unittest.TestCase):
    """A reply draft, an answer, a list: read in the item's conversation; only a real document becomes one."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = itemwork.record_copy(self.root, "r2")
        (self.work / "交付.md").write_text("回王客户：发票周五前开好，开好后我发您邮箱。", encoding="utf-8")

    def publish(self, form):
        item = itemwork.Item(self.root, Config(), {"record_id": "r2", "input_version": "v1", "title": "回复王客户"})
        item.workdir = self.work
        calls = []

        @contextmanager
        def project(*a, **k):
            yield object(), object()
        fake = lambda name: (lambda *a, **k: calls.append(name) or {"url": "" if name == "inline" else "https://x.feishu.cn/docx/d1"})
        with patch.object(itemwork, "project", project), patch.object(item, "require_active", lambda: None), \
                patch("agent_matrix.prework.publish_inline", fake("inline")), patch("agent_matrix.prework.publish_markdown", fake("doc")), \
                patch("agent_matrix.prework.notify", lambda *a: None), patch("agent_matrix.prework.add_note", lambda *a, **k: None):
            out = item.publish({"outcome": "done", "summary": "回复写好了", "sources": ["财务群"], "form": form}, 0)
        return calls, out

    def test_a_short_result_is_said_in_the_conversation_not_filed(self):
        calls, out = self.publish("对话")
        self.assertEqual(calls, ["inline"])
        self.assertEqual(out["url"], "")
        said = thread.history(self.root, ["r2"])["r2"]
        self.assertEqual([(m["kind"], m["text"]) for m in said["messages"]], [("deliver", "回王客户：发票周五前开好，开好后我发您邮箱。")])
        self.assertEqual((said["deliverables"][0]["v"], said["deliverables"][0]["url"]), (1, None))

    def test_a_document_is_still_a_document(self):
        calls, out = self.publish("文档")
        self.assertEqual(calls, ["doc"])
        self.assertEqual(thread.history(self.root, ["r2"])["r2"]["messages"], [])


class StartedConversation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "Applications" / "ChatGPT.app").mkdir(parents=True)
        p = patch.object(sessions, "APPS", self.root / "Applications")
        p.start()
        self.addCleanup(p.stop)

    def test_which_ai_is_written_when_the_job_starts_and_how_it_opens_once_the_conversation_is_known(self):
        job = drive._open(self.root, {"id": "item-r3-a", "kind": "item", "n": 3, "ref": {"record_id": "r3"}, "folder": str(self.root),
                                      "lease_until": (drive.now() + timedelta(minutes=5)).isoformat(), "instructions": "", "output": []}, "本机 GPT")
        row = sessions._job(self.root, job["id"])
        self.assertEqual((row["session_engine"], row["session"]), ("gpt", None), "known before any word")
        sessions.bind(self.root, job["id"], "01a22c07-4ed4-7182-9a47-2eaedc790269", engine="gpt")
        self.assertEqual(sessions._job(self.root, job["id"])["open_with"], "chatgpt")
        other = drive._open(self.root, {"id": "chat-1", "kind": "chat", "ref": {}, "folder": str(self.root),
                                        "lease_until": (drive.now() + timedelta(minutes=5)).isoformat(), "instructions": "", "output": []}, "Cindy")
        self.assertEqual(sessions._job(self.root, other["id"])["session_engine"], "cindy", "every kind of job, not only items")


if __name__ == "__main__":
    unittest.main()

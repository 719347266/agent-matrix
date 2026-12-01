"""Who said it, in an item's conversation: what the owner did by hand is the owner's, never the AI's (with the AI's name
on it); what happened to a run is the system's; the AI's own words and Jira stay as they are. Written the way the
product writes them (reply.Applier, drive.hand_over, the worker, itemwork), read the way both conversations read them
(thread.history for the item's page, xiaobo_chat.with_thread for 小清's page and the item's chat)."""
from datetime import date, datetime
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from agent_matrix import thread, xiaobo_chat
from agent_matrix.models import Config
from agent_matrix.prework import add_note
from agent_matrix.reply import Applier, parse
from agent_matrix.reply_timing import measure

TZ = ZoneInfo("Asia/Shanghai")


class Gateway:
    def __init__(self, rows):
        self.data = {r["record_id"]: r for r in rows}

    def rows(self):
        return list(self.data.values())

    def update(self, before, patch, key, source):
        self.data[before["record_id"]] = {**self.data[before["record_id"]], **patch}
        return {"verified_by_readback": True}


class OwnerSaid(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"XINXIANG_DRIVER": "本机 GPT"})   # an AI drives this process: its name must not stick
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def said(self, rid="rec12"):
        return [(m["from"], m["kind"], m["text"], m["driver"]) for m in thread.history(self.root, [rid])[rid]["messages"]]

    def owner(self, text):
        a = Applier.__new__(Applier)
        a.config = Config(owner_open_id="ou_me", owner_name="我")
        a.gateway, a.state = Gateway([{"record_id": "rec12", "编号": 12, "标题": "等法务确认合同", "状态": ["待验收"], "执行方": ["AI"]}]), None
        a.client = type("Client", (), {"root": self.root})()
        a.source, a.ref, a.now = "test", "m1", datetime(2026, 12, 1, 10, 0, tzinfo=TZ)
        for op in parse(text, date(2026, 12, 1))[0]:
            a.apply(op)
        return a

    def test_parking_and_a_new_link_by_hand_are_the_owners(self):
        self.owner("12 挂起 等法务确认第 3 条")
        self.owner("12 换链接 https://example.feishu.cn/docx/v2")
        self.assertEqual(self.said(), [
            ("me", "note", "挂起：等法务确认第 3 条", None),
            ("me", "note", "把交付链接换成（v1）：https://example.feishu.cn/docx/v2", None)])   # once, the owner's, with the version
        self.assertEqual(thread.history(self.root, ["rec12"])["rec12"]["messages"][1]["url"], "https://example.feishu.cn/docx/v2")
        self.owner("12 退 少了违约金那段")   # already the owner's before: unchanged
        self.assertEqual(self.said()[-1], ("me", "feedback", "退回：少了违约金那段", None))

    def test_handing_it_to_another_ai_says_who_did_it(self):
        from agent_matrix import drive
        with patch("agent_matrix.workenv.kick"):
            drive.hand_over(self.root, None, "rec12", "gemini", by="本人", n=12, title="写周报")
        self.assertEqual(self.said(), [("me", "note", "把这件事交给了 Gemini", None)])
        add_note(self.root, "rec12", "Antigravity 把这件事交给了 Cursor：要改界面")   # an AI handing it on is that AI's doing
        self.assertEqual(self.said()[-1][:3], ("ai", "say", "Antigravity 把这件事交给了 Cursor：要改界面"))

    def test_what_happened_to_a_run_is_the_systems(self):
        add_note(self.root, "rec12", "本轮已停止，Codex停下了")
        add_note(self.root, "rec12", "没做成，已尝试 3 次。模型没有响应。已停止自动重试。请核对执行模型设置，恢复后回复「12 继续」。")
        add_note(self.root, "rec12", "模型没有响应。已排队，将在 12-02 09:00 起的运行时段重试。")
        self.assertEqual([(f, k, d) for f, k, _, d in self.said()], [("system", "say", None)] * 3)

    def test_the_ais_words_and_jira_stay_as_they_are(self):
        add_note(self.root, "rec12", "进度：读了合同")
        add_note(self.root, "rec12", "卡住：违约金按哪个比例？")
        add_note(self.root, "rec12", "已交付 v1：https://example.feishu.cn/docx/v1；初稿")
        add_note(self.root, "rec12", "本人确认过的条款都没动")   # the AI's own words, even when they start with 本人
        thread.add(self.root, "rec12", "jira", "say", "第 3 条改好了", driver="王律师 · Jira")
        self.assertEqual(self.said(), [
            ("ai", "step", "读了合同", "Codex"), ("ai", "ask", "违约金按哪个比例？", "Codex"),
            ("ai", "deliver", "初稿", "Codex"), ("ai", "say", "本人确认过的条款都没动", "Codex"),
            ("jira", "say", "第 3 条改好了", "王律师 · Jira")])

    def test_lines_stored_before_this_are_shown_as_whoever_did_them(self):
        # as an earlier version stored them: the owner's parking under the AI's name
        for k, (text, driver) in enumerate((("本人挂起：等法务确认", "本机 GPT"), ("本人 把这件事交给了 本机 Claude", "本机 GPT"),
                                             ("本轮已停止，Codex停下了", "本机 GPT"), ("初稿写好了", "本机 GPT"))):
            thread.add(self.root, "rec12", "ai", "say", text, driver=driver, dedupe=f"note:rec12:12-01 10:0{k}:x{k}",
                       at=f"2026-12-01T10:0{k}:00+08:00")
        thread.add(self.root, "rec12", "ai", "say", "本人挂起：AI 自己说的话，不是笔记", driver="本机 GPT", at="2026-12-01T10:09:00+08:00")
        self.assertEqual(self.said(), [
            ("me", "note", "挂起：等法务确认", None), ("me", "note", "把这件事交给了 Claude", None),
            ("system", "say", "本轮已停止，Codex停下了", None), ("ai", "say", "初稿写好了", "Codex"),
            ("ai", "say", "本人挂起：AI 自己说的话，不是笔记", "Codex")])

    def test_both_conversations_show_the_owner_and_parking_waits_for_no_reply(self):
        thread.add(self.root, "rec12", "me", "feedback", "先别发，等法务", at="2026-12-01T09:00:00+08:00")
        self.owner("12 挂起 等法务确认第 3 条")
        latest, _ = measure(thread.history(self.root, ["rec12"]), datetime.now(TZ))
        self.assertIsNone(latest["rec12"]["reply_at"], "the owner's own parking is not the AI answering")
        self.owner("12 退 少了违约金那段")
        cid = xiaobo_chat.for_item(self.root, "rec12", 12, "等法务确认合同")
        for shown in (xiaobo_chat.with_thread(self.root, [], cid=cid), xiaobo_chat.with_thread(self.root, [], rid="rec12")):
            self.assertEqual([(m["from"], m["model"], m["text"], m["note"]) for m in shown], [
                ("me", None, "先别发，等法务", False), ("me", None, "挂起：等法务确认第 3 条", True),   # a record, not words to the AI
                ("me", None, "退回：少了违约金那段", False)])

    def test_a_reply_sent_and_waiting_on_were_done_by_hand(self):
        # as earlier versions stored them: the owner's words to the AI (me/say), so 「给执行 AI」 in both conversations
        for k, text in enumerate(("已回复对方：好的，周五前给你", "已在 Slack #产品群 发群通知：2.4 已上线", "还没好：法务回复，接着等",
                                  "已经回复对方了吗？", "已回复对方的那段先别动")):
            thread.add(self.root, "rec12", "me", "say", text, at=f"2026-12-01T10:0{k}:00+08:00")
        self.assertEqual([k for _, k, _, _ in self.said()], ["note", "note", "note", "say", "say"],
                         "what was done is a record; the owner's own words to the AI stay words")
        cid = xiaobo_chat.for_item(self.root, "rec12", 12, "等法务确认合同")
        for shown in (xiaobo_chat.with_thread(self.root, [], cid=cid), xiaobo_chat.with_thread(self.root, [], rid="rec12")):
            self.assertEqual([m["note"] for m in shown], [True, True, True, False, False])
        latest, _ = measure({"rec12": {"messages": [m for m in thread.history(self.root, ["rec12"])["rec12"]["messages"]
                                                    if m["kind"] == "note"]}}, datetime.now(TZ))
        self.assertNotIn("rec12", {k for k, v in latest.items() if v and v.get("sent_at")}, "nothing waits for the AI's answer")

    def test_a_reply_sent_now_is_not_said_to_the_ai(self):
        from agent_matrix import replies
        replies._record(self.root, "rec12", {"status": "sent", "version": "v1", "name": "张三"}, "", "已回复 张三 · 好的，周五前给你")
        (who, kind, text, driver), = self.said()
        self.assertEqual((who, kind), ("system", "outgoing_reply"))
        shown = xiaobo_chat.with_thread(self.root, [], rid="rec12")
        self.assertEqual((shown[0]["from"], shown[0].get("outgoing_slot")), ("xiaobo", "reply"), "a line of what happened, not 「给执行 AI」")

if __name__ == "__main__":
    unittest.main()

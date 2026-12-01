"""在等的事：「等…就提醒我」。卡住的条件、会议里等条件再定的事迁进来；聊天、邮件、会议里认出新的、核对已发生的
（必须是消息里的原话）；发生了在清单、事项和这件事的小清对话里说一次；已告知 / 还没好 / 不等了；到期没发生提醒一次。"""
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import app, chat_review, inbox, memory, reminders, thread, xiaobo_chat
from agent_matrix.models import Config, MatrixError

OWNER = dict(owner_name="王小明", owner_open_id="ou_me", owner_aliases=["小王"])


class ReminderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()

    def test_a_hit_is_said_once_and_the_owner_decides(self):
        rid = reminders.add(self.root, "App 审核通过", "告诉马豪铭可以上线了", person="马豪铭", record_id="recA", n=12)
        self.assertEqual(reminders.add(self.root, "x", source="manual", source_ref="same"), reminders.add(self.root, "y", source="manual", source_ref="same"),
                         "the same place gives the same reminder")
        self.assertEqual([x["等什么"] for x in reminders.for_ai(self.root)][0], "App 审核通过")
        ev = {"message_id": "mail:1", "quote": "您的 App 已通过审核", "where": "邮件 App Store", "at": "2026-11-29 15:02"}
        self.assertTrue(reminders.hit(self.root, rid, ev))
        self.assertFalse(reminders.hit(self.root, rid, ev), "said once")
        r = reminders.get(self.root, rid)
        self.assertEqual(r["status"], "hit")
        text = reminders.notice_text(r)
        self.assertEqual(text.splitlines()[0], "App 审核通过（邮件 App Store，11-29 15:02）→ 告诉马豪铭可以上线了")
        said = thread.history(self.root, ["recA"])["recA"]["messages"]
        self.assertTrue(any("告诉马豪铭可以上线了" in m["text"] for m in said), "said in the item")
        cid = xiaobo_chat.for_item(self.root, "recA", 12)
        self.assertTrue(any(m.get("kind") == "reminder" and "App 审核通过" in m["text"] for m in xiaobo_chat.messages(self.root, cid=cid)),
                        "and in the item's own conversation with 小清 (进展)")
        # 还没好: this evidence no longer counts, the reminder waits again
        reminders.act(self.root, rid, "notyet")
        self.assertEqual(reminders.get(self.root, rid)["status"], "open")
        kept = thread.history(self.root, ["recA"])["recA"]["messages"][-1]
        self.assertEqual((kept["from"], kept["kind"], kept["text"]), ("me", "note", "还没好：App 审核通过，接着等"),
                         "the owner's record of what they did, not words to the working AI")
        self.assertFalse(reminders.hit(self.root, rid, ev), "the same evidence does not trigger again")
        self.assertTrue(reminders.hit(self.root, rid, {**ev, "message_id": "mail:2", "quote": "审核已通过，可以发布"}))
        reminders.act(self.root, rid, "done")
        self.assertEqual(reminders.get(self.root, rid)["status"], "done")
        self.assertNotIn(rid, [x["id"] for x in reminders.for_ai(self.root)], "closed ones are not given to the AI")

    def test_a_watch_goes_on_after_it_is_told(self):
        rid = reminders.add(self.root, "王总提到续费或抱怨", "马上告诉我", person="王总", source="watch", kind="watch")
        self.assertIn("盯着", reminders.for_ai(self.root)[0]["类型"])
        reminders.hit(self.root, rid, {"message_id": "m1", "quote": "续费的事下周聊"})
        reminders.act(self.root, rid, "done")
        self.assertEqual(reminders.get(self.root, rid)["status"], "open", "still watching")
        self.assertFalse(reminders.hit(self.root, rid, {"message_id": "m1", "quote": "续费的事下周聊"}))
        reminders.act(self.root, rid, "cancel")
        self.assertEqual(reminders.get(self.root, rid)["status"], "cancelled")

    def test_a_date_passed_with_nothing_is_asked_once(self):
        rid = reminders.add(self.root, "App 审核结果", person="马豪铭", due="2026-11-20")
        today = date(2026, 11, 21)
        reminders._set(self.root, rid, created="2026-11-16T09:00:00+08:00")
        self.assertEqual(reminders.due_check(self.root, today), [rid])
        self.assertEqual(reminders.due_check(self.root, today + timedelta(days=1)), [], "once")
        db = inbox._db(self.root)
        try:
            title = db.execute("SELECT title FROM messages WHERE key=?", (f"reminder-due:{rid}",)).fetchone()[0]
        finally:
            db.close()
        self.assertIn("等了 5 天", title)
        self.assertIn("要不要催一下马豪铭", title)
        with self.assertRaises(ValueError):
            reminders.add(self.root, "x", due="下周")

    def test_parked_items_and_meeting_waits_come_in_without_loss(self):
        rows = [{"record_id": "recP", "编号": 7, "标题": "上线新版", "状态": ["卡住"], "进度": "本人挂起", "卡点": "等 App 审核通过"},
                {"record_id": "recQ", "编号": 8, "标题": "AI 的", "状态": ["卡住"], "进度": "卡住", "卡点": "AI 缺材料"}]
        self.assertEqual(reminders.sync_items(self.root, rows), 1, "only what the owner parked: the AI's 卡住 carries its own question")
        self.assertEqual(reminders.sync_items(self.root, rows), 0)
        r = reminders.listing(self.root)[0]
        self.assertEqual((r["wait_for"], r["n"], r["then_do"]), ("等 App 审核通过", 7, "接着办 #7"))
        rows[0]["状态"] = ["未开始"]
        reminders.sync_items(self.root, rows)
        self.assertEqual(reminders.listing(self.root), [], "not parked any more: no longer waited for")
        # a meeting's 等条件再定
        db = memory._db(self.root)
        try:
            with db:
                db.execute("INSERT INTO moments (source, source_id, source_title, at, kind, text, quote, wait_for, due, created) "
                           "VALUES ('meeting','m1','周会','2026-11-20','waiting','定价方案','等周五数据出来再定','周五的投放数据','2026-11-27','x')")
        finally:
            db.close()
        moved = reminders.migrate_meetings(self.root)
        self.assertEqual(len(moved), 1)
        r = reminders.get(self.root, moved[0])
        self.assertEqual((r["wait_for"], r["then_do"], r["due"], r["quote"]), ("周五的投放数据", "再定：定价方案", "2026-11-27", "等周五数据出来再定"))
        self.assertEqual(reminders.migrate_meetings(self.root), [], "once")
        self.assertEqual(memory.moments(self.root, kind="waiting")[0]["status"], "moved", "the old way no longer tells it again")
        self.assertEqual(memory.waiting_due(self.root, date(2026, 12, 1)), [])

    def test_the_page_view_and_actions(self):
        rows = [{"record_id": "recA", "编号": 12, "标题": "上线新版", "状态": ["未开始"]}]
        a = reminders.add(self.root, "App 审核通过", "告诉马豪铭", record_id="recA", n=12)
        b = reminders.add(self.root, "客户回复报价", person="王总")
        reminders.hit(self.root, a, {"message_id": "m", "quote": "过了", "where": "邮件", "at": "2026-11-29 15:02"})
        view = reminders.view(self.root, rows)
        self.assertEqual([x["id"] for x in view], [a, b], "what happened first")
        self.assertEqual((view[0]["n"], view[0]["title"], view[0]["hit"]["where"]), (12, "上线新版", "邮件"))
        self.assertNotIn("key", view[0]["hit"])
        self.assertEqual(app.reminder_action(self.root, {"op": "add", "wait_for": "", "then_do": "x"})[0], 400)
        status, out = app.reminder_action(self.root, {"op": "add", "wait_for": "王总签了合同", "then_do": "发资料", "person": "王总", "watch": True})
        self.assertEqual(status, 200)
        self.assertEqual(reminders.get(self.root, out["id"])["kind"], "watch")
        self.assertEqual(app.reminder_action(self.root, {"op": "done", "id": a})[0], 200)
        self.assertEqual(app.reminder_action(self.root, {"op": "notyet", "id": b})[0], 400, "not triggered yet")
        self.assertEqual(app.reminder_action(self.root, {"op": "edit", "id": b, "due": "2026-12-01"})[0], 200)
        self.assertEqual(reminders.get(self.root, b)["due"], "2026-12-01")

    def test_quotes_are_checked_a_little_loosely_but_never_invented(self):
        self.assertEqual(reminders.check_quote("审核通过了", "好消息，审核通过了！"), "审核通过了")
        self.assertEqual(reminders.check_quote("审核 通过了", "审核通过了"), "审核通过了")
        self.assertIsNone(reminders.check_quote("合同签了", "合同还在走流程"))
        self.assertIsNone(reminders.check_quote("", "x"))


class ExtractionTests(unittest.TestCase):
    """Chats and mail: new reminders and hits stand on a message of the batch, in its own words."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = self.root / "state/chat-batches/b1"
        folder.mkdir(parents=True)
        base = {"chat_id": "c", "chat_name": "产品群（虚构）", "chat_mode": "group", "sent_at": "2026-11-29 15:02", "kind": "群聊"}
        self.messages = [
            {**base, "message_id": "m1", "sender_name": "马豪铭", "text": "审核过了告诉我一声，我好安排上线", "after": []},
            {**base, "message_id": "mail:x1", "chat_name": "App Store Connect", "sender_name": "App Store", "text": "您的 App 已通过审核，可以发布。", "after": []},
        ]
        (folder / "candidates.json").write_text(json.dumps({"batch_id": "b1", "messages": self.messages}, ensure_ascii=False))
        self.config = Config(**OWNER)
        self.waiting = reminders.add(self.root, "App 审核通过", "告诉马豪铭可以上线了", person="马豪铭", record_id="recP", n=7,
                                     source="item", source_ref="recP:x")

    def review(self, **kw):
        return chat_review.ChatReview(batch_id="b1", skipped=[chat_review.ChatSkip(message_id="m1", kind="表态", why="等审核")], **kw)

    def test_new_and_hit_must_quote_the_message(self):
        good = self.review(reminders_new=[chat_review.ChatReminderNew(message_id="m1", wait_for="App 审核通过", then_do="告诉马豪铭",
                                                                       person="马豪铭", quote="审核过了告诉我一声")],
                           reminders_hit=[chat_review.ChatReminderHit(id=self.waiting, message_id="mail:x1", quote="您的 App 已通过审核")])
        chat_review.validate(self.config, good, self.root)
        for bad in (self.review(reminders_new=[chat_review.ChatReminderNew(message_id="m1", wait_for="x", quote="合同签了")]),
                    self.review(reminders_hit=[chat_review.ChatReminderHit(id=self.waiting, message_id="mail:x1", quote="审核还在进行")]),
                    self.review(reminders_hit=[chat_review.ChatReminderHit(id=self.waiting, message_id="nope", quote="您的 App")]),
                    self.review(reminders_hit=[chat_review.ChatReminderHit(id=999, message_id="mail:x1", quote="您的 App 已通过审核")])):
            with self.assertRaises(MatrixError):
                chat_review.validate(self.config, bad, self.root)

    def test_publishing_keeps_new_ones_says_hits_and_unparks_the_item(self):
        review = self.review(reminders_new=[chat_review.ChatReminderNew(message_id="m1", wait_for="新版上线", quote="审核过了告诉我一声")],
                             reminders_hit=[chat_review.ChatReminderHit(id=self.waiting, message_id="mail:x1", quote="您的 App 已通过审核")])
        chat_review.validate(self.config, review, self.root)
        said = []
        client = type("C", (), {"root": self.root})()
        with patch("agent_matrix.reply.handle", lambda config, client, state, text, **kw: said.append((text, kw["source"]))):
            made, hits = chat_review.apply_reminders(self.config, client, None, review, {m["message_id"]: m for m in self.messages})
        new = reminders.get(self.root, made[0])
        self.assertEqual((new["source"], new["person"], new["quote"]), ("chat", "马豪铭", "审核过了告诉我一声"))
        self.assertEqual(hits, [self.waiting])
        hit = reminders.get(self.root, self.waiting)["hit"]
        self.assertEqual((hit["where"], hit["at"]), ("邮件App Store Connect", "2026-11-29 15:02"))
        self.assertEqual(said, [("7 继续", "ai")], "parked on this condition: back to 待办")

    def test_a_meeting_hit_needs_the_words_in_the_transcript(self):
        from agent_matrix import meeting_review
        from hashlib import sha256
        transcript = "[00:01:02] 王小明：合同昨天已经签了，资料可以发了。"
        meta = {"meeting_id": "m9", "start_time": "2026-11-29 10:00", "end_time": "2026-11-29 11:00"}
        base = dict(meeting_id="m9", transcript_sha256=sha256(transcript.encode()).hexdigest())
        ok = meeting_review.Review(**base, reminders_hit=[meeting_review.ReminderHit(id=self.waiting, quote="合同昨天已经签了", timestamp="00:01:02")])
        meeting_review.validate_review(ok, transcript, meta)
        with self.assertRaises(MatrixError):
            meeting_review.validate_review(meeting_review.Review(**base, reminders_hit=[
                meeting_review.ReminderHit(id=self.waiting, quote="合同还没签", timestamp="00:01:02")]), transcript, meta)

    def test_the_extracting_ai_is_given_what_is_waited_for(self):
        from agent_matrix import drive
        with patch("agent_matrix.snapshot._snapshot", lambda root: {"rows": [
                {"record_id": "recP", "编号": 7, "标题": "上线", "状态": ["卡住"], "进度": "本人挂起", "卡点": "App 审核通过"}]}):
            drive._write_reminders(self.root, self.root)
        out = json.loads((self.root / "reminders.json").read_text())
        self.assertIn("App 审核通过", [x["等什么"] for x in out])
        for name in ("chat_extract.md", "meeting_extract.md"):
            text = (Path(drive.__file__).parent / "prompts" / name).read_text()
            self.assertIn("reminders_hit", text)
            self.assertIn("reminders.json", text)


if __name__ == "__main__":
    unittest.main()

"""What is taken in from other people (全能 / 全自动 / 手动), and items the owner adds by hand."""
import json
from pathlib import Path
import tempfile
import unittest

from agent_matrix import chat_review, manual
from agent_matrix.config import load, save
from agent_matrix.models import Config, MatrixError
from agent_matrix import itemstore

OWNER = dict(owner_name="王小明", owner_open_id="ou_me", owner_aliases=["小王"])


class ChatAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        folder = self.root / "state/chat-batches/b1"
        folder.mkdir(parents=True)
        base = {"chat_id": "c", "chat_name": "李", "chat_mode": "p2p", "sent_at": "2026-11-19 17:52", "kind": "找你的"}
        messages = [
            {**base, "message_id": "yes", "sender_name": "李", "text": "记得做季度总结", "after": ["[11-19 17:58 王小明] 好的"]},
            {**base, "message_id": "silent", "sender_name": "李", "text": "记得做竞品调研表", "after": ["[11-19 17:59 李] 好的"]},
            {**base, "kind": "我说的", "message_id": "own", "sender_name": "我", "text": "周报我来写", "after": []},
            {**base, "kind": "@你", "message_id": "group", "chat_mode": "group", "sender_name": "李", "text": "记得写发布说明", "after": []},
        ]
        (folder / "candidates.json").write_text(json.dumps({"batch_id": "b1", "messages": messages}, ensure_ascii=False))

    def review(self, **quotes):
        def action(mid, title, quote, phrase):
            return chat_review.ChatAction(message_id=mid, title=title, quote=quote, commitment_phrase=phrase, owner_name="王小明",
                                          confidence=0.95, accepted_quote=quotes.get(mid))
        return chat_review.ChatReview(batch_id="b1", actions=[
            action("yes", "做季度总结", "记得做季度总结", "记得做"),
            action("silent", "做竞品调研表", "记得做竞品调研表", "记得做"),
            action("own", "写周报", "周报我来写", "我来"),
            action("group", "写发布说明", "记得写发布说明", "记得写")])

    def kept(self, mode, chats=None, **quotes):
        config = Config(**OWNER, intake_mode=mode, intake_chats=chats)
        # "?" = kept but waiting for the owner's yes (待确认 + ask)
        return [a.message_id + ("?" if m.get("handed") else "") for a, m in chat_review.validate(config, self.review(**quotes), self.root)]

    def test_all_mode_takes_everything_asked_of_the_owner(self):
        self.assertEqual(self.kept("all"), ["yes", "silent", "own", "group"])

    def test_accepted_mode_takes_only_what_the_owner_agreed_to_or_said_themself(self):
        # a private ask not yet taken on is kept, waiting for the owner; a group one is not an item
        self.assertEqual(self.kept("accepted", yes="好的"), ["yes", "silent?", "own"])

    def test_chats_follow_their_own_choice_over_the_overall_one(self):
        self.assertEqual(self.kept("accepted", chats="all"), ["yes", "silent", "own", "group"])
        self.assertEqual(self.kept("all", chats="accepted", yes="好的"), ["yes", "silent?", "own"])

    def test_the_model_cannot_invent_the_owners_yes(self):
        # "好的" was said, but by the other person: it does not count as the owner agreeing
        self.assertEqual(self.kept("accepted", yes="好的", silent="好的"), ["yes", "silent?", "own"])
        self.assertEqual(self.kept("accepted", yes="没问题我来做"), ["yes?", "silent?", "own"])  # words the owner never wrote

    def test_a_customer_question_nobody_was_named_in_is_the_owners(self):
        folder = self.root / "state/chat-batches/b2"
        folder.mkdir(parents=True)
        base = {"chat_id": "g", "chat_name": "Aiper × CWILL", "chat_mode": "group", "sent_at": "2026-12-02 11:00",
                "sender_name": "Tom", "after": []}
        messages = [{**base, "kind": "客户群", "message_id": "ask", "text": "积分过期的规则能按会员等级分别设置吗"},
                    {**base, "kind": "群聊", "message_id": "plain", "text": "积分过期的规则能按会员等级分别设置吗"}]
        (folder / "candidates.json").write_text(json.dumps({"batch_id": "b2", "messages": messages}, ensure_ascii=False))
        act = lambda mid: chat_review.ChatAction(message_id=mid, title="回复 Aiper：积分过期能否按等级设置", basis="对方交办",
                                                  quote="积分过期的规则", commitment_phrase="能按会员等级分别设置吗",
                                                  owner_name="王小明", confidence=0.9)
        config = Config(**OWNER, intake_mode="accepted")
        kept = chat_review.validate(config, chat_review.ChatReview(batch_id="b2", actions=[act("ask"), act("plain")]), self.root)
        self.assertEqual([a.message_id for a, _ in kept], ["ask"])   # only in a group the owner marked as a customer group
        fields = chat_review.task_fields(config, *kept[0])
        self.assertEqual((fields["执行方"], fields["状态"]), (["AI"], ["未开始"]))   # AI drafts at once, no date needed
        self.assertIn("AI 不直接在客户群发消息", fields["完成标准"])
        self.assertTrue(chat_review.answered("可以的，在后台 会员 > 积分规则 里按等级分别设置"))
        self.assertFalse(chat_review.answered("我看下"))
        self.assertFalse(chat_review.answered("是哪个店铺？"))

    def test_same_as_same_chat_merge_and_resolved_items(self):
        from datetime import datetime
        from agent_matrix.timeutil import TZ
        # 1) _same_chat_recent merges rapid same-chat follow-ups with shared topic/token, ignores unrelated topic
        now = datetime(2026, 11, 28, 14, 36, tzinfo=TZ)
        rows = [
            {"record_id": "rec1", "编号": 101, "标题": "查看小周发来的 petpet 仓库链接", "状态": "待确认",
             "原话引用": "[微信 · 小周 2026-11-28 14:34 小周] https://github.com/org/petpet",
             "创建时间": "2026-11-28T14:34:10+08:00"},
            {"record_id": "rec2", "编号": 102, "标题": "确认 vivo 会员弹窗审核材料", "状态": "待确认",
             "原话引用": "[微信 · 小何 2026-11-28 14:12 小何] vivo 且有会员弹窗",
             "创建时间": "2026-11-28T14:12:05+08:00"},
        ]
        hit = chat_review._same_chat_recent(rows, "微信 · 小周", "给小周邮箱开通 petpet 仓库访问权限", now)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["record_id"], "rec1")
        miss = chat_review._same_chat_recent(rows, "微信 · 小何", "确认邮箱登录是否需要绑定手机号", now)
        self.assertIsNone(miss)
        # 2) resolved_items must be grounded in actual message text or after-context
        cfg = Config(**OWNER)
        bad_rev = chat_review.ChatReview(
            batch_id="b1",
            actions=[
                chat_review.ChatAction(message_id="yes", title="做季度总结", quote="记得做季度总结", commitment_phrase="记得做", owner_name="王小明", confidence=0.95),
                chat_review.ChatAction(message_id="silent", title="做竞品调研表", quote="记得做竞品调研表", commitment_phrase="记得做", owner_name="王小明", confidence=0.95),
            ],
            resolved_items=[chat_review.ChatResolved(n=101, message_id="yes", evidence="完全不存在的话")],
        )
        with self.assertRaises(MatrixError):
            chat_review.validate(cfg, bad_rev, self.root)
        ok_rev = chat_review.ChatReview(
            batch_id="b1",
            actions=[
                chat_review.ChatAction(message_id="yes", title="做季度总结", quote="记得做季度总结", commitment_phrase="记得做", owner_name="王小明", confidence=0.95, same_as=101),
                chat_review.ChatAction(message_id="silent", title="做竞品调研表", quote="记得做竞品调研表", commitment_phrase="记得做", owner_name="王小明", confidence=0.95),
            ],
            resolved_items=[chat_review.ChatResolved(n=102, message_id="yes", evidence="好的")],
        )
        kept = chat_review.validate(cfg, ok_rev, self.root)
        self.assertEqual(kept[0][0].same_as, 101)


class ManualItemTests(unittest.TestCase):
    """No Feishu, no chat tool: the owner still adds items, on this computer only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        save(self.root / "config.yaml", Config(item_store="device", worker_enabled=False, intake_mode="manual"))

    def test_an_item_is_created_with_a_number_and_the_date_worked_out(self):
        first = manual.add(self.root, "  整理十二月  活动排期 ", who="我", due="明天", note="按渠道分")
        second = manual.add(self.root, "写复盘", who="AI")
        self.assertEqual((first["n"], second["n"]), (1, 2))
        rows = {int(str(r["编号"])): r for r in itemstore.rows(self.root)}
        self.assertEqual((rows[1]["标题"], rows[1]["执行方"], rows[1]["状态"], rows[1]["下一步动作"]), ("整理十二月 活动排期", ["我"], ["未开始"], "按渠道分"))
        self.assertTrue(rows[1]["截止日"])
        self.assertEqual(rows[2]["执行方"], ["AI"])

    def test_manual_save_after_background_releases_lock_is_not_rounded_to_a_second(self):
        import threading
        import time
        from agent_matrix.state import exclusive_lock
        manual.add(self.root, "预热")
        holding = threading.Event()
        def background():
            with exclusive_lock(self.root / "state"):
                holding.set()
                time.sleep(.2)
        worker = threading.Thread(target=background)
        worker.start()
        self.addCleanup(worker.join)
        self.assertTrue(holding.wait(2))
        started = time.monotonic()
        made = manual.add(self.root, "测时", request_id="same-manual-request")
        self.assertLess(time.monotonic() - started, .8)
        self.assertEqual(made, manual.add(self.root, "测时", request_id="same-manual-request"))
        with self.assertRaises(MatrixError):
            manual.add(self.root, "换了内容", request_id="same-manual-request")
        self.assertEqual(len(itemstore.rows(self.root)), 2)
        self.assertFalse((self.root / "state/tasks.json").exists())

    def test_an_empty_title_or_an_unreadable_date_creates_nothing(self):
        for bad in (dict(title="  "), dict(title="写复盘", due="哪天有空"), dict(title="写复盘", who="别人")):
            with self.assertRaises(MatrixError):
                manual.add(self.root, **bad)
        self.assertEqual(itemstore.rows(self.root) if itemstore.imported(self.root) else [], [])


class ConfigDefaultsTests(unittest.TestCase):
    def test_an_existing_config_without_the_new_keys_keeps_todays_behaviour(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text("owner_name: 王小明\n", encoding="utf-8")
            config = load(path)
            self.assertEqual((config.intake_mode, config.brief_channel), ("all", "feishu"))


if __name__ == "__main__":
    unittest.main()

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_matrix import chat_review, config, drive, intake_suggestions, itemstore
from agent_matrix.models import Config, MatrixError
from agent_matrix.state import State


class SuggestionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Config(item_store="device", owner_name="小甲")
        config.save(self.root / "config.yaml", self.cfg)
        self.state = State(self.root / "state/state.db")
        self.addCleanup(self.state.close)

    def test_decision_survives_replay_and_preserves_source_without_double_creation(self):
        fields = {"标题": "准备报价", "原话引用": "明天可能需要一份报价", "来源": ["会议"]}
        offer = lambda: intake_suggestions.offer(self.state, "meeting:1:a", fields, "会议")
        ident = offer()
        self.assertEqual(offer(), ident)
        self.assertEqual(len(intake_suggestions.pending(self.root)), 1)
        self.assertEqual(itemstore.rows(self.root), [])
        for _ in range(2):
            intake_suggestions.decide(self.root, ident, "accept")
        offer()
        rows = itemstore.rows(self.root)
        self.assertEqual([r["原话引用"] for r in rows], [fields["原话引用"]])
        self.assertFalse(intake_suggestions.pending(self.root))
        with self.assertRaises(MatrixError):
            intake_suggestions.decide(self.root, ident, "dismiss")
        other = intake_suggestions.offer(self.state, "chat:b", fields, "聊天")
        for _ in range(2):
            intake_suggestions.decide(self.root, other, "dismiss")
        self.assertEqual(len(itemstore.rows(self.root)), 1)

    def test_already_in_an_item_is_said_in_its_conversation_and_makes_nothing_new(self):
        from agent_matrix import thread
        fields = {"标题": "参与新人面试", "下一步动作": "1. 参与新人面试：明天三点面试（HR 提）", "原话引用": "[纪要 2026-12-01 13:56 HR] - [ ] 参与新人面试",
                  "来源链接": "https://x/docx/U"}
        ident = intake_suggestions.offer(self.state, "docmention:u", fields, "文档「纪要」 · 可能接着 #1")
        intake_suggestions.decide(self.root, intake_suggestions.offer(self.state, "x", {"标题": "招聘设计师"}, "手动"), "accept")
        target = itemstore.rows(self.root)[0]
        cancelled = intake_suggestions.offer(self.state, "y", {"标题": "取消的事"}, "手动")
        intake_suggestions.decide(self.root, cancelled, "accept")
        gone = itemstore.rows(self.root)[1]
        itemstore.update(self.root, gone["record_id"], {"状态": ["取消"]})
        with self.assertRaises(MatrixError):
            intake_suggestions.decide(self.root, ident, "merge", gone["编号"])
        with self.assertRaises(MatrixError):
            intake_suggestions.decide(self.root, ident, "merge", 999)
        intake_suggestions.decide(self.root, ident, "merge", target["编号"])
        said = thread.history(self.root, [target["record_id"]])[target["record_id"]]["messages"][-1]
        self.assertEqual((said["from"], said["kind"]), ("system", "say"))
        self.assertIn("你把建议「参与新人面试」并进了这件事", said["text"])
        self.assertIn("明天三点面试", said["text"])
        self.assertEqual(len(itemstore.rows(self.root)), 2, "nothing new made")
        self.assertFalse(intake_suggestions.pending(self.root))

    def test_grounded_uncertainty_never_goes_straight_to_items_or_into_unmentioned_groups(self):
        batch = self.root / "state/chat-batches/b"
        batch.mkdir(parents=True)
        text = "下周也许需要一份报价"
        action = chat_review.ChatAction(message_id="wechat:1", title="准备报价", quote=text, commitment_phrase=text,
                                        owner_name="小甲", basis="待确认", confidence=.5)
        for mode, expected in (("group", 0), ("p2p", 1)):
            m = {"message_id":"wechat:1","chat_id":"c","chat_name":"报价","chat_mode":mode,
                 "sender_name":"小乙","text":text,"kind":"找你的"}
            (batch / "candidates.json").write_text(json.dumps({"messages":[m]}))
            proposals = []
            self.assertFalse(chat_review.validate(self.cfg, chat_review.ChatReview(batch_id="b", actions=[action]),
                                                  self.root, proposals=proposals))
            self.assertEqual(len(proposals), expected)

    def test_ambiguous_round_is_offered_once_and_only_confirmation_creates(self):
        from agent_matrix.feishu import Feishu
        batch = self.root / "state/chat-batches/test"
        batch.mkdir(parents=True)
        text = "下周也许需要一份报价"
        m = {"message_id": "wechat:1", "text": text, "chat_name": "报价", "chat_id": "test",
             "chat_mode": "p2p", "sender_name": "小乙", "kind": "找你的"}
        (batch / "candidates.json").write_text(json.dumps({"messages": [m]}))
        a = chat_review.ChatAction(message_id=m["message_id"], title="报价", quote=text,
                                   commitment_phrase=text, basis="待确认", confidence=.6)
        review = chat_review.ChatReview(batch_id="test", actions=[a])
        for _ in range(2):
            self.assertEqual(chat_review.publish(self.cfg, Feishu(self.cfg, self.root), self.state, review)["created"], 0)
        pending = intake_suggestions.pending(self.root)
        self.assertEqual(len(pending), 1)
        self.assertEqual(itemstore.rows(self.root), [])
        intake_suggestions.decide(self.root, pending[0]["id"], "accept")
        self.assertEqual(len(itemstore.rows(self.root)), 1)

    def test_chatter_delegation_and_mention_in_passing(self):
        from agent_matrix.responsibility import named_recipient, possible_followup
        self.assertFalse(named_recipient("昨天是小甲整理的", ["小甲"]))
        self.assertTrue(named_recipient("小甲，麻烦你补报价", ["小甲"]))
        for text in ("你觉得好用吗？", "我来吐槽一下，下周又得开会", "报价已经发了", "建议你去看看"):
            self.assertFalse(possible_followup(text, text), text)

    def test_final_json_requires_the_right_batch_and_never_overwrites_a_review(self):
        folder = self.root
        job = {"kind": "chat", "ref": {"source": "/batches/b"}}
        final, review = folder / ".last.txt", folder / "review.json"
        for content in ("plain response", '{"batch_id":"a","actions":[]}'):
            final.write_text(content)
            drive._recover_review(folder, job)
            self.assertFalse(review.exists())
        final.write_text('```json\n{"batch_id":"b","actions":[]}\n```')
        drive._recover_review(folder, job)
        self.assertEqual(json.loads(review.read_text())["batch_id"], "b")
        review.write_text("keep")
        drive._recover_review(folder, job)
        self.assertEqual(review.read_text(), "keep")

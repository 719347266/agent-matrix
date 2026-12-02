"""Role and evidence boundaries from the source message through the validated extraction."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from agent_matrix import background, chat_review, donecheck, meeting_review, responsibility
from agent_matrix.models import Config
from agent_matrix.timeutil import TZ


class Responsibility(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.batch = self.root / "state/chat-batches/b"
        self.batch.mkdir(parents=True)
        self.cfg = Config(owner_name="小甲", owner_open_id="ou_owner")

    def extract(self, mid, text, *, mine, basis, phrase=None, after=(), accepted=None, context="", mode="p2p"):
        msg = {"message_id": mid, "chat_id": "chat1", "chat_name": "小乙", "chat_mode": mode, "sender_name": "我" if mine else "小乙",
               "kind": "我说的" if mine else ("群聊" if mode == "group" else "找你的"), "context": context,
               "text": text, "sent_at": "2026-11-30 11:59", "after": list(after), "verified_followups": True}
        (self.batch / "candidates.json").write_text(json.dumps({"batch_id": "b", "evidence_required": True, "messages": [msg]}))
        a = chat_review.ChatAction(message_id=mid, title="准备报价", quote=text, commitment_phrase=phrase or text,
                                   owner_name=self.cfg.owner_name, basis=basis, confidence=0.98, accepted_quote=accepted)
        offered = []
        kept = bool(chat_review.validate(self.cfg, chat_review.ChatReview(batch_id="b", actions=[a]), self.root, proposals=offered))
        self.offered = bool(offered)
        return kept

    def test_request_and_promise_are_directional_on_every_channel(self):
        for mid in ("om_test", "wechat:test", "mail:test", "wecom:test", "dingtalk:test", "telegram:test", "https://test.slack.com/archives/C/p1"):
            with self.subTest(mid=mid):
                # the owner's own words that hand the work on, suggest, report someone else or ask: offered, never an item.
                # (「买一个来直接改」 has no such sign; telling it from 「先发招聘吧」 is the AI's reading: prompts/chat_extract.md)
                for text in ("你来把报价发我", "我建议你买一个", "他说“我明天把报价发你”", "你能帮我买一个吗", "小乙，帮忙把报价发一下"):
                    self.assertFalse(self.extract(mid, text, mine=True, basis="本人承诺"))
                    self.assertTrue(self.offered, f"{text}: lowered to 「可能漏掉的事」, not lost")
                for text in ("那我再试一下", "先发招聘吧", "我调整一下计划吧"):   # spoken commitments: the AI's reading stands
                    self.assertTrue(self.extract(mid, text, mine=True, basis="本人承诺"))
                self.assertTrue(self.extract(mid, "周报我来写", mine=True, basis="本人承诺"))
                self.assertTrue(self.extract(mid, "我明天把报价发你", mine=True, basis="本人承诺"))
                self.assertFalse(self.extract(mid, "我明天把报价发你", mine=False, basis="对方交办",
                                              after=["[11-30 12:00 我] 好的"], accepted="好的"))
                self.assertTrue(self.extract(mid, "请把报价单发我", mine=False, basis="对方交办"))
                self.assertFalse(self.extract(mid, "还有调试账号吗", mine=False, basis="对方交办"))
                self.assertFalse(self.extract(mid, "请把报价单发我", mine=False, basis="对方交办", mode="group"))
                self.assertTrue(self.extract(mid, "请把报价单发我", mine=False, basis="本人承诺",
                                             after=["[11-30 12:00 我] 好的"], accepted="好的"))
                self.assertFalse(self.extract(mid, "请把报价单发我", mine=False, basis="本人承诺",
                                              after=["[11-30 12:00 小乙] 好的"], accepted="好的"))

    def test_unknown_sender_requires_independent_evidence(self):
        self.assertFalse(self.extract("wechat:test", "请把报价单发我", mine=False, basis="对方交办", context="微信未标发送人"))
        self.assertTrue(self.extract("wechat:test", "小甲，请把报价单发我", mine=False, basis="对方交办", context="微信未标发送人"))

    def test_same_minute_order_and_owner_ids(self):
        def line(mid, sender, name, words):
            return {"message_id": mid, "create_time":"2026-11-30 11:59", "sender":{"id": sender, "name":name}, "content":words}
        rows = [line("old", "ou_owner","小甲","是的"), line("target", "peer","小乙","请发报价"),
                line("impostor","peer","我","好的"), line("reply","ou_owner","小甲","我来处理")]
        client = SimpleNamespace(config=self.cfg, _exec=lambda cmd: {"messages": rows})
        m = {"message_id":"target","chat_id":"c","sent_at":"2026-11-30 11:59"}
        background.add_followups(client, {"messages":[m]}, datetime.now(TZ))
        self.assertEqual(m["after"], ["[11-30 11:59 对方] 好的","[11-30 11:59 我] 我来处理"])

    def test_meeting_same_quote_different_speakers_and_orders(self):
        transcript = "00:01 小乙：我来处理报价。\n00:02 小甲：我来处理报价。\n00:03 小甲：你来处理合同。"
        def check(i, quote):
            action = SimpleNamespace(reference=transcript.splitlines()[i], quote=quote, owner_name="小甲", commitment_phrase=quote)
            return meeting_review.owner_is_grounded(action, transcript)
        self.assertFalse(check(0, "我来处理报价"), "said by someone else, the owner not named: not a fact")
        self.assertTrue(check(1, "我来处理报价"))
        self.assertTrue(check(2, "你来处理合同"), "the owner said it: a fact; whether it is theirs is the AI's reading")
        self.assertTrue(responsibility.doubt("你来处理合同", "你来处理合同", own=True), "…and words handing it on lower it to an offer")
        self.assertFalse(responsibility.doubt("我来处理报价", "我来处理报价", own=True))

    def test_wrong_chat_or_unconfirmed_delivery_cannot_change_an_item(self):
        target = {"去重键":"chat:wechat:original:0123456789", "原话引用":"[微信 · 同名 2026-11-30 11:00 我] 我来处理"}
        self.assertFalse(chat_review._compatible_chat(target, {"chat_id":"B", "chat_name":"微信 · 同名"}, {"wechat:original":"A"}))
        self.assertFalse(donecheck.may_close({"after":["[11:59 我] 报价还没发，明天发"]}, {"evidence":"明天发"}))
        self.assertFalse(donecheck.may_close({"after":[]}, {"evidence":"报价已发","url":"https://example.org"}))
        self.assertTrue(donecheck.may_close({"after":["[12:00 我] 报价已经发给你了"]}, {"evidence":"报价已经发给你了"}))
        self.assertFalse(responsibility.completion("收到"))

"""小清的产品助手：什么算产品使用问题、说明怎么拼、代办设置的白名单和「先确认再改」由代码把关（不看会员）。"""
from datetime import datetime, timedelta
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_matrix import assist, xiaobo_chat
from agent_matrix.config import load, save
from agent_matrix.models import Config as AppConfig
from agent_matrix.timeutil import TZ

PRODUCT = Path(assist.__file__).parent / "prompts" / "product"


class Topics(unittest.TestCase):
    def test_product_questions(self):
        for text, mod in [("微信怎么接入？", "sources"), ("为什么飞书的消息没收进来", "sources"),
                          ("API Key 在哪里填", "ai"), ("免费版能接几种来源", "membership"), ("会员多少钱", "membership"),
                          ("怎么导出我的事项", "data"), ("帮我把邮箱关掉", "actions"), ("下班后怎么不打扰我", "reminders"),
                          ("个人生活和日常工作有什么区别", "organize")]:
            got = assist.topics(text)
            self.assertIn(mod, got, text)
            self.assertEqual(got[0], "overview")

    def test_item_talk_is_not_a_product_question(self):
        for text in ["#118 先不做原型", "#23 的客户方案怎么改", "今天有什么要我处理的", "帮我记一件事：周五交报价",
                     "王小明那边进展如何", ""]:
            self.assertEqual(assist.topics(text), [], text)

    def test_every_module_has_its_notes_and_the_two_official_ai_names(self):
        for m in assist.MODULES:
            self.assertTrue((PRODUCT / f"{m}.md").is_file(), m)
        ai = (PRODUCT / "ai.md").read_text(encoding="utf-8")
        self.assertIn("AI 订阅套餐使用", ai)
        self.assertNotIn("提示词驱动", ai)
        self.assertIn("按量付费", ai)
        every = "".join(p.read_text(encoding="utf-8") for p in PRODUCT.glob("*.md"))
        for retired in ("AI 会员套餐", "外部 AI 接入", "API 按量付费", "提示词驱动", "复制接入提示词"):
            self.assertNotIn(retired, every)

    def test_actions_notes_match_the_whitelist(self):
        text = (PRODUCT / "actions.md").read_text(encoding="utf-8")
        documented = set(re.findall(r"^\| `(\w+)` \|", text, re.M))
        self.assertEqual(documented, {"source", "intake_mode", "main_ai", "chat_poll_minutes", "owner_name"})
        for op in documented:
            try:
                assist._parse({"op": op, "kind": "mail", "on": False, "value": {"chat_poll_minutes": 5}.get(op, "manual" if op == "intake_mode" else "codex")})
            except assist.Refused as exc:
                self.fail(f"{op}: {exc}")
        for kind in assist.SOURCE_KEYS:
            self.assertIn(kind, text)


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        save(self.root / "config.yaml", AppConfig(meeting_watch_enabled=False, chat_watch_enabled=False, feishu_tasks_enabled=False))
        self.now = datetime(2026, 11, 30, 10, 0, tzinfo=TZ)

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self):
        return load(self.root / "config.yaml")

    def test_harmless_change_is_made_at_once(self):
        res, keep = assist.setting(self.root, self.cfg(), {"op": "chat_poll_minutes", "value": 15}, "帮我改成 15 分钟", None, now=self.now)
        self.assertIsNone(keep)
        self.assertTrue(res["ok"])
        self.assertEqual(self.cfg().chat_poll_minutes, 15)

    def test_confirmation_is_enforced_by_code(self):
        act = {"op": "intake_mode", "value": "manual"}
        res, keep = assist.setting(self.root, self.cfg(), act, "帮我改成只手动", None, now=self.now)
        self.assertTrue(res["waiting"])
        self.assertNotEqual(self.cfg().intake_mode, "manual")
        # the model writing it again without the owner's yes changes nothing
        res2, keep2 = assist.setting(self.root, self.cfg(), act, "嗯我想想", keep, now=self.now)
        self.assertTrue(res2["waiting"])
        self.assertNotEqual(self.cfg().intake_mode, "manual")
        # a yes for a different change does not count
        res3, _ = assist.setting(self.root, self.cfg(), {"op": "intake_mode", "value": "all"}, "确认", keep2, now=self.now)
        self.assertTrue(res3["waiting"])
        # an old proposal does not count either
        res4, _ = assist.setting(self.root, self.cfg(), act, "确认", keep2, now=self.now + timedelta(hours=2))
        self.assertTrue(res4["waiting"])
        res5, keep5 = assist.setting(self.root, self.cfg(), act, "确认", keep2, now=self.now + timedelta(minutes=3))
        self.assertIsNone(keep5)
        self.assertNotIn("waiting", res5)
        self.assertEqual(self.cfg().intake_mode, "manual")

    def test_turning_wechat_on_follows_the_membership_rule_not_the_model(self):
        act = {"op": "source", "kind": "wechat", "on": True}
        _, keep = assist.setting(self.root, self.cfg(), act, "帮我打开微信", None, now=self.now)
        with mock.patch("agent_matrix.membership.limits", return_value={"plan": "free", "name": "免费版", "max_sources": 2,
                                                                         "wechat_allowed": False, "monthly_auto_items": 30}):
            with self.assertRaises(assist.Refused):
                assist.setting(self.root, self.cfg(), act, "确认", keep, now=self.now)
        self.assertFalse(self.cfg().wechat_enabled)

    def test_turning_a_source_off_needs_no_yes(self):
        c = self.cfg()
        c.mail_enabled = True
        save(self.root / "config.yaml", c)
        res, keep = assist.setting(self.root, self.cfg(), {"op": "source", "kind": "mail", "on": False}, "把邮箱关了", None, now=self.now)
        self.assertIsNone(keep)
        self.assertFalse(self.cfg().mail_enabled)

    def test_anything_else_is_refused(self):
        for act in [{"op": "logout"}, {"op": "source", "kind": "slack", "on": True}, {"op": "main_ai", "value": "rm -rf /"},
                    {"op": "chat_poll_minutes", "value": 2}]:
            with self.assertRaises(assist.Refused):
                assist.setting(self.root, self.cfg(), act, "确认", None, now=self.now)

    def test_open_to_everyone_no_membership_gate(self):
        c = self.cfg()
        c.worker_api_key, c.jira_token = "sk-fictional-never-shown-000", "fictional-jira-token-000"
        save(self.root / "config.yaml", c)
        with mock.patch("agent_matrix.membership.limits", return_value={"plan": "free", "name": "免费版", "max_sources": 2,
                                                                         "wechat_allowed": False, "monthly_auto_items": 30}):
            text = assist.knowledge(self.root, self.cfg(), assist.topics("微信怎么接入"))
        self.assertIn("产品说明", text)
        self.assertIn("接入来源", text)
        self.assertNotIn("sk-fictional-never-shown-000", text)
        self.assertNotIn("fictional-jira-token-000", text)

    def test_chat_applies_the_setting_and_keeps_the_pending_one_per_conversation(self):
        with mock.patch.object(xiaobo_chat, "_home", return_value=self.root / "xb"):
            (self.root / "xb").mkdir()
            act = [{"type": "setting", "op": "intake_mode", "value": "accepted"}]
            out = xiaobo_chat.apply(self.root, act, config=self.cfg(), said="改成分给我才接")
            self.assertIn("等你确认", out[0]["text"])
            self.assertEqual(xiaobo_chat.meta(self.root, "").get("pending_setting", {}).get("op"), "intake_mode")
            self.assertIn("在等本人确认", assist.pending_note(xiaobo_chat.meta(self.root, "").get("pending_setting")))
            out = xiaobo_chat.apply(self.root, act, config=self.cfg(), said="确认")
            self.assertNotIn("等你确认", out[0]["text"])
            self.assertEqual(self.cfg().intake_mode, "accepted")
            self.assertEqual(xiaobo_chat.meta(self.root, "").get("pending_setting"), {})


if __name__ == "__main__":
    unittest.main()

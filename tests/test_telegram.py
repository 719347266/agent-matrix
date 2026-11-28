"""电报 through the owner's own bot: read only, the owner's words known as theirs, through the same filter."""
from datetime import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_matrix.models import Config, MatrixError
from agent_matrix.sources import telegram
from agent_matrix.sources.chats import pending, table
from agent_matrix.state import State
from agent_matrix.timeutil import TZ

NOW = datetime(2026, 11, 28, 15, 0, tzinfo=TZ)
T = int(NOW.timestamp())
OWNER = 111


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = State(self.root / "state.db")
        table(self.state)
        self.addCleanup(self.state.close)


def tg_msg(uid, chat, text, *, kind="private", when=T - 60, name="陈总", mid=1, **extra):
    return {"message_id": mid, "date": when, "text": text, "from": {"id": uid, "first_name": name},
            "chat": {"id": chat, "type": kind, **({"title": "合作群"} if kind != "private" else {"first_name": name})}, **extra}


class TelegramTests(Base):
    config = Config(owner_name="王小明", telegram_enabled=True, telegram_token="123:abc")

    def fake(self, updates):
        calls = []

        def call(tok, method, params=None, timeout=30):
            calls.append((method, dict(params or {})))
            return {"getMe": {"id": 9, "username": "my_helper_bot", "can_read_all_group_messages": True},
                    "getUpdates": updates}.get(method)
        call.calls = calls
        return call

    def test_first_read_only_takes_the_place_then_new_lines_come_in(self):
        with patch.object(telegram, "_call", self.fake([{"update_id": 5, "message": tg_msg(222, 222, "明天把报价发我")}])):
            read = telegram.collect(self.config, self.state, NOW)
        self.assertEqual(read["chats"], [])                       # old updates are not dug up
        telegram.store(self.config, self.root, self.state, NOW, read)
        self.assertEqual(self.state.get(telegram.OFFSET), 6)
        call = self.fake([{"update_id": 6, "message": tg_msg(222, 222, "明天把报价发我", mid=2)}])
        with patch.object(telegram, "_call", call):
            read = telegram.collect(self.config, self.state, NOW)
        self.assertEqual([c for c, _ in call.calls], ["getUpdates"])   # the bot is known: getMe is not asked again
        self.assertEqual(call.calls[0][1]["offset"], 6)
        telegram.store(self.config, self.root, self.state, NOW, read)
        self.assertEqual([(m["chat_name"], m["sender_name"], m["text"]) for m in pending(self.state)],
                         [("电报 · 陈总", "陈总", "明天把报价发我")])

    def test_business_chats_know_the_owners_own_words(self):
        self.state.set(telegram.OFFSET, 1)
        updates = [{"update_id": 1, "business_connection": {"id": "bc", "user": {"id": OWNER}}},
                   {"update_id": 2, "business_message": tg_msg(OWNER, 222, "你把合同发我一下", name="王小明", mid=3)},
                   {"update_id": 3, "business_message": tg_msg(222, 222, "明天下午三点前把方案发我", mid=4)}]
        with patch.object(telegram, "_call", self.fake(updates)):
            read = telegram.collect(self.config, self.state, NOW)
        self.assertEqual(read["owner"], str(OWNER))
        telegram.store(self.config, self.root, self.state, NOW, read)
        got = {m["text"]: m["sender_name"] for m in pending(self.state)}
        self.assertEqual(got.get("明天下午三点前把方案发我"), "陈总")
        self.assertNotEqual(got.get("你把合同发我一下"), "陈总")     # the owner's ask of the other side is never theirs
        self.assertEqual(self.state.get("telegram:owner"), str(OWNER))

    def test_a_group_line_needs_to_be_about_the_owner_and_old_ones_are_left(self):
        self.state.set(telegram.OFFSET, 1)
        updates = [{"update_id": 1, "message": tg_msg(333, -100, "大家周末愉快", kind="supergroup")},
                   {"update_id": 2, "message": tg_msg(333, -100, "@my_helper_bot 周五前把数据发群里", kind="supergroup", mid=2)},
                   {"update_id": 3, "message": tg_msg(222, 222, "上个月的事", when=T - 5 * 86400, mid=3)}]
        with patch.object(telegram, "_call", self.fake(updates)):
            read = telegram.collect(self.config, self.state, NOW)
        telegram.store(self.config, self.root, self.state, NOW, read)
        self.assertEqual([m["text"] for m in pending(self.state)], ["@my_helper_bot 周五前把数据发群里"])

    def test_check_says_what_is_in_the_way(self):
        def call(tok, method, params=None, timeout=30):
            return {"getMe": {"username": "b", "can_read_all_group_messages": False}, "getWebhookInfo": {"url": ""}}[method]
        with patch.object(telegram, "_call", call):
            out = telegram.check(self.config)
        self.assertTrue(out["ok"] and out["privacy"])
        self.assertIn("/setprivacy", out["note"])
        self.assertFalse(telegram.check(Config())["ok"])
        self.assertIn("token", telegram._say(401, "Unauthorized"))


if __name__ == "__main__":
    unittest.main()

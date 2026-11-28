"""电报 and Discord through the owner's own bot: read only, the owner's words known as theirs, through the same filter."""
from datetime import datetime, timedelta
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_matrix.models import Config, MatrixError
from agent_matrix.sources import discord, telegram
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


class DiscordTests(Base):
    config = Config(owner_name="王小明", discord_enabled=True, discord_token="tok", discord_owner_id=str(OWNER))

    def fake(self, messages, last="9" * 18):
        calls = []

        def get(tok, path, timeout=30):
            calls.append(path)
            if path.startswith("/users/@me/guilds"):
                return [{"id": "g1", "name": "海外客户"}]
            if path == "/guilds/g1/channels":
                return [{"id": "c1", "name": "合作", "type": 0, "last_message_id": last},
                        {"id": "v1", "name": "语音", "type": 2, "last_message_id": last}]
            if path.startswith("/channels/c1/messages"):
                return messages
            raise AssertionError(path)
        get.calls = calls
        return get

    def msg(self, uid, text, *, minutes=5, mentions=(), bot=False):
        sid = discord.snowflake_for(NOW - timedelta(minutes=minutes))
        return {"id": sid, "type": 0, "content": text, "author": {"id": str(uid), "username": "lee", "bot": bot},
                "mentions": [{"id": str(m)} for m in mentions]}

    def test_reads_new_channel_lines_once_and_knows_the_owner(self):
        msgs = [self.msg(222, f"<@{OWNER}> 周五前把报价发我", minutes=9, mentions=[OWNER]),
                self.msg(OWNER, "好的，我周五前发", minutes=8),
                self.msg(333, "随便聊聊", minutes=7),
                self.msg(444, "自动通知", minutes=6, bot=True)]
        get = self.fake(msgs)
        with patch.object(discord, "_get", get):
            read = discord.collect(self.config, self.state, NOW)
        self.assertFalse(any("/channels/v1" in p for p in get.calls))   # voice channels are not read
        self.assertIn("after=" + discord.snowflake_for(NOW - discord.FIRST), get.calls[-1])   # first read: only the last day
        discord.store(self.config, self.root, self.state, NOW, read)
        got = {m["text"]: m["sender_name"] for m in pending(self.state)}
        self.assertEqual(got.get(f"<@{OWNER}> 周五前把报价发我"), "lee")
        self.assertEqual(got.get("好的，我周五前发"), "我")
        self.assertNotIn("随便聊聊", got)        # a server line not about the owner
        self.assertNotIn("自动通知", got)        # other bots are not people
        self.assertEqual(self.state.get(discord.PLACE)["c1"], msgs[-1]["id"])
        # nothing after the last one read: the channel is not asked again
        get = self.fake([], last=msgs[-1]["id"])
        with patch.object(discord, "_get", get):
            discord.collect(self.config, self.state, NOW)
        self.assertFalse(any(p.startswith("/channels/") for p in get.calls))

    def test_check_needs_the_message_content_switch(self):
        def get(tok, path, timeout=30):
            return {"/users/@me": {"username": "b"}, "/users/@me/guilds?limit=200": [{"id": "g"}],
                    "/applications/@me": {"flags": 0}}[path]
        with patch.object(discord, "_get", get):
            out = discord.check(self.config)
        self.assertFalse(out["ok"])
        self.assertIn("Message Content Intent", out["error"])
        with patch.object(discord, "_get", lambda tok, path, timeout=30: {"/applications/@me": {"flags": 1 << 19}}.get(path, [] if "guilds" in path else {"username": "b"})):
            out = discord.check(self.config)
        self.assertTrue(out["ok"])
        self.assertIn("邀请链接", out["note"])

    def test_no_token_says_so(self):
        with self.assertRaises(MatrixError):
            discord.collect(Config(), self.state, NOW)
        self.assertEqual(discord.snowflake_at(discord.snowflake_for(NOW)).timestamp() // 1, NOW.timestamp() // 1)


if __name__ == "__main__":
    unittest.main()

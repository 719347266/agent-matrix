"""微信读取钥匙过期: told precisely, messages not lost, read again once the keys are new."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from agent_matrix.models import Config
from agent_matrix.sources import wechat
from agent_matrix.state import State

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 11, 28, 10, 0, tzinfo=TZ)
T = int(NOW.timestamp())


def cli_home(keys, files):
    home = Path(tempfile.mkdtemp())
    db = home / "db_storage"
    (db / "message").mkdir(parents=True)
    for f in files:
        (db / "message" / f).write_bytes(b"x")
    (home / ".wechat-cli").mkdir()
    (home / ".wechat-cli/config.json").write_text(json.dumps({"db_dir": str(db)}))
    (home / ".wechat-cli/all_keys.json").write_text(json.dumps({f"message/{k}": {} for k in keys}))
    return home / ".wechat-cli"


class StaleKeyTests(unittest.TestCase):
    def test_a_message_file_without_a_key_is_named(self):
        home = cli_home(["message_0.db"], ["message_0.db", "message_1.db", "biz_message_0.db", "media_0.db", "message_fts.db"])
        self.assertEqual(wechat.stale_keys(home), ["message/biz_message_0.db", "message/message_1.db"])
        self.assertEqual(wechat.stale_keys(cli_home(["message_0.db", "message_1.db"], ["message_0.db", "message_1.db"])), [])
        self.assertIsNone(wechat.stale_keys(Path(tempfile.mkdtemp())), "no wechat-cli set up: cannot tell")


class MissedChatTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "state").mkdir()
        self.config = Config(owner_name="王小明", wechat_binary="wechat-cli")
        self.readable = False

    def run_cli(self, cli, *args, timeout=60):
        if args[0] == "sessions":
            return [{"chat": "曹智杰", "username": "wxid_c", "is_group": False, "unread": 1, "last_message": "收到",
                     "msg_type": "文本", "sender": "", "timestamp": T - 60}]
        lines = ["[2026-11-28 09:30] 曹智杰: 小王，合同今天下午发我一下", "[2026-11-28 09:59] 曹智杰: 收到"] if self.readable else []
        return {"messages": lines}

    def round(self, state, stale):
        seen, missed = wechat.cursors(state), dict(state.get("wechat:missed") or {})
        read = wechat.collect(self.config, seen, NOW, run=self.run_cli, missed=missed, stale=stale)
        return wechat.store(self.config, self.root, state, NOW, read)

    def test_old_keys_lose_nothing_and_new_keys_read_it_again(self):
        state = State(self.root / "state/state.db")
        self.addCleanup(state.close)
        self.round(state, ["message/message_1.db"])
        texts = [r[0] for r in state.db.execute("SELECT text FROM chat_candidates")]
        self.assertNotIn("小王，合同今天下午发我一下", texts, "with old keys only the chat list's last line is seen")
        self.assertIn("wxid_c", state.get("wechat:missed"), "the chat is remembered")
        self.assertEqual(state.get("wechat:status")["stale"], 1)
        self.round(state, ["message/message_1.db"])   # still old: nothing read again, nothing lost
        self.assertIn("wxid_c", state.get("wechat:missed"))
        self.readable = True
        self.round(state, [])                         # new keys: read again from where it stopped
        texts = [r[0] for r in state.db.execute("SELECT text FROM chat_candidates")]
        self.assertIn("小王，合同今天下午发我一下", texts)
        self.assertNotIn("wxid_c", state.get("wechat:missed") or {})
        self.assertEqual(state.get("wechat:status")["stale"], 0)


if __name__ == "__main__":
    unittest.main()

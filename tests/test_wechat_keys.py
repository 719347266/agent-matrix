"""微信读取钥匙过期: told precisely, messages not lost, read again once the keys are new."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock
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


class FullImportTests(unittest.TestCase):
    """The first pass reads every readable chat at once, not four at a time, so nothing has to be added by hand."""

    @unittest.mock.patch.object(wechat, "binary", return_value="fixture-cli")
    def test_no_cap_reads_all_changed_chats_and_passes_the_sessions_limit(self, _binary):
        asked = {}

        def run(cli, *args, timeout=60):
            if args[0] == "sessions":
                asked["limit"] = args[-1]
                return [{"chat": f"群{i}", "username": f"u{i}", "is_group": True, "unread": 1, "last_message": "在吗",
                         "msg_type": "文本", "sender": "李雷", "timestamp": T - i} for i in range(30)]
            return {"messages": [f"[2026-11-28 09:3{args[1][-1]}] 李雷: @王小明 看一下"]}

        config = Config(owner_name="王小明")
        few = wechat.collect(config, {}, NOW, run=run, max_chats=4, stale=[], sessions_limit=40)
        self.assertEqual(len(few["chats"]), 4, "an ordinary round reads only a few")
        self.assertEqual(asked["limit"], "40")
        allc = wechat.collect(config, {}, NOW, run=run, since_hours=24 * 7, max_chats=200, stale=[], sessions_limit=200)
        self.assertEqual(len(allc["chats"]), 30, "the full import reads them all")
        self.assertEqual(asked["limit"], "200")


class BlockedTests(unittest.TestCase):
    """A WeChat that forbids reading its memory: say so, never make the owner type a password for a doomed try."""

    def test_renew_returns_blocked_without_a_password_prompt(self):
        import unittest.mock as mock
        prompted = []
        with mock.patch.object(wechat, "binary", lambda c: "wechat-cli"), \
             mock.patch.object(wechat, "blocked_by_wechat", lambda: True), \
             mock.patch.object(wechat.subprocess, "run", lambda *a, **k: prompted.append(a) or None):
            import sys
            if sys.platform != "darwin":
                self.skipTest("macOS only")
            got = wechat.renew(Config(wechat_binary="wechat-cli"))
        self.assertTrue(got.get("blocked"))
        self.assertIn("微信", got["error"])
        self.assertEqual(prompted, [], "no osascript / sudo was run: nothing a password could do")

    def test_store_marks_blocked_when_stale_and_forbidden(self):
        import unittest.mock as mock
        root = Path(tempfile.mkdtemp())
        (root / "state").mkdir()
        state = State(root / "state/state.db")
        self.addCleanup(state.close)
        read = {"chats": [], "waiting": 0, "listed": 0, "behind": 0, "stale": ["message/message_1.db"]}
        with mock.patch.object(wechat, "blocked_by_wechat", lambda: True):
            wechat.store(Config(owner_name="王小明"), root, state, NOW, read)
        self.assertTrue(state.get("wechat:status")["blocked"])


if __name__ == "__main__":
    unittest.main()

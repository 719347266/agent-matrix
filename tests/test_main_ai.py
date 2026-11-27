"""One AI drives 小波: a signed-in subscription first, its models pulled once it is signed in; tools are connected by it
in a terminal the owner watches."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import app, local_sessions, modelcheck, thread
from agent_matrix.models import Config


class MainAiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_a_signed_in_subscription_has_its_models_pulled_once_per_sign_in(self):
        started = []
        with patch("agent_matrix.modelcheck.check_later", lambda root, config, name, sig=None: started.append((name, sig)) or True):
            subs = app._subs_with_models(self.root, Config(), [
                {"name": "claude", "installed": True, "state": "订阅", "who": "me@x.com"},
                {"name": "codex", "installed": True, "state": "没登录"},
                {"name": "gemini", "installed": False, "state": "没装"}])
        self.assertEqual(started, [("claude", "订阅|me@x.com|")], "only the one signed in")
        self.assertEqual(subs[0]["models"], [])
        thread.set_setting(self.root, "models:claude", {"at": "11-27 19:00", "sig": "订阅|me@x.com|", "models": [{"value": "", "label": "账号默认（Opus 5.5）", "id": "x"}]})
        started.clear()
        with patch("agent_matrix.modelcheck.check_later", lambda root, config, name, sig=None: started.append(name)):
            subs = app._subs_with_models(self.root, Config(), [{"name": "claude", "installed": True, "state": "订阅", "who": "me@x.com"}])
            self.assertEqual(started, [], "already pulled for this sign-in")
            self.assertEqual(subs[0]["models"], [{"value": "", "label": "账号默认（Opus 5.5）"}])
            app._subs_with_models(self.root, Config(), [{"name": "claude", "installed": True, "state": "订阅", "who": "other@x.com"}])
            self.assertEqual(started, ["claude"], "another account signed in: pulled again")

    def test_the_check_keeps_which_sign_in_it_was_for(self):
        with patch("agent_matrix.modelcheck.probe", lambda root, config, name, model: {"ok": True, "real": "claude-opus-5-5", "error": "", "seconds": 1}), \
                patch("agent_matrix.modelcheck.candidates", lambda c, n: ["opus"]):
            out = modelcheck.check(self.root, Config(), "claude", sig="订阅|a|")
        self.assertEqual(out["sig"], "订阅|a|")

    def test_connecting_a_tool_opens_the_owners_own_ai_with_what_to_do(self):
        opened = []
        with patch("agent_matrix.workenv.claude_binary", lambda c: "/x/claude"), patch("agent_matrix.sessions.open_terminal", opened.append), \
                patch("agent_matrix.setupshim._cmd", lambda root: "/h/.agent-matrix/bin/xinxiang-setup"), \
                patch("agent_matrix.local_sessions._windows", lambda: False):   # the Mac way (Windows: test_api_engine)
            local_sessions.setup_in_terminal(self.root, Config(), "claude", "wechat")
        self.assertEqual(len(opened), 1)
        self.assertIn("/x/claude", opened[0])
        for part in ("doctor --only wechat", "guide wechat", "wechat-cli", "不发任何消息"):
            self.assertIn(part, opened[0])


class RelayTests(unittest.TestCase):
    def test_codex_on_a_relay_is_not_called_signed_out(self):
        from agent_matrix import engines
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / "config.toml").write_text('model_provider = "custom"\n[model_providers.custom]\nname = "SWATO"\nbase_url = "http://127.0.0.1:15721/v1"\n', encoding="utf-8")
            with patch("agent_matrix.workenv.owner_codex_home", lambda: home):
                self.assertEqual(engines._codex_relay(), "SWATO（127.0.0.1:15721）")
            (home / "config.toml").write_text('model = "gpt-5.5"\n', encoding="utf-8")
            with patch("agent_matrix.workenv.owner_codex_home", lambda: home):
                self.assertEqual(engines._codex_relay(), "")

    def test_an_ai_where_nothing_answered_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            thread.set_setting(root, "models:gemini", {"at": "11-27 19:00", "sig": "不清楚||", "models": [], "failed": {"": "IneligibleTier"}})
            subs = app._subs_with_models(root, Config(), [{"name": "gemini", "installed": True, "state": "不清楚"}])
        self.assertEqual(subs[0]["state"], "用不了")
        self.assertIn("IneligibleTier", subs[0]["detail"])


class ReleaseParentTests(unittest.TestCase):
    def test_a_handed_in_prep_lets_the_owners_step_go_on(self):
        from agent_matrix.prework import release_parent

        class G:
            def __init__(self, rows):
                self.data, self.writes = {r["record_id"]: r for r in rows}, []

            def rows(self):
                return list(self.data.values())

            def update(self, row, patch, key, source):
                self.writes.append((row["record_id"], patch))
                self.data[row["record_id"]].update(patch)

        g = G([{"record_id": "p", "编号": 100, "状态": ["卡住"], "卡点": "等#135备材料"},
               {"record_id": "c", "编号": 135, "状态": ["待验收"], "父事项": [{"id": "p"}]},
               {"record_id": "o", "编号": 50, "状态": ["卡住"], "卡点": "等客服回复"}])
        self.assertEqual(release_parent(g, g.data["c"]), 100)
        self.assertEqual(g.data["p"]["状态"], ["进行中"])
        self.assertIsNone(g.data["p"]["卡点"])
        self.assertEqual(g.data["p"]["进度"], "材料备好了，看 #135")
        self.assertEqual(g.data["o"]["状态"], ["卡住"], "an item waiting on someone else is left alone")
        self.assertIsNone(release_parent(g, {"record_id": "x", "编号": 9}))

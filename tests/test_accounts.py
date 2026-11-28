"""几个订阅账号换着用：多加的账号有自己的登录，平时的技能、插件、设置和会话接到原来的设置上；删掉它不动原来的设置。"""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import accounts, engines
from agent_matrix.models import Config


@unittest.skipUnless(accounts.supported(), "links: not on Windows yet")
class AccountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        p = patch.dict(os.environ, {"HOME": str(self.home)})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        usual = self.home / ".claude"
        (usual / "skills" / "写周报").mkdir(parents=True)
        (usual / "settings.json").write_text("{}")
        (usual / ".credentials.json").write_text("secret")

    def test_a_new_account_shares_the_setup_but_not_the_sign_in(self):
        self.assertEqual([a["id"] for a in accounts.listing("claude")], [""], "only the usual one at first")
        acc = accounts.add("claude")
        home = accounts.folder("claude", acc)
        self.assertTrue((home / "skills").is_symlink())
        self.assertEqual(os.readlink(home / "settings.json"), str(self.home / ".claude" / "settings.json"))
        self.assertTrue((self.home / ".claude" / "projects").is_dir() and (home / "projects").is_symlink(),
                        "conversations are shared: an item's talk goes on after a switch")
        self.assertFalse((home / ".credentials.json").exists(), "the sign-in is the account's own")
        self.assertEqual(accounts.env("claude"), {}, "not chosen yet: the usual one")
        accounts.choose("claude", acc)
        self.assertEqual(accounts.env("claude"), {"CLAUDE_CONFIG_DIR": str(home)})
        self.assertEqual([a["chosen"] for a in accounts.listing("claude")], [False, True])
        with self.assertRaises(ValueError):
            accounts.choose("claude", "nope")
        accounts.remove("claude", acc)
        self.assertFalse(home.exists())
        self.assertTrue((self.home / ".claude" / "skills" / "写周报").is_dir(), "removing an account never touches the usual setup")
        self.assertEqual(accounts.env("claude"), {}, "back to the usual one")

    def test_asking_and_signing_in_go_to_that_account(self):
        acc = accounts.add("claude")
        accounts.choose("claude", acc)
        cfg = Config()
        with patch("agent_matrix.workenv._env", lambda c: {"PATH": "/bin", **accounts.env("claude")}):
            self.assertEqual(engines._account_env(cfg, "claude", None)["CLAUDE_CONFIG_DIR"], str(accounts.folder("claude", acc)))
            self.assertNotIn("CLAUDE_CONFIG_DIR", engines._account_env(cfg, "claude", ""), "the usual one: the owner's own setup")
        opened = []
        with patch("agent_matrix.workenv.claude_binary", lambda c: "/bin/claude"), \
                patch("agent_matrix.sessions.open_terminal", opened.append):
            engines.login(cfg, "claude", acc)
            engines.login(cfg, "claude")
        self.assertEqual(opened[0], f"env CLAUDE_CONFIG_DIR={accounts.folder('claude', acc)} /bin/claude auth login")
        self.assertEqual(opened[1], "/bin/claude auth login")

    def test_codex_api_account_is_isolated_and_uses_its_own_provider(self):
        from agent_matrix.workenv import provider_overrides
        acc = accounts.add_codex_api("https://example.invalid/v1", "fictional-key")
        auth = accounts.folder("codex", acc) / "auth.json"
        self.assertEqual(auth.stat().st_mode & 0o777, 0o600)
        self.assertEqual(accounts.chosen("codex"), "")
        accounts.choose("codex", acc)
        self.assertEqual(engines._codex_relay(), "example.invalid")
        self.assertIn('model_providers.superlist.base_url="https://example.invalid/v1"', provider_overrides())
        self.assertNotIn("fictional-key", str(provider_overrides()) + str(accounts.listing("codex")))

    def test_an_account_is_named_after_who_signed_in(self):
        acc = accounts.add("claude")
        said = {"": {"state": "订阅", "detail": "x", "installed": True, "name": "claude", "label": "Claude Code"},
                acc: {"state": "订阅", "detail": "y", "installed": True, "who": "b@example.com", "name": "claude", "label": "Claude Code"}}
        with patch("agent_matrix.engines.subscription", lambda c, name, account=None: dict(said.get(account, said[""]), name=name)):
            subs = {s["name"]: s for s in engines.subscriptions(Config())}
        self.assertEqual([a["label"] for a in subs["claude"]["accounts"]], ["默认账号", "b@example.com"])
        self.assertEqual(accounts.listing("claude")[1]["label"], "b@example.com")
        self.assertNotIn("accounts", subs["gemini"], "Gemini: one account")


if __name__ == "__main__":
    unittest.main()

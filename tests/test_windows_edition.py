"""Windows 版：不放会员相关内容（会员页、价格、升级入口、「仅 Pro」文案），额度照常生效（按免费档），被拒绝只说「当前额度不支持」。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from test_cloudaccount import FakeCloud
except ImportError:
    from tests.test_cloudaccount import FakeCloud
from agent_matrix import app, cloudaccount as ca, inbox, membership
from agent_matrix.config import save
from agent_matrix.models import Config

WORDS = ("升级", "Pro", "会员", "免费版", "价格", "充值")


def cfg(**kw):
    return Config(**{"meeting_watch_enabled": False, "chat_watch_enabled": False, "feishu_tasks_enabled": False, **kw})


class WindowsEdition(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cloud = FakeCloud()
        self.addCleanup(self.cloud.stop)
        self.cloud.plan = "pro"
        self.config = cfg(cloud_cn_url=self.cloud.url)
        ca.start_login(self.root, self.config, "cn", "feishu")
        for f in self.cloud.flows.values():
            f["done"] = True
        ca.poll_login(self.root)
        ca.sync(self.root)

    def relogin(self, plan):
        import shutil
        self.cloud.plan = plan
        shutil.rmtree(self.root / "state/cloud")
        ca.start_login(self.root, self.config, "cn", "feishu")
        for f in self.cloud.flows.values():
            f["done"] = True
        ca.poll_login(self.root)
        ca.sync(self.root)

    def win(self):
        return patch.object(ca, "windows", return_value=True)

    def test_a_pro_credential_is_pro_on_windows_and_a_free_one_is_free(self):
        with self.win():
            self.assertTrue(membership.can(self.root, "wechat"), "a paying member stays a member on Windows")
            lim = membership.limits(self.root)
            self.assertEqual((lim["plan"], lim["max_sources"], lim["monthly_auto_items"]), ("pro", None, None))
            view = app._cloud_view(self.root, cfg(cloud_cn_url=self.cloud.url))
            for key in ("plan", "plan_name", "prices", "upgrade", "credits"):
                self.assertNotIn(key, view, "still nothing about plans on the page")
        # a free account: the free limits hold
        self.relogin("free")
        with self.win():
            lim = membership.limits(self.root)
            self.assertEqual((lim["plan"], lim["max_sources"], lim["wechat_allowed"], lim["monthly_auto_items"]), ("free", 2, False, 30))
            c = cfg(mail_enabled=True, feishu_tasks_enabled=True, dingtalk_enabled=True)
            self.assertEqual(len(membership.selection(self.root, c)["allowed"]), 2)
            membership.record_auto(self.root, 30)
            self.assertFalse(membership.intake_open(self.root))

    def test_refusals_say_only_the_current_quota_does_not_allow_it(self):
        self.relogin("free")
        with self.win():
            for kind in ("wechat", "dingtalk"):
                ok, code, why = membership.check_connect(self.root, cfg(mail_enabled=True, feishu_tasks_enabled=True), kind)
                self.assertFalse(ok)
                self.assertEqual(why, "当前额度不支持")
            save(self.root / "config.yaml", cfg(mail_enabled=True, feishu_tasks_enabled=True))
            blocked = app._source_gate(self.root, "dingtalk")
            self.assertEqual((blocked["reply"], blocked["upgrade"]), ("当前额度不支持", False))

    def test_what_the_page_gets_has_nothing_about_plans(self):
        self.relogin("free")
        save(self.root / "config.yaml", cfg(cloud_cn_url=self.cloud.url, mail_enabled=True, wechat_enabled=True))
        with self.win():
            view = app._cloud_view(self.root, cfg(cloud_cn_url=self.cloud.url, mail_enabled=True, wechat_enabled=True))
            self.assertTrue(view["windows_edition"])
            mb = view["membership"]
            for key in ("upgrade", "prices", "account_id"):
                self.assertNotIn(key, mb)
            for key in ("plan", "plan_name", "trial", "days_left", "credits", "prices", "upgrade"):
                self.assertNotIn(key, view)
            self.assertEqual([d["paused"] for d in mb["sources"]["detail"] if d["kind"] == "wechat"], ["quota"])

    def test_messages_the_owner_reads_do_not_mention_plans(self):
        self.relogin("free")
        with self.win():
            membership.record_auto(self.root, 24)
            membership.notices(self.root)
            texts = " ".join(m["title"] + m.get("summary", "") for m in inbox.messages(self.root))
            self.assertIn("快到上限", texts)
            for w in WORDS:
                self.assertNotIn(w, texts)
            from agent_matrix.models import MatrixError
            membership.record_auto(self.root, 10)
            from agent_matrix import chat_review
            from agent_matrix.state import State
            from agent_matrix.timeutil import TZ
            from datetime import datetime
            state = State(self.root / "state/state.db")
            self.addCleanup(state.close)
            with self.assertRaises(MatrixError) as said:
                chat_review.prepare(cfg(), state, self.root, datetime.now(TZ), force=True)
            for w in WORDS:
                self.assertNotIn(w, str(said.exception))


if __name__ == "__main__":
    unittest.main()

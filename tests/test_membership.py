"""会员规则（电脑端）：免费 2 种来源、微信仅 Pro、每月自动收进 30 件、超额暂停与升级后补处理、降级选择保留、80% 提醒、补报、按账号隔离。

全是虚构数据；账号服务用 test_cloudaccount 里的本机假服务（权益凭证是真签名）。
"""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from agent_matrix import cloudaccount as ca, membership, chat_review
from agent_matrix.models import Config
from agent_matrix.state import State
from agent_matrix.timeutil import TZ
try:
    from test_cloudaccount import FakeCloud   # unittest discover -s tests
except ImportError:
    from tests.test_cloudaccount import FakeCloud


def cfg(**kw):
    return Config(**{"meeting_watch_enabled": False, "chat_watch_enabled": False, "feishu_tasks_enabled": False, **kw})


class MembershipTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ca, "windows", return_value=False))  # membership UI rules, platform-independent fixture
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cloud = FakeCloud()
        self.addCleanup(self.cloud.stop)
        self.config = cfg(cloud_cn_url=self.cloud.url)

    def login(self, plan="free", **extra):
        self.cloud.plan = plan
        self.cloud.limit_extra = extra
        out = ca.start_login(self.root, self.config, "cn", "feishu")
        for f in self.cloud.flows.values():
            f["done"] = True
        ca.poll_login(self.root)
        ca.sync(self.root)

    # ---- plan rules ----
    def test_signed_out_and_free_get_two_kinds_no_wechat_thirty_a_month(self):
        lim = membership.limits(self.root)
        self.assertEqual((lim["plan"], lim["max_sources"], lim["wechat_allowed"], lim["monthly_auto_items"]), ("free", 2, False, 30))

    def test_pro_and_the_old_plan_names_are_unlimited(self):
        for name in ("pro", "basic", "premium"):
            with self.subTest(name):
                self.root = Path(tempfile.mkdtemp())
                self.cloud.wechat_limit = 99
                self.login(name)
                lim = membership.limits(self.root)
                self.assertEqual((lim["plan"], lim["max_sources"], lim["wechat_allowed"], lim["monthly_auto_items"]), ("pro", None, True, None))
                self.assertEqual(ca.view(self.root, self.config)["plan_name"], "Pro")

    def test_a_signed_free_credential_carries_the_limits(self):
        self.login("free", max_sources=2, wechat_allowed=False, monthly_auto_items=30)
        self.assertEqual(membership.limits(self.root)["plan"], "free")

    # ---- sources ----
    def test_two_source_kinds_are_free_and_a_third_is_stopped(self):
        c = cfg(mail_enabled=True, feishu_tasks_enabled=True)
        self.assertEqual(membership.connected(c), ["feishu", "mail"])
        self.assertEqual(membership.can_connect(self.root, c, "mail"), (True, ""))
        ok, why = membership.can_connect(self.root, c, "dingtalk")
        self.assertFalse(ok)
        self.assertIn("最多接入 2 种来源", why)
        self.assertEqual(membership.can_connect(self.root, cfg(mail_enabled=True), "dingtalk"), (True, ""))

    def test_the_same_kind_with_several_accounts_counts_once(self):
        c = cfg(mail_enabled=True, mail_accounts=[{"address": "a@example.com"}, {"address": "b@example.com"}], feishu_tasks_enabled=True)
        self.assertEqual(membership.connected(c), ["feishu", "mail"])
        c2 = cfg(meeting_watch_enabled=True, chat_watch_enabled=True, feishu_tasks_enabled=True)
        self.assertEqual(membership.connected(c2), ["feishu"], "Feishu chats, tasks and meetings are one source")
        self.assertEqual(membership.can_connect(self.root, c2, "mail"), (True, ""))

    def test_wechat_is_pro_only_and_nothing_is_deleted(self):
        c = cfg(wechat_enabled=True)
        ok, why = membership.can_connect(self.root, c, "wechat")
        self.assertFalse(ok)
        self.assertIn("仅 Pro", why)
        self.assertFalse(membership.source_on(self.root, c, "wechat"))
        self.assertTrue(c.wechat_enabled, "the setting stays; reading stops")
        self.assertFalse(ca.wechat_allow(self.root, "wxid_a", "虚构"))
        self.assertTrue(membership.summary(self.root, c)["sources"]["wechat_locked"])
        self.cloud.wechat_limit = 99
        self.login("pro")
        self.assertTrue(membership.source_on(self.root, c, "wechat"))
        self.assertEqual(membership.can_connect(self.root, cfg(), "wechat"), (True, ""))

    def test_refusals_carry_a_code_and_windows_never_mentions_upgrading(self):
        c = cfg(mail_enabled=True, feishu_tasks_enabled=True)
        ok, code, why = membership.check_connect(self.root, c, "dingtalk")
        self.assertEqual((ok, code), (False, "SOURCE_LIMIT"))
        self.assertIn("升级 Pro", why)
        self.assertEqual(membership.check_connect(self.root, c, "wechat")[1], "WECHAT_PRO_ONLY")
        with patch.object(membership, "windows", return_value=True):
            for kind in ("dingtalk", "wechat"):
                ok, code, why = membership.check_connect(self.root, c, kind)
                self.assertEqual((ok, why), (False, "当前额度不支持"))
                self.assertNotRegex(why, "Pro|升级|会员")

    def test_membership_actions_in_the_app(self):
        from agent_matrix import app
        from agent_matrix.config import save
        c = cfg(mail_enabled=True, feishu_tasks_enabled=True, dingtalk_enabled=True, cloud_cn_url=self.cloud.url)
        save(self.root / "config.yaml", c)
        self.login("free", max_sources=2, wechat_allowed=False, monthly_auto_items=30)
        status, reply = app.cloud_action(self.root, {"op": "membership_view"})
        self.assertEqual(status, 200)
        src = reply["membership"]["sources"]
        self.assertEqual(src["choose_count"], 2)
        self.assertTrue(src["default_applied"])
        self.assertEqual([(d["kind"], d["reading"]) for d in src["detail"]], [("feishu", True), ("mail", True), ("dingtalk", False)])
        self.assertEqual(src["detail"][2]["paused"], "over_limit")
        status, reply = app.cloud_action(self.root, {"op": "membership_choose", "keep": ["mail", "dingtalk"]})
        self.assertEqual(status, 200)
        src = app.cloud_action(self.root, {"op": "membership_view"})[1]["membership"]["sources"]
        self.assertEqual([d["kind"] for d in src["detail"] if d["reading"]], ["mail", "dingtalk"])
        self.assertFalse(src["default_applied"])

    def test_the_gate_on_every_connect_path_uses_the_same_code(self):
        from agent_matrix import app
        from agent_matrix.config import save
        save(self.root / "config.yaml", cfg(mail_enabled=True, feishu_tasks_enabled=True))
        for kind, code in (("dingtalk", "SOURCE_LIMIT"), ("wecom", "SOURCE_LIMIT"), ("jira", "SOURCE_LIMIT"), ("wechat", "WECHAT_PRO_ONLY")):
            blocked = app._source_gate(self.root, kind)
            self.assertEqual(blocked["code"], code, kind)
            self.assertFalse(blocked["ok"])

    def test_over_the_limit_after_a_downgrade_the_owner_picks_two_and_the_rest_stop_reading(self):
        c = cfg(mail_enabled=True, feishu_tasks_enabled=True, dingtalk_enabled=True)
        sel = membership.selection(self.root, c)
        self.assertTrue(sel["selection_required"] and sel["default_applied"])
        self.assertEqual(len(sel["allowed"]), 2, "never all stopped: the first two keep reading until the owner picks")
        self.assertEqual(sel["allowed"], ["feishu", "mail"])
        self.assertTrue(membership.source_on(self.root, c, "feishu") and not membership.source_on(self.root, c, "dingtalk"))
        detail = membership.summary(self.root, c)["sources"]["detail"]
        self.assertEqual([(d["kind"], d["reading"], d["paused"]) for d in detail],
                         [("feishu", True, None), ("mail", True, None), ("dingtalk", False, "over_limit")])
        with self.assertRaises(ca.CloudError):
            membership.choose(self.root, c, ["feishu", "mail", "dingtalk"])
        sel = membership.choose(self.root, c, ["mail", "dingtalk"])
        self.assertEqual((sel["allowed"], sel["locked"], sel["selection_required"]), (["mail", "dingtalk"], ["feishu"], False))
        self.assertTrue(membership.source_on(self.root, c, "mail"))
        self.assertFalse(membership.source_on(self.root, c, "feishu"))
        self.assertTrue(c.feishu_tasks_enabled, "authorisation and settings are kept")
        # Pro again: everything is read, the choice is not lost
        self.cloud.wechat_limit = 99
        self.login("pro")
        self.assertTrue(all(membership.source_on(self.root, c, k) for k in ("feishu", "mail", "dingtalk")))

    # ---- automatic intake ----
    def test_only_automatic_intake_counts_and_thirty_pauses_it(self):
        from agent_matrix.workflow import AUTO_INTAKE_SOURCES
        self.assertEqual(AUTO_INTAKE_SOURCES, membership.AUTO_SOURCES)
        self.assertNotIn("manual", membership.AUTO_SOURCES)
        self.assertNotIn("migration:split", membership.AUTO_SOURCES)
        for _ in range(29):
            membership.record_auto(self.root)
        self.assertTrue(membership.intake_open(self.root))
        membership.record_auto(self.root)
        self.assertFalse(membership.intake_open(self.root))
        self.assertEqual(membership.intake_state(self.root), {"limit": 30, "used": 30, "full": True, "month": ca._month()})
        self.assertTrue(membership.intake_open(self.root, now=datetime(2099, 1, 5, tzinfo=TZ)), "a new natural month")

    def test_the_gateway_counts_a_created_item_once_and_not_a_manual_one(self):
        from types import SimpleNamespace
        from agent_matrix.workflow import Gateway

        class Row(dict):
            pass

        class Client:
            def __init__(self, root):
                self.root, self.config, self.made = root, SimpleNamespace(tables={"事项表": "t"}, base_token="b"), []

            def call(self, *args, write=False):
                self.made.append(1)
                return {"record_id_list": ["rec1"]}

        class FakeState:
            def __init__(self):
                self.kv = {}

            def operation(self, key):
                return None

            def set(self, k, v):
                self.kv[k] = v

            def once(self, key, fn):
                return fn()

        client = Client(self.root)
        g = Gateway.__new__(Gateway)
        g.client, g.state, g.coords, g.progress = client, FakeState(), ["--base-token", "b", "--table-id", "t"], lambda *_: None
        rows = [{"record_id": "rec1", "去重键": "k1", "标题": "虚构"}]
        g.rows = lambda: rows if client.made else []
        with patch("agent_matrix.workflow.matches", lambda a, b: True):
            g.create({"标题": "虚构"}, "k1", "chat-review")
            self.assertEqual(membership.used(self.root), 1)
            g.create({"标题": "虚构二"}, "k1", "manual")   # 手动新建：不计
            self.assertEqual(membership.used(self.root), 1)

    def _candidates(self, n=3):
        from agent_matrix.sources import chats
        state = State(self.root / "state.db")
        self.addCleanup(state.close)
        chats.table(state)
        for i in range(n):
            state.db.execute("INSERT INTO chat_candidates (message_id,chat_id,chat_name,chat_mode,sender_id,sender_name,sent_at,text,context,kind,status) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (f"m{i}", "c1", "虚构群", "group", "s1", "甲", "2026-11-29 10:0%d" % i, f"请你处理第{i}件", "[]", "找你的", "pending"))
        state.db.commit()
        return state, chats

    def test_when_full_the_candidates_stay_pending_and_are_picked_up_after_upgrade(self):
        state, chats = self._candidates()
        now = datetime(2026, 11, 29, 10, 30, tzinfo=TZ)
        config = cfg(chat_watch_enabled=True)
        membership.record_auto(self.root, 30, now=now)
        with patch.object(chat_review.chats, "expire_old", lambda *a, **k: None):
            out = chat_review.check(config, state, now, self.root)
            self.assertEqual((out["run_model"], out["reason"], out["candidates"]), (False, "quota_full", 3))
            self.assertEqual([r[0] for r in state.db.execute("SELECT status FROM chat_candidates")], ["pending"] * 3, "not lost, not marked skipped")
            with self.assertRaises(Exception) as caught:
                chat_review.prepare(config, state, self.root, now, force=True)
            self.assertIn("升级 Pro", str(caught.exception))
            self.cloud.wechat_limit = 99
            self.login("pro")
            out = chat_review.check(config, state, now, self.root)
            self.assertNotEqual(out.get("reason"), "quota_full", "upgraded: the same candidates go on")
            self.assertEqual(len(chats.pending(state)), 3)

    def test_eighty_percent_is_said_once_a_month(self):
        membership.record_auto(self.root, 23)
        self.assertEqual(membership.notices(self.root), [])
        membership.record_auto(self.root)
        self.assertEqual(membership.notices(self.root), ["auto_items"])
        self.assertEqual(membership.notices(self.root), [])

    def test_counts_are_kept_per_account_and_reported_as_numbers_only(self):
        membership.record_auto(self.root, 5)
        self.login("pro")
        self.assertEqual(membership.used(self.root), 0, "another product account starts from its own count")
        membership.record_auto(self.root, 7)
        membership.report(self.root, self.config)
        sent = self.cloud.usage_reports[-1]
        self.assertEqual(sorted(sent), ["auto_items", "month", "sources"])
        self.assertEqual((sent["auto_items"], sent["sources"]), (7, 0))
        ca.logout(self.root)
        self.assertEqual(membership.used(self.root), 5, "the signed-out count is still the local one")

    def test_offline_counts_are_kept_and_reported_when_back(self):
        self.login("pro")
        membership.record_auto(self.root, 3)
        self.cloud.stop()
        membership.report(self.root, self.config)   # quiet failure
        self.assertEqual(membership.used(self.root), 3)
        self.assertEqual([c for c in self.cloud.calls if c[1] == "/v1/membership/usage"], [])
        self.cloud = FakeCloud()
        self.addCleanup(self.cloud.stop)

    def test_the_account_page_gets_a_summary(self):
        s = membership.summary(self.root, cfg(mail_enabled=True))
        self.assertEqual((s["plan"], s["max_sources"], s["wechat_allowed"]), ("free", 2, False))
        self.assertEqual(s["sources"]["connected"], [{"kind": "mail", "name": "邮箱", "allowed": True}])
        self.assertEqual(s["intake"]["limit"], 30)


if __name__ == "__main__":
    unittest.main()


class StateCarriesTheMembershipSummary(unittest.TestCase):
    """build_state 里的 cloud 视图一旦出错会被吞掉，页面就拿不到账号/会员信息——必须有测试盯着。"""

    def test_the_cloud_view_and_the_membership_summary_reach_the_page(self):
        from agent_matrix import app
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        view = app._cloud_view(root, cfg())
        self.assertIn("membership", view, "the summary is part of the account view")
        self.assertEqual(view["membership"]["plan"], "free")
        self.assertEqual(view["membership"]["intake"]["limit"], 30)
        state = app.build_state(root)
        self.assertIn("cloud", state["settings"], "build_state swallows errors: a missing key is the only sign")
        self.assertFalse(state["gate"]["allowed"], "signed out: the page only gets the login view (no membership summary)")

"""系统通知：事项上的变化变成几条短通知——合并、不重复、夜里攒着、关了就不发、点了去对的地方。"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from agent_matrix import inbox, itemstore, notices, xiaobo
from agent_matrix.timeutil import TZ

T0 = datetime(2026, 12, 2, 10, 0, tzinfo=TZ)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = T0
        self.look()   # the first look only learns what is there

    def look(self, minutes=0):
        self.now += timedelta(minutes=minutes)
        return notices.collect(self.root, self.now)

    def settle(self):
        """Let the merge window pass and look again: what comes out now."""
        return self.look(minutes=2)

    def item(self, title, **fields):
        return itemstore.create(self.root, {"标题": title, "状态": "未开始", **fields})

    def n(self, rid):
        return int(next(r for r in itemstore.rows(self.root, ["编号"]) if r["record_id"] == rid)["编号"])

    def said(self, made):
        return [(x["title"], x["body"], x["target"]) for x in made]


class WhatIsSaid(Base):
    def test_the_first_look_says_nothing_about_what_was_already_there(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        itemstore.create(root, {"标题": "早就有的事", "状态": "未开始"})
        self.assertEqual(notices.collect(root, T0), [])
        self.assertEqual(notices.collect(root, T0 + timedelta(minutes=5)), [])

    def test_a_new_item_title_is_the_item_and_a_click_opens_it(self):
        rid = self.item("整理季度报表")
        self.assertEqual(self.look(), [], "just seen: it may still change, so it waits a moment")
        self.assertEqual(self.said(self.settle()), [(f"#{self.n(rid)} 整理季度报表", "新事项", f"item-{self.n(rid)}")])
        self.assertEqual(self.settle(), [], "said once")

    def test_the_body_says_where_a_new_item_came_from(self):
        rid = self.item("会员弹窗优化开发及测试验收", 来源="飞书任务")
        mine = self.item("给妈妈打电话", 来源="手动")
        self.look()
        self.look(minutes=0.5)
        rid2 = self.item("复盘会议纪要", 来源="会议")
        self.look(minutes=2)
        made = self.settle()
        self.assertEqual(self.said(made), [("新增 3 件事项", "会员弹窗优化开发及测试验收、给妈妈打电话、复盘会议纪要", "list")])
        self.item("一件单独来的", 来源="飞书任务")
        self.look()
        self.assertEqual(self.said(self.settle())[0][:2], (f"#{self.n(rid2) + 1} 一件单独来的", "新事项 · 来自飞书任务"))

    def test_a_batch_of_new_items_is_one_notification_that_opens_the_list(self):
        for t in ("写周报", "约客户", "改合同", "订机票", "交发票"):
            self.item(t)
        self.look()
        made = self.settle()
        self.assertEqual(self.said(made), [("新增 5 件事项", "写周报、约客户、改合同 等", "list")])

    def test_a_batch_still_coming_in_waits_for_its_last_item(self):
        self.item("第一件")
        self.look()
        self.now += timedelta(seconds=80)
        self.item("第二件")
        self.assertEqual(self.look(minutes=0.25), [], "the first is old enough, but the batch is still growing")
        self.assertEqual(self.said(self.settle()), [("新增 2 件事项", "第一件、第二件", "list")])

    def test_several_changes_of_one_item_close_together_are_one_notification_about_where_it_ended(self):
        rid = self.item("接口联调", 执行方="AI")
        self.look()
        self.settle()
        itemstore.update(self.root, rid, {"状态": "进行中"})
        self.look()
        itemstore.update(self.root, rid, {"状态": "待验收"})
        self.look(minutes=0.5)
        self.assertEqual(self.said(self.settle()), [(f"#{self.n(rid)} 接口联调", "AI 交付了，等你验收", f"item-{self.n(rid)}")])

    def test_each_kind_in_one_short_sentence(self):
        a = self.item("写需求文档", 执行方="AI")
        b = self.item("报销", 执行方="我")
        c = self.item("合同盖章", 执行方="我")
        d = self.item("首页改版", 执行方="AI")
        e = self.item("回访客户", 执行方="我")
        self.look()
        self.settle()
        itemstore.update(self.root, a, {"状态": "卡住", "卡点": "缺接口文档，请补一份"})
        itemstore.update(self.root, b, {"状态": "卡住", "卡点": "发票丢了"})
        itemstore.update(self.root, c, {"状态": "待确认"})
        self.look()
        got = {x["title"].split(" ", 1)[1]: x["body"] for x in self.settle()}
        itemstore.update(self.root, e, {"状态": "完成"})
        plan = xiaobo._plan_file(self.root, d)
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps({"state": "waiting", "version": "v1", "plan": {"question": ""}}))
        self.look()
        got.update({x["title"].split(" ", 1)[1]: x["body"] for x in self.settle()})
        self.assertEqual(got, {"写需求文档": "AI 在问你：缺接口文档，请补一份", "报销": "卡住了，要你处理：发票丢了",
                               "合同盖章": "等你定谁来做、什么时候做完", "首页改版": "计划已出，等你确认", "回访客户": "已完成"})
        self.assertTrue(all(len(b) <= notices.BODY_MAX for b in got.values()))

    def test_a_plan_with_a_question_says_the_question(self):
        rid = self.item("活动方案", 执行方="AI")
        self.look()
        self.settle()
        plan = xiaobo._plan_file(self.root, rid)
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps({"state": "waiting", "plan": {"question": "预算按 5 万还是 10 万？"}}))
        self.look()
        self.assertEqual(self.said(self.settle())[0][1], "计划等你定：预算按 5 万还是 10 万？")

    def test_the_same_sentence_is_not_said_twice_within_half_an_hour(self):
        rid = self.item("对账", 执行方="AI")
        self.look()
        self.settle()
        for status in ("卡住", "进行中", "卡住"):
            itemstore.update(self.root, rid, {"状态": status, "卡点": "缺银行流水"})
            self.look()
            self.settle()
        bodies = [x["body"] for x in notices.alerts(self.root, self.now)["items"]]
        self.assertEqual(bodies.count("AI 在问你：缺银行流水"), 1)

    def test_the_inbox_own_reminders_come_once(self):
        inbox.add(self.root, "sys-1", "⚠ 会议提取没做成\n原因：网络断了", kind="system")
        self.look()
        made = self.settle()
        self.assertEqual([x["title"] for x in made], ["⚠ 会议提取没做成"])
        self.assertEqual(self.settle(), [])


class WhenNotToSay(Base):
    def test_quiet_hours_hold_everything_and_the_morning_gets_one_summary(self):
        self.now = datetime(2026, 12, 2, 23, 30, tzinfo=TZ)
        for t in ("夜里一", "夜里二", "夜里三", "夜里四", "夜里五", "夜里六"):
            rid = self.item(t, 执行方="AI")
        self.look()
        self.assertEqual(self.settle(), [])
        itemstore.update(self.root, rid, {"状态": "待验收"})
        self.look(minutes=60)
        self.assertEqual(self.look(minutes=60 * 3), [], "still night")
        a = notices.alerts(self.root, self.now)
        self.assertTrue(a["quiet"])
        self.assertIn("安静时段", a["why"])
        self.now = datetime(2026, 12, 3, 8, 1, tzinfo=TZ)
        made = self.look()
        self.assertEqual(self.said(made), [("新增 5 件事项", "夜里一、夜里二、夜里三 等", "list"),
                                          (f"#{self.n(rid)} 夜里六", "新事项；AI 交付了，等你验收", f"item-{self.n(rid)}")],
                         "the night's new items in one, the one that already moved on its own")

    def test_more_than_a_few_at_once_become_one(self):
        rids = [self.item(t, 执行方="AI") for t in ("一", "二", "三", "四", "五")]
        self.look()
        self.settle()
        for rid in rids:
            itemstore.update(self.root, rid, {"状态": "待验收"})
        self.look()
        self.assertEqual(self.said(self.settle()), [("有 5 件事项有新动静", "一、二、三 等", "list")])

    def test_quiet_hours_can_be_changed_or_switched_off(self):
        notices.set_quiet(self.root, True, "22:00", "7:30")
        self.assertEqual(notices.settings(self.root)["quiet"], {"on": True, "from": "22:00", "to": "07:30"})
        self.assertTrue(notices.in_quiet(notices.settings(self.root)["quiet"], datetime(2026, 12, 2, 6, 0, tzinfo=TZ)))
        self.assertFalse(notices.in_quiet(notices.settings(self.root)["quiet"], datetime(2026, 12, 2, 8, 0, tzinfo=TZ)))
        notices.set_quiet(self.root, False)
        self.assertFalse(notices.in_quiet(notices.settings(self.root)["quiet"], datetime(2026, 12, 2, 23, 30, tzinfo=TZ)))
        with self.assertRaises(ValueError):
            notices.set_quiet(self.root, True, "25:00")

    def test_turned_off_nothing_is_sent_and_nothing_saved_up_pops_out_later(self):
        notices.set_enabled(self.root, False)
        self.item("关着的时候来的")
        self.look()
        self.assertEqual(self.settle(), [])
        self.assertEqual(notices.alerts(self.root, self.now)["items"], [])
        self.assertFalse(notices.alerts(self.root, self.now)["enabled"])
        notices.set_enabled(self.root, True)
        self.assertEqual(self.settle(), [], "turned on again: only what happens from now on")
        self.item("开了以后来的")
        self.look()
        self.assertEqual([x["title"].split(" ", 1)[1] for x in self.settle()], ["开了以后来的"])


class ForTheShells(Base):
    def test_ids_only_grow_and_the_newest_are_listed(self):
        for t in ("一", "二"):
            self.item(t)
            self.look()
            self.settle()
        a = notices.alerts(self.root, self.now)
        ids = [x["id"] for x in a["items"]]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(set(a["items"][0]), {"id", "title", "body", "n", "target", "kind", "time"})
        self.assertTrue(a["enabled"])
        self.assertFalse(a["quiet"])

    def test_the_monitor_hands_these_to_the_menu_bar(self):
        from agent_matrix import monitor
        self.item("给菜单栏看的")
        self.look()
        self.settle()
        self.assertTrue(monitor._proactive(self.root, [])["alerts"]["items"][-1]["title"].endswith(" 给菜单栏看的"))


class OnlyTheSystemsNotifications(unittest.TestCase):
    def test_the_mac_app_draws_no_notification_of_its_own(self):
        root = Path(__file__).resolve().parents[1] / "macapp"
        swift = (root / "AgentMatrixMonitor.swift").read_text(encoding="utf-8")
        for gone in ("final class Banner", "struct BannerView", "NSPanel(", "Banner.shared"):
            self.assertNotIn(gone, swift)
        self.assertIn("UNUserNotificationCenter.current().add", swift)
        self.assertIn('content.userInfo = ["target": target]', swift, "a click opens the item or the list")
        self.assertIn('show(root, target: target)', swift)

    def test_asked_each_time_and_only_the_installed_app_sends(self):
        swift = (Path(__file__).resolve().parents[1] / "macapp" / "AgentMatrixMonitor.swift").read_text(encoding="utf-8")
        post = swift[swift.index("func post(_ title: String, _ body: String, target: String)"):][:900]
        self.assertIn("guard Notifier.mayNotify else { return }", post, "test builds and temporary data folders never notify")
        self.assertIn("getNotificationSettings", post, "the permission is asked each time, not remembered from start-up")
        self.assertNotIn("Banner", post)
        self.assertNotIn("var allowed", swift, "no permission remembered from start-up")


if __name__ == "__main__":
    unittest.main()

"""整理时段（tidytime）：复盘整理类的后台作业白天不做，每天到点、小清空闲时集中做一轮；错过了开机后第一次空闲补做；
每周一轮深度整理；立即整理；本人明确要的照旧马上做；第二天第一次打开小清时说一次改了哪些记忆，每条能撤销。"""
from datetime import datetime, timedelta
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_matrix import aidrivers, drive, memory, tidy, tidytime, worktime
from agent_matrix import thread as conversation
from agent_matrix.timeutil import TZ

ROWS = [{"record_id": "r1", "编号": 1, "标题": "定会员积分规则", "状态": ["完成"], "执行方": ["AI"]}]
MON = datetime(2026, 11, 23, tzinfo=TZ)   # a Monday


def setUpModule():   # a signed-in owner; the account boundary is tested in test_account_gate.py
    global _auth
    _auth = [patch("agent_matrix.account_gate.allowed", return_value=True),
             patch("agent_matrix.account_gate.status", return_value={"allowed": True, "state": "ready", "user": "test-owner"})]
    for p in _auth:
        p.start()


def tearDownModule():
    for p in _auth:
        p.stop()


def at(day, hm):
    h, m = map(int, hm.split(":"))
    return (MON + timedelta(days=day)).replace(hour=h, minute=m)


def snap(rows=ROWS):
    return patch("agent_matrix.snapshot._snapshot", return_value={"rows": rows})


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "state").mkdir()
        aidrivers.hello(self.root, "Antigravity")

    def clock(self, when):
        """tidytime and worktime both read this time."""
        p1 = patch("agent_matrix.tidytime._now", side_effect=lambda now=None: now or when)
        p2 = patch("agent_matrix.worktime._now", side_effect=lambda now=None: now or when)
        p1.start(), p2.start()
        self.addCleanup(p1.stop), self.addCleanup(p2.stop)

    def done_at(self, when):
        """The round for the slot before `when` has run."""
        conversation.set_setting(self.root, tidytime.DONE, tidytime._iso(tidytime.slot(self.root, when)))


class WhenItRuns(Base):
    def test_time_follows_the_end_of_work_unless_chosen_and_the_deep_day(self):
        worktime.choose(self.root, mode="work", end="19:00")
        got = tidytime.get(self.root)
        self.assertEqual((got["time"], got["follows_end"], got["deep_day"]), ("19:00", True, 4))
        self.assertIn("下班后", got["text"])
        tidytime.choose(self.root, at="21:30", deep_day=6)
        got = tidytime.get(self.root)
        self.assertEqual((got["time"], got["follows_end"], got["deep_label"]), ("21:30", False, "周日"))
        tidytime.choose(self.root, at="")
        self.assertEqual(tidytime.get(self.root)["time"], "19:00", "back to the end of work")
        for bad in ({"at": "25:00"}, {"deep_day": 7}):
            with self.assertRaises(ValueError):
                tidytime.choose(self.root, **bad)

    def test_the_first_time_it_starts_tonight_not_by_day(self):
        worktime.choose(self.root, mode="work", end="18:30")
        self.assertFalse(tidytime.due(self.root, at(1, "10:00")), "just upgraded in the morning: nothing by day")
        self.assertTrue(tidytime.due(self.root, at(1, "18:30")), "that evening: the first round")
        conversation.set_setting(self.root, tidytime.DONE, None)
        self.assertTrue(tidytime.due(self.root, at(2, "20:00")), "upgraded in the evening: tonight's round as usual")

    def test_once_a_day_after_its_time_and_not_by_day(self):
        worktime.choose(self.root, mode="work", end="18:30")
        self.done_at(at(0, "20:00"))                                  # Monday's round ran
        self.assertFalse(tidytime.due(self.root, at(1, "10:00")), "Tuesday by day: nothing")
        self.assertFalse(tidytime.due(self.root, at(1, "18:29")))
        self.assertTrue(tidytime.due(self.root, at(1, "18:30")), "Tuesday after work: the round")
        self.assertEqual(tidytime.slot(self.root, at(1, "18:29")), at(0, "18:30"))

    def test_only_when_idle_and_once_started_it_goes_on(self):
        worktime.choose(self.root, mode="work", end="18:30")
        self.done_at(at(0, "20:00"))
        now = at(1, "18:40")
        worktime.touch(self.root, now - timedelta(minutes=3))         # the owner is using 小清
        self.assertFalse(tidytime.on(self.root, now))
        self.assertFalse(tidytime.on(self.root, now + timedelta(minutes=20), busy=True), "something of theirs is being worked on")
        self.assertTrue(tidytime.on(self.root, now + timedelta(minutes=20)))
        tidytime.start(self.root, now + timedelta(minutes=20))
        worktime.touch(self.root, now + timedelta(minutes=25))
        self.assertTrue(tidytime.on(self.root, now + timedelta(minutes=26), busy=True), "started: it is not stopped halfway")
        tidytime.finish(self.root, now + timedelta(minutes=40))
        self.assertFalse(tidytime.due(self.root, now + timedelta(hours=2)))
        self.assertFalse(tidytime.on(self.root, now + timedelta(hours=2)))

    def test_a_missed_round_runs_at_the_first_idle_time_after_the_computer_is_back(self):
        worktime.choose(self.root, mode="work", end="18:30")
        self.done_at(at(0, "20:00"))                                  # Monday ran; the computer was off Tuesday evening
        morning = at(2, "09:05")                                      # Wednesday morning
        self.assertTrue(tidytime.due(self.root, morning), "missed: caught up")
        self.assertTrue(tidytime.on(self.root, morning))
        tidytime.start(self.root, morning)
        tidytime.finish(self.root, morning + timedelta(minutes=30))
        self.assertFalse(tidytime.due(self.root, at(2, "15:00")), "once: not again by day")
        self.assertTrue(tidytime.due(self.root, at(2, "18:31")), "Wednesday's own round in the evening")

    def test_the_weekly_deep_round_is_the_one_on_its_day_or_the_first_after(self):
        worktime.choose(self.root, mode="work", end="18:30")
        tidytime.choose(self.root, deep_day=4)                        # Friday
        conversation.set_setting(self.root, tidytime.DEEP_DONE, tidytime._iso(at(-3, "18:30")))   # last Friday
        st = tidytime.start(self.root, at(3, "19:00"))               # Thursday
        self.assertFalse(st["deep"])
        tidytime.finish(self.root, at(3, "19:30"))
        st = tidytime.start(self.root, at(5, "10:00"))               # Friday's round was missed: Saturday morning
        self.assertTrue(st["deep"])
        self.assertEqual(st["deep_slot"], tidytime._iso(at(4, "18:30")))
        tidytime.finish(self.root, at(5, "10:30"))
        self.assertFalse(tidytime.start(self.root, at(5, "19:00"))["deep"], "Saturday evening: an ordinary round")

    def test_tidy_now_runs_at_once_even_while_the_owner_uses_it(self):
        worktime.choose(self.root, mode="work", end="18:30")
        now = at(1, "11:00")
        self.done_at(now)
        worktime.touch(self.root, now)
        self.assertFalse(tidytime.on(self.root, now))
        tidytime.ask(self.root, now)
        self.assertTrue(tidytime.on(self.root, now, busy=True))
        st = tidytime.start(self.root, now)
        self.assertTrue(st["manual"])
        tidytime.finish(self.root, now + timedelta(minutes=5))
        self.assertFalse(tidytime.asked(self.root))
        self.assertFalse(tidytime.due(self.root, now + timedelta(minutes=6)))


class WhatWaits(Base):
    """learn, catalog, people and tidy wait for the round; what the owner asked for does not."""

    def by_day(self):
        worktime.choose(self.root, mode="always")
        tidytime.choose(self.root, at="23:59")
        self.done_at(datetime.now(TZ))                                # today's round is not due yet (or yesterday's ran)

    def test_learning_from_feedback_waits_for_the_round(self):
        self.by_day()
        memory.record_outcome(self.root, "r1", "退回", "别这么啰嗦")
        conversation.add(self.root, "r1", "me", "feedback", "不行，私聊发给他")
        with snap():
            self.assertIsNone(drive._prepare_learn(self.root, None, "Antigravity"))
            self.assertIsNone(drive.next_job(self.root, None, "Antigravity", kinds=["learn"], builtin=True), "by day: not taken")
            tidytime.ask(self.root)
            job = drive.next_job(self.root, None, "Antigravity", kinds=["learn"], builtin=True)
        self.assertEqual(job["kind"], "learn", "立即整理: learned now")

    def test_a_correction_about_how_a_kind_is_written_is_not_kept_waiting(self):
        self.by_day()
        conversation.add(self.root, "r1", "me", "feedback", "需求文档的验收标准要写成表格")
        conversation.set_setting(self.root, "learned_at", (datetime.now(TZ) - timedelta(hours=1)).isoformat(timespec="seconds"))
        with snap(), patch("agent_matrix.habits.kinds", return_value=["需求文档"]), \
                patch("agent_matrix.habits.render", return_value="# 需求文档"), patch("agent_matrix.habits.load", return_value={}):
            job = drive._prepare_learn(self.root, None, "Antigravity")
        self.assertEqual(job["kind"], "learn", "the template changes within the half hour, by day too")
        self.assertIsNone(tidytime.started(self.root), "and it does not start the round")

    def test_tidying_the_memory_waits_for_the_round(self):
        self.by_day()
        memory.record_outcome(self.root, "r1", "退回", "太长了")
        with snap():
            self.assertTrue(tidy.due(self.root))
            self.assertIsNone(drive._prepare_tidy(self.root, None, "Antigravity"))
            self.assertIsNone(drive.next_job(self.root, None, "本机 GPT", kinds=["tidy"], builtin=True), "by day: nothing")
            tidytime.ask(self.root)
            self.assertEqual(drive.next_job(self.root, None, "本机 GPT", kinds=["tidy"], builtin=True)["kind"], "tidy")

    def test_templates_by_day_only_when_the_owner_asks_and_weekly_in_the_deep_round(self):
        from agent_matrix import specs
        self.by_day()
        memory.set_profile(self.root, "## 在做的事\n会员")
        tried = lambda: conversation.setting(self.root, "catalog:tried", "")
        with patch("agent_matrix.habits.collect", return_value={}):
            self.assertIsNone(drive._prepare_catalog(self.root, None, "Antigravity"))
            self.assertEqual(tried(), "", "the first distilling waits for the round too")
            conversation.set_setting(self.root, "catalog:asked", datetime.now(TZ).isoformat(timespec="seconds"))
            self.assertTrue(specs.catalog_asked(self.root))
            drive._prepare_catalog(self.root, None, "Antigravity")
            self.assertNotEqual(tried(), "", "重新整理 by day: done now")
        # weekly: in the deep round, again when not done since the deep day began (not "a week after the last one")
        friday = at(4, "18:30")
        conversation.set_setting(self.root, "catalog:at", (friday - timedelta(days=6, hours=23)).isoformat(timespec="seconds"))
        conversation.set_settings(self.root, {"catalog:tried": "", "catalog:asked": ""})
        self.assertFalse(specs.catalog_due(self.root, friday + timedelta(minutes=5)), "the old weekly rule: not yet")
        self.assertTrue(specs.catalog_due(self.root, friday + timedelta(minutes=5), since=friday), "the deep round: due")
        conversation.set_setting(self.root, "catalog:at", (friday + timedelta(minutes=30)).isoformat(timespec="seconds"))
        self.assertFalse(specs.catalog_due(self.root, friday + timedelta(hours=2), since=friday), "done in this deep round")

    def test_people_by_day_only_the_ones_the_owner_named(self):
        self.by_day()
        people = [{"name": "张三"}, {"name": "李四"}]
        from agent_matrix import contacts
        contacts.ask(self.root, "李四", datetime.now(TZ))
        with snap(), patch("agent_matrix.contacts.due", return_value=people), patch("agent_matrix.contacts.directory", return_value=[]), \
                patch("agent_matrix.contacts.evidence", return_value="说过的话"):
            job = drive._prepare_people(self.root, None, "Antigravity")
            self.assertEqual([p["name"] for p in job["ref"]["people"]], ["李四"], "by day: only the one asked for")
            drive._close(self.root, drive._open(self.root, job, "Antigravity"), "done")
            tidytime.ask(self.root)
            tidytime.start(self.root)
            job = drive._prepare_people(self.root, None, "Antigravity")
        self.assertEqual([p["name"] for p in job["ref"]["people"]], ["张三", "李四"], "in the round: everyone due")

    def test_what_the_owner_asks_the_ai_to_do_is_not_delayed(self):
        self.by_day()
        from agent_matrix import versions
        versions.ask_organize(self.root)
        with snap():
            job = drive.next_job(self.root, None, "Antigravity", kinds=["organize"])
        self.assertEqual(job["kind"], "organize", "整理项目和版本 by day: at once")
        self.assertIsNone(tidytime.started(self.root))

    def test_urgent_work_is_not_affected_by_the_round(self):
        worktime.choose(self.root, mode="work", end="18:30")
        night = at(1, "23:00")
        self.clock(night)
        with patch("agent_matrix.drive.next_job", return_value=None) as taken, \
                patch("agent_matrix.drive.local_kinds", return_value=["item", "chat", "learn", "tidy"]):
            from agent_matrix import worker
            from agent_matrix.models import Config
            worker.run_loop(self.root, Config())
        self.assertEqual(sorted(taken.call_args.kwargs["kinds"]), ["learn", "tidy"], "after hours: the round only")
        worktime.choose(self.root, mode="always")
        with patch("agent_matrix.drive.next_job", return_value=None) as taken, \
                patch("agent_matrix.drive.local_kinds", return_value=["item", "chat", "meeting", "learn"]):
            worker.run_loop(self.root, Config())
        self.assertIn("item", taken.call_args.kwargs["kinds"], "in the hours: the owner's work as before")


class TheRoundEnds(Base):
    def test_it_ends_when_every_kind_found_nothing_and_nothing_is_open(self):
        worktime.choose(self.root, mode="always")
        tidytime.ask(self.root)
        with snap([]):
            self.assertIsNone(drive.next_job(self.root, None, "Antigravity", kinds=list(tidytime.QUIET), builtin=True))
        self.assertIsNone(tidytime.started(self.root), "nothing to do: the round is over at once")
        self.assertFalse(tidytime.due(self.root))

    def test_a_job_still_open_keeps_it_going_and_a_kind_nobody_takes_does_not_hold_it_forever(self):
        worktime.choose(self.root, mode="always")
        tidytime.ask(self.root)
        memory.record_outcome(self.root, "r1", "退回", "太长了")
        with snap():
            job = drive.next_job(self.root, None, "本机 GPT", kinds=["tidy"], builtin=True)
            self.assertEqual(job["kind"], "tidy")
            self.assertFalse(drive.evening_finish(self.root, ["learn", "catalog", "people"]), "the tidy job is still open")
            drive._close(self.root, job, "done")
            self.assertFalse(drive.evening_finish(self.root), "tidy has not said it has nothing more")
            st = tidytime.started(self.root)
            conversation.set_setting(self.root, tidytime.STARTED, {**st, "at": (datetime.now(TZ) - timedelta(hours=2)).isoformat(timespec="seconds")})
            self.assertTrue(drive.evening_finish(self.root), "after an hour with nothing open: over")


class MorningSummary(Base):
    def change(self, text):
        tidy.record_spec(self.root, "需求文档", text, "从你的纠正里学的", "", text)
        return tidytime._last_change(self.root)

    def test_said_once_the_next_morning_with_undo_and_not_at_all_when_nothing_changed(self):
        tidytime.start(self.root)
        first, second = self.change("「需求文档」的要求加了一条：验收写成表格"), self.change("「周报」的要求加了一条：先写结论")
        tidytime.finish(self.root)
        to = datetime.fromisoformat(conversation.setting(self.root, tidytime.SUMMARY)["to"])
        self.assertIsNone(tidytime.summary_message(self.root, to + timedelta(minutes=5)), "not the same evening")
        conversation.set_setting(self.root, "memory_undone_test", 1)
        from agent_matrix import db as database
        con = database.open(self.root, "xinxiang")
        with con:
            con.execute("UPDATE memory_updates SET status='undone' WHERE id=?", (second,))
        con.close()
        msg = tidytime.summary_message(self.root, tidytime.morning_after(to) + timedelta(hours=4))
        self.assertIn("改了 1 条", msg["text"], "one was undone already: not listed")
        self.assertEqual([a["undo"] for a in msg["actions"]], [{"memory": first}])
        self.assertIn("我的交付物：「需求文档」", msg["actions"][0]["text"])
        self.assertIsNone(tidytime.summary_message(self.root, tidytime.morning_after(to) + timedelta(hours=5)), "said once")
        tidytime.start(self.root)
        tidytime.finish(self.root)
        self.assertIsNone(conversation.setting(self.root, tidytime.SUMMARY), "nothing changed: nothing to say")

    def test_a_round_asked_for_is_told_at_once_and_undone_ones_are_marked(self):
        tidytime.ask(self.root)
        tidytime.start(self.root)
        one = self.change("「方案」的要求加了一条：给两版")
        tidytime.finish(self.root)
        msg = tidytime.summary_message(self.root)
        self.assertTrue(msg and msg["text"].startswith("刚才整理记忆"))
        from agent_matrix import db as database
        con = database.open(self.root, "xinxiang")
        with con:
            con.execute("UPDATE memory_updates SET status='undone' WHERE id=?", (one,))
        con.close()
        [shown] = tidytime.mark_undone(self.root, [msg])
        self.assertTrue(shown["actions"][0]["undone"])

    def test_the_chat_says_it_when_小清_is_opened(self):
        from agent_matrix import app, xiaobo_chat
        tidytime.ask(self.root)
        tidytime.start(self.root)
        self.change("「方案」的要求加了一条：给两版")
        tidytime.finish(self.root)
        cid = xiaobo_chat._cid(self.root)
        app._tidy_summary(self.root, cid)
        app._tidy_summary(self.root, cid)
        said = [m for m in xiaobo_chat.messages(self.root, cid=cid) if m.get("kind") == "tidy_summary"]
        self.assertEqual(len(said), 1)
        self.assertEqual(said[0]["model"], "整理记忆")


class OtherWorkInTheRound(Base):
    def setUp(self):
        super().setUp()
        self.flushed = []
        fake = types.ModuleType("agent_matrix.cindy_writeback")
        left = [2, 0]
        fake.flush = lambda root: self.flushed.append(1) or left.pop(0)
        import agent_matrix   # `from . import cindy_writeback` takes the package's attribute once the real one was imported
        for p in (patch.dict(sys.modules, {"agent_matrix.cindy_writeback": fake}), patch.object(agent_matrix, "cindy_writeback", fake, create=True)):
            p.start()
            self.addCleanup(p.stop)
        started = patch("agent_matrix.aisources.start", side_effect=lambda root, **k: self.indexed.append(1))
        self.indexed = []
        started.start()
        self.addCleanup(started.stop)

    def test_writebacks_to_cindy_and_the_index_run_in_the_round_until_nothing_is_left(self):
        worktime.choose(self.root, mode="always")
        tidytime.choose(self.root, at="23:59")
        self.done_at(datetime.now(TZ))
        with patch("agent_matrix.tidytime.index_empty", return_value=False):
            self.assertEqual(tidytime.hooks(self.root, wait=True), [], "by day: nothing")
            tidytime.ask(self.root)
            tidytime.start(self.root)
            self.assertEqual(sorted(tidytime.hooks(self.root, wait=True)), ["aisources", "cindy_writeback"])
            self.assertEqual(tidytime.hooks(self.root, wait=True), ["cindy_writeback"], "2 still waiting: again next time")
            self.assertEqual(tidytime.hooks(self.root, wait=True), [], "all sent; the index once per round")
            tidytime.finish(self.root)
            self.assertEqual(tidytime.hooks(self.root, wait=True), [], "after the round: not again until the next one")
        self.assertEqual((len(self.flushed), len(self.indexed)), (2, 1))

    def test_the_first_index_is_built_without_waiting_for_the_round(self):
        worktime.choose(self.root, mode="always")
        tidytime.choose(self.root, at="23:59")
        self.done_at(datetime.now(TZ))
        with patch("agent_matrix.tidytime.index_empty", return_value=True):
            self.assertEqual(tidytime.hooks(self.root, wait=True), ["aisources"])
        self.assertEqual(self.flushed, [], "write-backs still wait for the round")

    def test_a_missing_writeback_module_is_skipped(self):
        import agent_matrix
        gone = getattr(agent_matrix, "cindy_writeback", None)
        if gone is not None:
            delattr(agent_matrix, "cindy_writeback")
            self.addCleanup(setattr, agent_matrix, "cindy_writeback", gone)
        with patch.dict(sys.modules, {"agent_matrix.cindy_writeback": None}):
            self.assertEqual(tidytime._cindy_writeback(self.root), 0)


class BackgroundProgram(Base):
    def listener(self):
        from agent_matrix.config import Config, save
        from agent_matrix.listen import Listener
        save(self.root / "config.yaml", Config())
        return Listener(self.root / "config.yaml")

    def test_after_hours_the_ai_employee_is_woken_for_the_round_and_only_then(self):
        worktime.choose(self.root, mode="work", end="18:30")
        self.done_at(at(0, "20:00"))
        listener = self.listener()
        off = {"on": False, "urgent": False, "text": "已停"}
        for when, woken in ((at(1, "15:00"), 0), (at(1, "19:00"), 1)):
            self.clock(when)
            with patch("agent_matrix.tidytime.hooks", return_value=[]), patch.object(listener, "wake_worker") as wake:
                listener.tidy_round(None, off)
            self.assertEqual(wake.call_count, woken, when)
        tidytime.start(self.root, at(1, "19:00"))
        tidytime.finish(self.root, at(1, "19:30"))
        self.clock(at(1, "21:00"))
        with patch("agent_matrix.tidytime.hooks", return_value=[]), patch.object(listener, "wake_worker") as wake:
            listener.tidy_round(None, off)
        self.assertEqual(wake.call_count, 0, "done for tonight")

    def test_the_timer_runs_the_rounds_other_work_instead_of_indexing_every_ten_minutes(self):
        listener = self.listener()
        with patch("agent_matrix.listen.account_allowed", return_value=True), \
                patch.object(listener, "every", side_effect=lambda name, _: name == "tidy_round"), \
                patch.object(listener, "wake_worker"), patch("agent_matrix.syncnow.ASKED.is_set", return_value=False), \
                patch.object(listener, "tidy_round") as round_, patch("agent_matrix.aisources.start") as index:
            listener.timers()
        round_.assert_called_once()
        index.assert_not_called()


class PageAndSettings(Base):
    def test_settings_show_and_save_the_time_and_tidy_now_starts_a_round(self):
        from agent_matrix import app
        import http.client
        import threading
        server = app.make_server(self.root, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(path, body):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            conn.request("POST", path, json.dumps(body), {"Host": f"127.0.0.1:{server.server_address[1]}",
                                                          "X-Xinxiang-Token": server.token, "Content-Type": "application/json"})
            return json.loads(conn.getresponse().read())
        with patch("agent_matrix.aisources.start"):
            self.assertTrue(post("/api/settings", {"tidy_at": "21:00", "tidy_deep_day": 6})["ok"])
            self.assertEqual((tidytime.get(self.root)["time"], tidytime.get(self.root)["deep_day"]), ("21:00", 6))
            self.assertFalse(post("/api/settings", {"tidy_at": "9点"})["ok"])
            with patch("agent_matrix.aisources.start") as index:
                self.assertEqual(post("/api/aisources", {"key": "ai:claude", "off": False})["reply"], "已打开，正在读取")
            index.assert_called_once()   # switched on by the owner: read now, not in the evening
            with patch("agent_matrix.workenv.kick") as kick:
                got = post("/api/memory/tidy", {})
            self.assertTrue(got["ok"] and got["round"]["running"])
            self.assertTrue(tidytime.started(self.root)["manual"])
        with snap():
            view = app.memory_view(self.root, [])["memory"]
        self.assertEqual(view["round"]["time"], "21:00")
        self.assertEqual(view["round"]["last"], "", "never finished yet: no 「上次」")
        tidytime.finish(self.root)
        self.assertTrue(tidytime.view(self.root)["last"], "the time the round really ended")


if __name__ == "__main__":
    unittest.main()

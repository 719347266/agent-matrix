"""立即同步: one click reads every source now and hands what is new to the AI at once; a double click reads once."""
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from agent_matrix import chat_review, syncnow, worktime
from agent_matrix.models import Config
from agent_matrix.state import State

TZ = ZoneInfo("Asia/Shanghai")
NIGHT = datetime(2026, 11, 28, 23, 30, tzinfo=TZ)


class SyncNowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "state").mkdir()
        syncnow.ASKED.clear()

    def state(self):
        st = State(self.root / "state/state.db")
        self.addCleanup(st.close)
        return st

    def test_a_second_click_within_a_minute_reads_nothing_twice(self):
        self.assertTrue(syncnow.ask(self.root, NIGHT)["ok"])
        self.assertTrue(syncnow.ASKED.is_set(), "the listener takes it on its next loop")
        again = syncnow.ask(self.root, NIGHT + timedelta(seconds=20))
        self.assertFalse(again["ok"])
        self.assertEqual(again["wait"], 40)
        self.assertTrue(syncnow.ask(self.root, NIGHT + timedelta(seconds=61))["ok"])

    def test_after_hours_it_runs_because_the_owner_asked(self):
        worktime.choose(self.root, mode="work", days=[0, 1, 2, 3, 4, 5, 6], start="09:00", end="18:30")
        self.assertFalse(worktime.state(self.root, NIGHT)["on"])
        syncnow.ask(self.root, NIGHT)
        self.assertTrue(worktime.state(self.root, NIGHT + timedelta(minutes=1))["on"])

    def test_meetings_are_looked_for_now(self):
        st = self.state()
        st.set("meeting_watch:last_search", NIGHT.isoformat())
        syncnow.ask(self.root, NIGHT)
        self.assertFalse(self.state().get("meeting_watch:last_search"))

    def test_chat_lines_go_to_the_ai_at_once_while_it_is_asked(self):
        config = Config(owner_name="王小明", chat_review_every_minutes=60)
        st = self.state()
        st.db.execute("INSERT INTO chat_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                      ("m1", "c1", "产品群", "group", "u1", "李雷", "2026-11-28 23:20", "这版排期定一下", "[]", "群聊", "pending"))
        st.db.commit()
        noon = NIGHT.replace(hour=12)
        st.set("chat-review:last", noon.isoformat())   # a round just ran: the next by the pace is an hour away
        self.assertFalse(chat_review.check(config, st, noon)["run_model"], "an ordinary group line waits for the pace")
        syncnow.ask(self.root, noon)
        got = chat_review.check(config, self.state(), noon + timedelta(minutes=1))
        self.assertTrue(got["run_model"])
        self.assertIn("立即同步", got["why"])
        self.assertFalse(chat_review.check(config, self.state(), noon + timedelta(minutes=11))["run_model"], "only for a while")

    def test_the_page_sees_how_many_items_came_in(self):
        from agent_matrix import itemstore
        syncnow.ask(self.root, NIGHT)
        self.assertEqual(syncnow.view(self.root)["new"], 0)
        itemstore.create(self.root, {"标题": "新来的事"})
        self.assertEqual(syncnow.view(self.root)["new"], 1)


if __name__ == "__main__":
    unittest.main()

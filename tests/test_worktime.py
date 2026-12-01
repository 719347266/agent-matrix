"""运行时间: the owner chooses when 小清 works; the page says whether it runs now; after hours nothing is read and no
AI is woken (or, if so chosen, only urgent chats), and when the owner is using 小清 it runs whatever the hours."""
from datetime import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_matrix import worker, worktime
from agent_matrix.models import Config
from agent_matrix.timeutil import TZ

THU_10 = datetime(2026, 11, 26, 10, 0, tzinfo=TZ)     # a Thursday, at work
THU_08_45 = datetime(2026, 11, 26, 8, 45, tzinfo=TZ)  # 15 minutes before work (30 minutes' lead)
THU_23 = datetime(2026, 11, 26, 23, 0, tzinfo=TZ)
FRI_23 = datetime(2026, 11, 27, 23, 0, tzinfo=TZ)
SAT_10 = datetime(2026, 11, 28, 10, 0, tzinfo=TZ)


def tidied(root):
    """Thursday's round of sorting (tidytime) has run: after hours nothing more."""
    from agent_matrix import tidytime
    with mock.patch("agent_matrix.tidytime._now", return_value=THU_23):
        tidytime.start(root)
        tidytime.finish(root)


class Root:
    def __enter__(self):
        self.d = tempfile.TemporaryDirectory()
        root = Path(self.d.name)
        (root / "state").mkdir()
        return root

    def __exit__(self, *exc):
        self.d.cleanup()


class StateTests(unittest.TestCase):
    def test_until_chosen_it_runs_and_says_so(self):
        with Root() as root:
            st = worktime.state(root, THU_23)
            self.assertTrue(st["on"])
            self.assertEqual(st["text"], "运行中 · 没设上班时间")

    def test_work_hours_with_a_lead(self):
        with Root() as root:
            worktime.choose(root, mode="work", start="09:15", end="18:30", lead=30)
            self.assertEqual(worktime.state(root, THU_10)["text"], "运行中 · 18:30 下班")
            self.assertTrue(worktime.running(root, THU_08_45), "30 minutes early: the night's messages are caught up on")
            night = worktime.state(root, THU_23)
            self.assertFalse(night["on"])
            self.assertEqual(night["text"], "已停 · 明天 08:45 开始")
            self.assertEqual(worktime.state(root, FRI_23)["text"], "已停 · 周一 08:45 开始", "the weekend is off")
            self.assertFalse(worktime.running(root, SAT_10))

    def test_the_owner_using_it_keeps_it_running(self):
        with Root() as root:
            worktime.choose(root, mode="work")
            worktime.touch(root, THU_23)
            self.assertEqual(worktime.state(root, THU_23.replace(minute=20))["text"], "运行中 · 你在用")
            self.assertFalse(worktime.running(root, THU_23.replace(hour=23, minute=59)), "half an hour later it stops again")

    def test_urgent_only_after_hours(self):
        with Root() as root:
            worktime.choose(root, mode="urgent")
            st = worktime.state(root, THU_23)
            self.assertFalse(st["on"])
            self.assertTrue(worktime.urgent_only(root, THU_23))
            self.assertEqual(st["text"], "下班 · 只盯急事")
            self.assertIn("08:30 正常开始", st["detail"])
            self.assertEqual((st["why"], st["when"]), ("after_hours", "明天 08:30"), "the page says when it starts again")

    def test_choices_are_checked(self):
        with Root() as root:
            with self.assertRaises(ValueError):
                worktime.choose(root, mode="sometimes")
            with self.assertRaises(ValueError):
                worktime.choose(root, start="18:00", end="09:00")
            with self.assertRaises(ValueError):
                worktime.choose(root, days=[])
            self.assertEqual(worktime.choose(root, days=[0, 2, 4])["days"], [0, 2, 4])


class AfterHoursTests(unittest.TestCase):
    def test_no_ai_work_after_hours(self):
        with Root() as root:
            worktime.choose(root, mode="work")
            tidied(root)
            with mock.patch("agent_matrix.worktime._now", return_value=THU_23), mock.patch("agent_matrix.tidytime._now", return_value=THU_23), \
                    mock.patch("agent_matrix.drive.next_job") as taken:
                out = worker.run_loop(root, Config())
            taken.assert_not_called()
            self.assertIn("已停", out["paused"])

    def test_after_hours_only_the_days_round_of_sorting_runs(self):
        from agent_matrix import drive
        with Root() as root:
            worktime.choose(root, mode="work")
            with mock.patch("agent_matrix.worktime._now", return_value=THU_23), mock.patch("agent_matrix.tidytime._now", return_value=THU_23), \
                    mock.patch("agent_matrix.drive.local_kinds", return_value=["item", "chat", "learn", "tidy", "people", "catalog"]), \
                    mock.patch("agent_matrix.drive.next_job", return_value=None) as taken:
                worker.run_loop(root, Config())
            self.assertEqual(sorted(taken.call_args.kwargs["kinds"]), ["catalog", "learn", "people", "tidy"], "no items, no chats: the round only")
            with mock.patch("agent_matrix.worktime._now", return_value=THU_23), mock.patch("agent_matrix.tidytime._now", return_value=THU_23), \
                    mock.patch("agent_matrix.drive.kinds_for", return_value=["item", "chat", "tidy"]), \
                    mock.patch("agent_matrix.drive.has_items_for", return_value=True) as items, \
                    mock.patch("agent_matrix.tidy.due", return_value={"verdicts": 1}):
                self.assertEqual(drive.work_for(root, Config(), "Cindy"), "tidy")
                items.assert_not_called()

    def test_another_ai_gets_no_work_after_hours_and_only_chats_if_urgent(self):
        from agent_matrix import drive
        with Root() as root:
            worktime.choose(root, mode="work")
            tidied(root)
            with mock.patch("agent_matrix.worktime._now", return_value=THU_23), mock.patch("agent_matrix.tidytime._now", return_value=THU_23):
                self.assertIsNone(drive.next_job(root, Config(), "Cindy"))
                self.assertIsNone(drive.work_for(root, Config(), "Cindy"))
            worktime.choose(root, mode="urgent")
            with mock.patch("agent_matrix.worktime._now", return_value=THU_23), mock.patch("agent_matrix.tidytime._now", return_value=THU_23), \
                    mock.patch("agent_matrix.drive.kinds_for", return_value=["item", "chat", "meeting"]), \
                    mock.patch("agent_matrix.drive.has_items_for", return_value=True) as items, \
                    mock.patch("agent_matrix.drive.has_sorting_for", return_value="chat"):
                self.assertEqual(drive.work_for(root, Config(), "Cindy"), "chat")
                items.assert_not_called()   # items wait for the morning: only chats at night


if __name__ == "__main__":
    unittest.main()


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()

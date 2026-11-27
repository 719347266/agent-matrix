from datetime import date
from hashlib import sha256
import unittest
from unittest.mock import patch

from agent_matrix.meeting_review import Action, Review, SchedulePoint, action_background, repair_review, validate_review
from agent_matrix.models import MatrixError
from agent_matrix.task_calendar import appointments, item_dates


class TaskCalendarTests(unittest.TestCase):
    def test_milestones_use_meeting_day_and_require_an_exact_date_quote(self):
        source = "00:08 同事：我来出方案，比如下周一碰一下。"
        point = SchedulePoint(kind="建议时间", date_phrase="下周一", day=date(2026,11,30),
                              text="建议两组碰头", quote="比如下周一碰一下", reference=source, timestamp="00:08")
        action = Action(title="出方案", text="先出初稿", quote="我来出方案", reference=source, timestamp="00:08",
                        commitment_phrase="我来", confidence=1, schedule=[point])
        meta = {"meeting_id":"m1", "start_time":"2026-11-27 10:00"}
        review = Review(meeting_id="m1",transcript_sha256=sha256(source.encode()).hexdigest(),actions=[action])
        validate_review(review,source,meta)
        points = item_dates({"extra":action_background(action)})
        self.assertEqual([(p["day"],p["kind"],p["text"]) for p in points],[("2026-11-30","建议时间","建议两组碰头")])
        action.schedule.append(point.model_copy(update={"day": date(2026,11,29)}))
        with self.assertRaises(MatrixError): validate_review(review,source,meta)
        fixed, notes = repair_review(review,source,meta)
        self.assertTrue(notes)
        self.assertEqual(fixed.actions[0].schedule,[point])
        self.assertIsNone(action.due_date)

    def test_current_due_wins_and_incidental_dates_do_not_schedule_anything(self):
        extra = ("11-27 并入（会议「评审」）：评审材料\n要做什么：拿到评审会讨论\n"
                 "会上约定的日期：2026-11-30\n阶段交付（2026-11-27）：小张出初稿\n"
                 "原话 [00:10] 也许 2026-12-03 有新材料")
        entries = item_dates({"due":"2026-12-02", "next":"交付材料","extra":extra})
        self.assertEqual([(p["day"],p["kind"]) for p in entries],[("2026-11-27","阶段交付"),("2026-12-02","截止")])
        self.assertEqual(entries[0]["source"], "会议「评审」")
        self.assertEqual(item_dates({"extra":extra})[-1]["text"], "拿到评审会讨论")
        self.assertFalse(item_dates({"created":"2026-11-27","extra":"11月30日也许再看看"}))

    def test_local_agenda_handles_timezone_and_exclusive_end_for_all_day_events(self):
        events=[{"event_id":"1","summary":"跨日会议","start_time":{"datetime":"2026-11-27T15:00:00Z"},
                 "end_time":{"datetime":"2026-11-27T17:00:00Z"}},
                {"event_id":"2","summary":"全天","start_time":{"date":"2026-11-27"},"end_time":{"date":"2026-11-28"}}]
        with patch("agent_matrix.proactive._agenda", return_value=events + [events[0]]):
            rows=appointments("test")
        self.assertEqual([(r["from"],r["last"]) for r in rows],[("","2026-11-27"),("23:00","2026-11-28")])

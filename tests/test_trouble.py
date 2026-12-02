"""异常 is only what stays broken until the owner acts. A check that worked (a meeting line left out because its words are
not in the recording, a commitment taken as someone else's) is a record where it happened, said once; a real failure says
what it stops and where to fix it."""
from pathlib import Path
import tempfile
import unittest

from agent_matrix import activity, inbox, thread
from agent_matrix.meeting_review import dropped_record

META = {"topic": "AI项目例会", "start_time": "2026-12-02T10:00:00+08:00"}
DROPPED = ["去掉结论「广州线下实习生由麦鹏辉负责」（AI 引的原话：「那就是小麦管你广州的俩」）：录音里没有一样的原话"]
OTHERS = ["「尝试AI批量生成运营内容」负责人对不上（麦鹏辉），当作别人的事，不列给你"]


class Trouble(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_meeting_check_that_worked_is_said_in_its_items_conversation_not_as_a_failure(self):
        dropped_record(self.root, "m1", META, DROPPED, ["recA", "recA", "recB"], others=OTHERS)
        for rid in ("recA", "recB"):
            said = thread.history(self.root, [rid])[rid]["messages"]
            self.assertEqual(len(said), 1, "once per item")
            self.assertEqual((said[0]["from"], said[0]["kind"]), ("system", "say"))
            self.assertIn("会议「AI项目例会」（2026-12-02 10:00）整理时", said[0]["text"])
            self.assertIn("去掉结论「广州线下实习生由麦鹏辉负责」（AI 引的原话：「那就是小麦管你广州的俩」）", said[0]["text"])
            self.assertIn("当成了别人的事", said[0]["text"])
        self.assertEqual(inbox.messages(self.root), [], "said in the items: not again as a message")
        self.assertEqual(activity.failures(self.root), [], "nothing failed: not an 异常")

    def test_a_meeting_that_touched_no_item_says_it_once_as_a_system_message(self):
        dropped_record(self.root, "m1", META, DROPPED, [])
        dropped_record(self.root, "m1", META, DROPPED, [])
        import sqlite3
        with sqlite3.connect(self.root / "state/inbox.db") as con:
            rows = con.execute("SELECT kind, title, summary FROM messages").fetchall()
        self.assertEqual(len(rows), 1, "the same meeting: once")
        kind, title, summary = rows[0]
        self.assertEqual(kind, "system")
        self.assertFalse(title.startswith("⚠"), "not a warning")
        self.assertIn("广州线下实习生由麦鹏辉负责", title + summary)
        self.assertEqual(activity.failures(self.root), [])

    def test_a_real_failure_says_what_it_stops_and_where_to_fix_it(self):
        activity.log(self.root, "error", "写周报：没做成", detail="模型没有响应", status="failed", ref="recW")
        activity.log(self.root, "error", "会议逐字稿没拿到：周会", detail="飞书调用失败（no_permission）", status="failed", ref="meeting-transcript:9")
        got = {f["what"]: f for f in activity.failures(self.root)}
        self.assertEqual((got["写周报"]["fix"], got["写周报"]["impact"]), ("item:recW", "这件事没有往下做，30 分钟后自动再试"))
        self.assertEqual(got["写周报"]["title"], "写周报：没做成", "the words it was logged with, not 执行失败")
        meeting = got["会议逐字稿没拿到：周会"]
        self.assertEqual((meeting["fix"], meeting["ref"]), ("tab:tool", "meeting-transcript:9"))
        self.assertIn("提不出来", meeting["impact"])
        self.assertEqual(meeting["why"], "飞书调用失败（no_permission）", "the reason as it was")


if __name__ == "__main__":
    unittest.main()

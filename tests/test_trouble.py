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

    def test_what_mends_by_itself_does_not_disturb_the_owner(self):
        activity.log(self.root, "error", "后台定时任务出错：docmentions", detail="FeishuError 3380002 doc not readable", status="failed", ref="job:docmentions")
        self.assertEqual(activity.troubles(self.root), [], "failed once, not tried again yet: not shown")
        activity.log(self.root, "error", "后台定时任务出错：docmentions", detail="FeishuError 3380002 doc not readable", status="failed", ref="job:docmentions")
        [x] = activity.troubles(self.root)
        self.assertEqual(x["plain"], "读取文档里 @ 你的提醒失败", "said as what it is to the owner")
        self.assertEqual(x["title"], "后台定时任务出错：docmentions", "the name it was logged with stays, for 详情")
        self.assertEqual(x["count"], 2, "the same failure again is one line in the log, counted twice")
        self.assertIn("3380002", x["log"][-1])
        self.assertTrue(x["code"] and all(Path(f).is_file() for f in x["code"]) and x["code"][0].endswith("docmentions.py"),
                        "where in this program, for the AI asked to look into it")
        activity.log(self.root, "detect", "后台定时任务出错：docmentions", status="ok")   # worked again
        self.assertEqual(activity.troubles(self.root), [])
        for _ in range(2):   # and failed again since: the folded line moves on, after the success
            activity.log(self.root, "error", "后台定时任务出错：docmentions", detail="FeishuError 3380002 doc not readable", status="failed", ref="job:docmentions")
        self.assertEqual(len(activity.troubles(self.root)), 1)

    def test_what_only_the_owner_can_mend_shows_at_once_and_one_cause_is_one_entry(self):
        for step in ("代做 check 出错", "回复处理（poll）出错", "后台定时任务出错：snapshot"):
            activity.log(self.root, "error", step, detail="飞书机器人授权不可用。", status="failed")
        [x] = activity.troubles(self.root)
        self.assertEqual((x["plain"], x["fix"], x["count"]), ("飞书授权失效，需要重新授权", "tab:tool", 3))
        self.assertTrue(x["owner"])
        self.assertNotIn("出错", x["plain"])
        activity.log(self.root, "error", "会议 prepare 出错", detail="飞书调用失败（no_permission）", status="failed")
        self.assertIn("整理会议失败", [t["plain"] for t in activity.troubles(self.root)], "no permission: only the owner can give it")

    def test_plain_titles_have_no_inner_names(self):
        for logged, plain in [("后台定时任务出错：chats", "读取飞书聊天失败"), ("代做 check 出错", "检查要提前准备的事项失败"),
                              ("聊天 validate 出错", "整理聊天里的待办失败"), ("回复处理（poll）出错", "读取你的回复失败"),
                              ("会议待办入表没成功", "会议待办没写进表格"), ("提取聊天待办：没做成", "「提取聊天待办」这一步没做完")]:
            self.assertEqual(activity.plain_title(logged), plain)


if __name__ == "__main__":
    unittest.main()

"""The owner is not asked to confirm housekeeping: what waited before is made once; notices whose trouble is over go away."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from agent_matrix import db as database, inbox, library, memory, tidy
from agent_matrix.timeutil import TZ


class QuietOnce(unittest.TestCase):
    def test_what_waited_before_is_made_once_and_a_rewrite_still_waits(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            memory.set_profile(root, "## 在做的事\n会员体系")
            secs = library.get(root, library.GENERAL)["sections"]
            _, s1, rewrite = library.check_draft(root, {"mode": "revise", "name": library.GENERAL, "old_text": secs[1][1], "body": "## 新写法\nx", "why": "w"})
            _, s2, add = library.check_draft(root, {"mode": "append", "name": library.GENERAL, "body": "## 先给两版\nx", "why": "w"})
            tidy._save(root, [("memory", s1, "w", rewrite), ("memory", s2, "w", add),
                              ("profile", "x", "w", {"old": "## 在做的事\n会员体系", "new": "## 在做的事\n会员体系，下一步年卡"})])
            self.assertEqual(len(tidy.updates(root)), 3)
            tidy.quiet_once(root)
            [left] = tidy.updates(root)
            self.assertEqual(left["data"]["mode"], "revise")
            self.assertIn("下一步年卡", memory.profile(root)["text"])
            self.assertIn("先给两版", [t for t, _ in library.get(root, library.GENERAL)["sections"]])
            self.assertEqual(len(tidy.recent(root)), 2)
            tidy._save(root, [("memory", s2 + "（又一条）", "w", {**add, "body": "## 再一条\ny"})])
            tidy.quiet_once(root)
            self.assertEqual(len(tidy.updates(root)), 2, "only once")


class Notices(unittest.TestCase):
    def test_a_notice_goes_away_when_its_trouble_is_over_and_the_owner_can_put_one_away(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            now = datetime.now(TZ) + timedelta(minutes=10)   # the notices are written now; the checks run again after
            inbox.add(root, "cindy-stalled-202611260906", "⚠ AI 员工已经 269 分钟没检查会议和事项了。", kind="system")
            inbox.add(root, "meeting-no-permission-a", "会议妙记看不了】需求对齐会\n妙记属于别人\n[打开会议](https://x.test/open?meetingId=111)")
            inbox.add(root, "meeting-no-permission-b", "会议妙记看不了】周会\n妙记属于别人\n[打开会议](https://x.test/open?meetingId=333)")
            db = sqlite3.connect(root / "state/state.db")
            db.execute("CREATE TABLE meeting_queue (meeting_id TEXT, metadata TEXT, status TEXT)")
            db.executemany("INSERT INTO meeting_queue VALUES (?,?,?)", [
                ("111", json.dumps({"topic": "11-25 | 需求对齐会", "start_time": "2026-11-25 13:01"}), "attention_sent"),
                ("222", json.dumps({"topic": "11-25 | 需求对齐会", "start_time": "2026-11-25 13:20"}), "done"),
                ("333", json.dumps({"topic": "周会", "start_time": "2026-11-25 10:00"}), "attention_sent")])
            db.commit(); db.close()
            a = sqlite3.connect(root / "state/activity.db")
            a.execute("CREATE TABLE beats (component TEXT PRIMARY KEY, at TEXT, summary TEXT)")
            a.execute("INSERT INTO beats VALUES ('会议检查', ?, '')", ((now - timedelta(minutes=3)).isoformat(),))
            a.commit(); a.close()
            self.assertEqual(inbox.settle(root, now), 2, "the AI checks again; the same meeting was read from another recording")
            left = [m["title"] for m in inbox.messages(root)]
            self.assertEqual(len(left), 1); self.assertIn("周会", left[0])
            self.assertTrue(inbox.dismiss(root, inbox.messages(root)[0]["id"]))
            self.assertEqual(inbox.messages(root), [])


if __name__ == "__main__":
    unittest.main()

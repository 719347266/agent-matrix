"""新手引导的「读到了 N 条最近消息」：数据来自本机真实记录，没读过就是 0，不伪造。"""
from contextlib import closing
from datetime import datetime, timedelta
import tempfile
import unittest
from pathlib import Path

from agent_matrix import readstats
from agent_matrix.state import State
from agent_matrix.timeutil import TZ

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=TZ)


def put(st, mid, sent):
    st.db.execute("INSERT INTO chat_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                  (mid, "c", "群", "group", "s", "某人", sent, "t", "[]", "", "pending"))


class Stats(unittest.TestCase):
    def test_counts_per_source_in_the_window_with_real_times(self):
        with tempfile.TemporaryDirectory() as d, closing(State(Path(d) / "state/state.db")) as st:
            root = Path(d)
            ms = lambda dt: str(int(dt.timestamp() * 1000))
            put(st, "om_1", ms(NOW - timedelta(hours=1)))
            put(st, "om_2", ms(NOW - timedelta(hours=3)))
            put(st, "om_old", ms(NOW - timedelta(hours=40)))
            put(st, "wechat:aa", (NOW - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M"))
            put(st, "mail:bb", (NOW - timedelta(minutes=5)).isoformat())
            st.set("chats:last-poll", (NOW - timedelta(minutes=2)).isoformat())
            st.set("mail:status", {"a@example.com": {"ok": True, "at": (NOW - timedelta(minutes=4)).strftime("%m-%d %H:%M")}})
            snap = readstats.snapshot(root, 24, now=NOW)
        by = {r["kind"]: r for r in snap["sources"]}
        self.assertEqual((by["feishu"]["count"], by["wechat"]["count"], by["mail"]["count"]), (2, 1, 1))
        self.assertEqual(snap["total"], 4)
        self.assertTrue(by["feishu"]["last_read_at"].startswith("2026-11-30T11:58"))
        self.assertTrue(by["feishu"]["latest_message_at"].startswith("2026-11-30T11:00"))
        self.assertIsNone(by["wechat"]["last_read_at"], "nothing recorded: no invented time")
        self.assertNotIn("slack", by)

    def test_nothing_read_is_zero_not_made_up(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(readstats.snapshot(Path(d), 24, now=NOW), {"hours": 24, "at": NOW.isoformat(timespec="seconds"), "sources": [], "total": 0})

    def test_source_of(self):
        for mid, kind in [("wechat:x", "wechat"), ("wecom:x", "wecom"), ("dingtalk:x", "dingtalk"), ("mail:x", "mail"),
                          ("om_abc", "feishu"), ("123:45", "telegram"), ("https://x.slack.com/archives/C1/p1", "slack")]:
            self.assertEqual(readstats.source_of(mid), kind)


if __name__ == "__main__":
    unittest.main()

from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent_matrix import drive, inbox
from agent_matrix.feishu import FeishuError
from agent_matrix.models import Config
from agent_matrix.sources import chats
from agent_matrix.state import State
from agent_matrix.timeutil import TZ


class ChatPolling(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = State(self.root / "state" / "state.db")
        self.addCleanup(self.state.close)
        self.now = datetime(2026, 11, 23, 10, tzinfo=TZ)
        self.client = Mock(root=self.root)
        self.rows = [{"chat_id": str(i), "chat_mode": "p2p"} for i in range(8)]
        self.activity = []
        self.history = []

        def reply(args):
            if args[1] == "+chat-list":
                return {"chats": self.rows}
            if args[1] == "+messages-search":
                return {"has_more": False, "messages": [{"chat_id": c} for c in self.activity]}
            self.history.append(args)
            return {"messages": [], "has_more": False}

        self.client._exec.side_effect = reply

    def poll(self, minutes=0):
        return chats.poll(Config(), self.client, self.state, self.now + timedelta(minutes=minutes))

    def test_an_old_read_position_with_microseconds_is_sent_in_whole_seconds(self):
        # Feishu's search rejects "…:43.379881+08:00" (99992402) and the whole round failed on one old chat.
        self.state.set("chats:cursor:3", "2026-11-17T12:27:43.379881+08:00")
        self.poll()
        starts = [a[a.index("--start") + 1] for a in (c.args[0] for c in self.client._exec.call_args_list) if "--start" in a]
        self.assertTrue(starts)
        self.assertTrue(all(len(x) == len("2026-11-17T12:27:43+08:00") for x in starts), starts)
        self.assertIn("2026-11-17T12:27:43+08:00", starts)

    def test_paused_collectors_and_idle_drivers_do_not_contact_feishu(self):
        from agent_matrix.listen import Listener
        config = Config(chat_watch_enabled=False, wechat_enabled=False, meeting_watch_enabled=True,
                        meeting_watch_started_at=self.now.isoformat())
        listener = Listener(self.root / "config.yaml")
        scheduled = []
        def due(name, seconds):
            scheduled.append((name, seconds))
            return name in {"chats", "slack"}
        with patch("agent_matrix.listen.load", return_value=config), patch.object(listener, "every", side_effect=due), patch.object(listener, "locked") as locked:
            listener.timers()
            locked.assert_not_called()
        self.assertNotIn("chats", dict(scheduled))
        self.assertNotIn("slack", dict(scheduled))
        self.assertEqual(dict(scheduled)["worker"], 600)
        self.state.set("listen:heartbeat", self.now.isoformat())
        with patch("agent_matrix.drive.now", return_value=self.now), patch("agent_matrix.workenv._check") as remote:
            self.assertFalse(drive._chat_due(self.root, config))
            self.assertEqual(drive._ready_meetings(self.root, config), [])
            remote.assert_not_called()

    def test_idle_active_and_restart(self):
        self.poll()
        self.assertEqual(self.client._exec.call_count, 2)
        self.poll(2)
        self.assertEqual(self.client._exec.call_count, 2)
        self.assertFalse(self.history)
        self.activity = ["3"]
        self.assertEqual(self.poll(30)["histories_read"], 1)
        self.assertEqual(self.history[0][3], "3")

    def test_custom_interval_and_force_bypass_stale_next_poll(self):
        # First poll sets chats:next-poll 30 minutes out
        self.poll()
        self.assertEqual(self.client._exec.call_count, 2)
        # Custom 1-minute interval overrides stale 30-min lockout at minute 2
        chats.poll(Config(), self.client, self.state, self.now + timedelta(minutes=2), every_seconds=60)
        self.assertEqual(self.client._exec.call_count, 4)
        # Force poll runs immediately even 10 seconds later
        chats.poll(Config(), self.client, self.state, self.now + timedelta(minutes=2, seconds=10), every_seconds=60, force=True)
        self.assertEqual(self.client._exec.call_count, 6)

    def test_busy_chats_rotate_and_keep_deferred_cursors(self):
        self.activity = [row["chat_id"] for row in self.rows]
        self.poll()
        self.assertEqual(len(self.history), 5)
        waiting = self.state.get("chats:cursor:7")
        self.poll(30)
        self.assertEqual(len(self.history), 10)
        self.assertIn(["--chat-id", "7", "--start", waiting], [args[2:6] for args in self.history[5:]])

    def test_failure_waits_even_after_restarting(self):
        self.client._exec.side_effect = FeishuError(429)
        with self.assertRaises(FeishuError):
            self.poll()
        self.poll(30)
        deferred = chats.poll(Config(), self.client, self.state, self.now + timedelta(minutes=31), force=True)
        self.assertIn("deferred_until", deferred)
        self.assertEqual(self.client._exec.call_count, 1)
        with self.assertRaises(FeishuError):
            self.poll(60)
        self.poll(120)
        self.assertEqual(self.client._exec.call_count, 2)

    def test_failed_batch_waits_and_alerts_once_across_new_leases(self):
        batch = "chat-20261123-0918"
        job = {"id": "chat-" + batch, "kind": "chat", "title": "提取聊天待办",
               "folder": str(self.root), "ref": {"source": str(self.root / batch)}, "lease_until": None}
        checked = {"run_model": True, "batch": {"batch_id": batch}}
        with patch("agent_matrix.workenv._check", return_value=(0, checked)):
            self.assertTrue(drive._chat_due(self.root))
            for attempt in range(2):
                current = dict(job, id=job["id"] + "-" + str(attempt), status="open", rounds=0)
                drive._save(self.root, current)
                drive.fail(self.root, current, "missing")
            self.assertFalse(drive._chat_due(self.root))
            with patch.object(drive, "now", return_value=drive.now() + timedelta(minutes=31)):
                self.assertTrue(drive._chat_due(self.root))
        self.assertEqual(len(inbox.messages(self.root)), 1)

    def test_chat_review_publish_merges_and_resolves_prerequisite_on_next_step(self):
        from agent_matrix import chat_review, itemlinks, itemstore
        from agent_matrix.feishu import Feishu
        cfg = Config(owner_name="王小明", item_store="device")
        client = Feishu(cfg, root=self.root)
        client.send_self = lambda text, key=None: {"message_id": "om_sim_1"}
        now = datetime(2026, 11, 28, 16, 46, tzinfo=TZ)
        rec148 = itemstore.create(self.root, {
            "标题": "给小周的邮箱开通 petpet 仓库访问权限",
            "类型": ["临时"], "状态": ["待确认"], "执行方": ["我"], "进度": "0/1 待确认",
            "来源": ["聊天"], "原话引用": "[微信 · 小周 2026-11-28 14:36 小周] someone@example.com 在拉一下看看",
        })
        n148 = int(itemstore.rows(self.root)[0]["编号"])
        msgs = [
            ("wechat:yh1620", "wxid_zhou", "微信 · 小周", "p2p", "小周", "小周", "2026-11-28 16:20",
             "UI跟一些底层逻辑，我这边都优化过了，你看一下，试一下有没有什么反馈", "[]", "找你的", "pending", None),
            ("wechat:ljh1", "wxid_lu", "微信 · 小陆", "p2p", "小陆", "小陆", "2026-11-28 16:34",
             "要开我发邀请码给你", "[]", "找你的", "pending", None),
            ("wechat:ljh2", "wxid_lu", "微信 · 小陆", "p2p", "小陆", "小陆", "2026-11-28 16:37",
             "邀请码一堆福利", "[]", "找你的", "pending", None),
        ]
        self.state.db.executemany("INSERT INTO chat_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", msgs)
        self.state.db.commit()
        prep = chat_review.prepare(cfg, self.state, self.root, now, force=True)
        review = chat_review.ChatReview(
            batch_id=prep["batch_id"],
            actions=[
                chat_review.ChatAction(
                    message_id="wechat:yh1620",
                    title="试用小周优化后的版本并反馈体验和问题",
                    quote="UI跟一些底层逻辑，我这边都优化过了，你看一下，试一下有没有什么反馈",
                    commitment_phrase="你看一下，试一下有没有什么反馈",
                    owner_name="王小明", executor="我", confidence=0.95, wechat_basis="对方交办", follows=n148,
                ),
            ],
            skipped=[chat_review.ChatSkip(message_id="wechat:ljh1", kind="无明确待办", why="对方在提供可选帮助"),
                     chat_review.ChatSkip(message_id="wechat:ljh2", kind="无明确待办", why="介绍福利")],
            resolved_items=[chat_review.ChatResolved(
                n=n148, message_id="wechat:yh1620",
                evidence="UI跟一些底层逻辑，我这边都优化过了，你看一下，试一下有没有什么反馈",
            )],
        )
        with patch.object(chat_review, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            res = chat_review.publish(cfg, client, self.state, review)
        self.assertTrue(res["ok"])
        self.assertEqual((res["created"], res["resolved"]), (1, 1))
        rows = {r["record_id"]: r for r in itemstore.rows(self.root)}
        self.assertEqual(rows[rec148]["状态"], ["完成"])
        new_yh = [rid for rid, r in rows.items() if "试用小周" in (r.get("标题") or "")][0]
        self.assertIn(rec148, itemlinks.upstream(self.root, new_yh))


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()

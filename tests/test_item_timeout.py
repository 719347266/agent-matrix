"""Exercise the real process watchdog, lease, queue and picker without a model or network."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import config, drive, inbox, itemwork, manual, prework, reply, thread, worker, xiaobo
from agent_matrix.engines import CodexRun
from agent_matrix.listen import Listener
from agent_matrix.models import Config
from agent_matrix.prework_store import WorkQueue
from agent_matrix.timeutil import TZ
from agent_matrix.workenv import project


class HungEngine(CodexRun):
    def argv(self):
        self.timeout = 0.05
        return [sys.executable, "-c", "import sys,time; sys.stdin.read(); time.sleep(60)"]


class ItemTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = Config(item_store="device", worker_enabled=False, prework_enabled=True, intake_mode="manual")
        config.save(self.root / "config.yaml", self.cfg)
        self.clock = datetime.now(TZ)
        self.enterContext(patch("agent_matrix.account_gate.allowed", return_value=True))
        self.enterContext(patch.object(itemwork, "now", side_effect=lambda: self.clock))
        self.enterContext(patch.object(itemwork, "_check", side_effect=self.check))
        self.enterContext(patch("agent_matrix.taskmodels.resolve", return_value=(HungEngine, self.cfg)))
        self.rid = manual.add(self.root, "虚构的超时测试", who="AI")["record_id"]
        with project(self.root, self.cfg, client=False) as (_, state):
            state.set("brief-v1:migration-stage", "v1_active")
        thread.set_setting(self.root, "task_execution_mode", "direct")

    def check(self, root, module):
        with project(root, self.cfg) as (client, state):
            return 0, prework.check(self.cfg, client, state, now=self.clock)

    def pick(self):
        return drive.next_job(self.root, self.cfg, "本机 GPT", builtin=True, kinds=["item"])

    def owner_reply(self, job, command):
        with project(self.root, self.cfg) as (client, state):
            result = reply.handle(self.cfg, client, state, f"{job['n']} {command}",
                                  source="test", message_ref=command)
            self.assertIn("✓", result)

    def tick(self, *, on):
        # New listener on each call: no scheduler state survives except the SQLite queue.
        listener = Listener(self.root / "config.yaml")
        with patch("agent_matrix.listen.account_allowed", return_value=True), \
             patch("agent_matrix.listen.datetime") as wall, \
             patch("agent_matrix.worktime.state", return_value={"on": on, "urgent": True, "text": ""}), \
             patch.object(listener, "every", side_effect=lambda name, _: name == "queue_wake"), \
             patch.object(listener, "wake_worker") as wake:
            wall.now.return_value = self.clock
            listener.timers()
            return wake.call_count

    def test_timeout_reclaimed_then_stops_and_notifies_once(self):
        ids = set()
        for attempt in range(1, 4):
            job = self.pick()
            self.assertIsNotNone(job)
            self.assertNotIn(job["id"], ids)
            ids.add(job["id"])
            outcome = worker.run_item_job(self.root, self.cfg, job)
            with project(self.root, self.cfg, client=False) as (_, state):
                queued = WorkQueue(state).get(self.rid, job["ref"]["version"])
            self.assertEqual((queued["attempts"], queued["claim_count"]), (attempt, attempt))
            self.assertIsNone(queued["lease_until"])
            self.assertFalse(drive.open_jobs(self.root))
            if attempt < 3:
                self.assertEqual(outcome["status"], "deferred")
                due = datetime.fromisoformat(queued["next_attempt_at"])
                self.assertEqual(due - self.clock, timedelta(minutes=2 ** attempt))
                self.clock = due - timedelta(microseconds=1)
                self.assertIsNone(self.pick())
                self.assertEqual(self.tick(on=True), 0)
                self.clock = due
                self.assertEqual(self.tick(on=False), 0)
                self.assertEqual(self.tick(on=True), 1)
            else:
                self.assertEqual((outcome["status"], queued["status"]), ("blocked", "blocked"))
                self.assertEqual(drive.get(self.root, job["id"])["status"], "blocked")
                self.assertIsNone(queued["next_attempt_at"])
        self.clock += timedelta(days=1)
        self.assertIsNone(self.pick())
        notices = [m for m in inbox.messages(self.root) if "没做成" in m["title"]]
        self.assertEqual(len(notices), 1)
        for words in ("超时", "继续"):
            self.assertIn(words, str(notices[0]))
            self.assertIn(words, thread.history(self.root)[self.rid]["messages"][-1]["text"])

        self.assertEqual(self.tick(on=True), 0)
        self.owner_reply(job, "继续")
        restarted = self.pick()
        self.assertIsNotNone(restarted)
        self.assertNotEqual(restarted["ref"]["version"], job["ref"]["version"])
        with project(self.root, self.cfg, client=False) as (_, state):
            self.assertEqual(WorkQueue(state).get(self.rid, restarted["ref"]["version"])["attempts"], 0)

    def test_cancel_during_backoff_cannot_restart_item(self):
        job = self.pick()
        worker.run_item_job(self.root, self.cfg, job)
        self.owner_reply(job, "不做")
        self.clock += timedelta(days=1)
        self.assertIsNone(self.pick())
        self.assertEqual(self.tick(on=True), 0)
        self.assertFalse(drive.open_jobs(self.root))
        self.assertFalse([m for m in inbox.messages(self.root) if "没做成" in m["title"]])

    def test_retry_limit_survives_a_notice_write_failure(self):
        job = self.pick()
        item = drive._item(self.root, self.cfg, job)
        for attempt in (1, 2):
            item.defer("模型超时", 0, retry_minutes=2)
            self.clock += timedelta(minutes=2 ** attempt)
            job = self.pick()
            item = drive._item(self.root, self.cfg, job)
        with patch.object(inbox, "add", side_effect=OSError("test inbox unavailable")):
            with self.assertRaises(OSError):
                item.defer("模型超时", 0, retry_minutes=2)
        with project(self.root, self.cfg, client=False) as (_, state):
            row = WorkQueue(state).get(self.rid, job["ref"]["version"])
            self.assertEqual((row["attempts"], row["status"]), (2, "running"))
        self.assertEqual(item.defer("模型超时", 0)["status"], "blocked")
        self.assertEqual(item.defer("模型超时", 0)["status"], "blocked")
        self.assertEqual(len([m for m in inbox.messages(self.root) if "没做成" in m["title"]]), 1)

    def test_retry_respects_the_approved_plan(self):
        thread.set_setting(self.root, "task_execution_mode", "confirm")
        _, snapshot = self.check(self.root, "agent_matrix.prework")
        version = snapshot["ready"][0]["input_version"]
        xiaobo.save(self.root, self.rid, version, {"tier": "先给你看"})
        self.assertIsNone(self.pick())
        xiaobo.approve(self.root, self.rid)
        job = self.pick()
        self.assertEqual(worker.run_item_job(self.root, self.cfg, job)["status"], "deferred")
        self.clock += timedelta(minutes=2)
        self.assertEqual(self.pick()["ref"], job["ref"])
        self.assertEqual(xiaobo.status(self.root, self.rid, version), "ok")

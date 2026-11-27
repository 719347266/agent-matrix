"""接哪些事, per source: an assigned Feishu task can be taken at once while chats wait for the owner's yes."""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import unittest.mock
from zoneinfo import ZoneInfo

from agent_matrix import thread
from agent_matrix.models import Config, intake
from agent_matrix.sources import feishu_tasks
from agent_matrix.state import State

OWNER = dict(owner_name="王小明", owner_open_id="ou_me", item_store="device")


class FakeGateway:
    def __init__(self, rows):
        self._rows = rows

    def rows(self):
        return list(self._rows)

    def create(self, fields, key, source):
        rid = f"rec{len(self._rows)}"
        self._rows.append({**fields, "record_id": rid, "去重键": key, "编号": len(self._rows) + 1})
        return {"record_id_list": [rid]}

    def update(self, row, patch, key, source):
        row.update(patch)


class IntakeChoiceTests(unittest.TestCase):
    def test_a_source_follows_its_own_choice_and_manual_stops_all(self):
        c = Config(**OWNER, intake_mode="accepted", intake_tasks="all")
        self.assertEqual((intake(c, "tasks"), intake(c, "chats"), intake(c, "meetings")), ("all", "accepted", "accepted"))
        c.intake_mode = "manual"
        self.assertEqual(intake(c, "tasks"), "manual")


class FeishuTaskIntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.rows = []
        patcher = unittest.mock.patch("agent_matrix.workflow.Gateway", lambda c, s: FakeGateway(self.rows))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = State(self.root / "state.db")
        self.addCleanup(self.state.close)
        task = {"guid": "g1", "summary": "看小组件文档", "url": "https://x/task/g1", "members": [{"id": "ou_me", "role": "assignee"}]}
        self.client = SimpleNamespace(root=self.root, _exec=lambda argv: [task] if "--complete=false" in argv else [])
        self.now = datetime(2026, 11, 27, 10, tzinfo=ZoneInfo("Asia/Shanghai"))

    def sync(self, **choice):
        feishu_tasks.sync(Config(**OWNER, **choice), self.client, self.state, self.now, notify=False)
        return self.rows[0]["状态"], thread.judgments(self.root).get(self.rows[0]["record_id"], {}).get("decision")

    def test_taken_at_once_even_when_chats_wait_for_a_yes(self):
        self.assertEqual(self.sync(intake_mode="accepted", intake_tasks="all"), (["未开始"], None))

    def test_answered_first_waits_for_the_owner(self):
        self.assertEqual(self.sync(intake_mode="all", intake_tasks="accepted"), (["待确认"], "ask"))

    def test_taken_and_handed_to_the_ai_to_judge_when_it_judges_new_items(self):
        thread.set_setting(self.root, "auto_assign", True)
        thread.set_setting(self.root, "work_style", {"start": "auto", "outline": "new", "review": "new"})
        self.assertEqual(self.sync(intake_mode="accepted", intake_tasks="all"), (["待确认"], None))
        from agent_matrix.itemwork import _pending_new
        self.assertEqual([i["title"] for i in _pending_new(self.rows, thread.judgments(self.root))], ["看小组件文档"])

    def test_waiting_lists_only_assigned_tasks_still_waiting_for_a_yes(self):
        rows = [{"record_id": "r1", "编号": 1, "来源": ["飞书任务"], "状态": ["待确认"]},
                {"record_id": "r2", "编号": 2, "来源": ["聊天"], "状态": ["待确认"]},
                {"record_id": "r3", "编号": 3, "来源": ["飞书任务"], "状态": ["未开始"]},
                {"record_id": "r4", "编号": 4, "来源": "Jira", "状态": "待确认"},
                {"record_id": "r5", "编号": 5, "来源": ["飞书任务"], "状态": ["待确认"]}]
        for rid in ("r1", "r2", "r3", "r4"):
            thread.judge(self.root, rid, "ask", "他人分配给你")
        self.assertEqual(feishu_tasks.waiting(self.root, rows), [(1, "r1"), (4, "r4")], "#5 has no ask: the AI judges it already")

    def test_switching_to_take_at_once_takes_what_was_waiting(self):
        from agent_matrix import app
        rows = [{"record_id": "r1", "编号": 1, "来源": ["飞书任务"], "状态": ["待确认"]},
                {"record_id": "r2", "编号": 2, "来源": ["聊天"], "状态": ["待确认"]}]
        for rid in ("r1", "r2"):
            thread.judge(self.root, rid, "ask", "他人分配给你")
        sent = []
        with unittest.mock.patch("agent_matrix.snapshot._snapshot", lambda root: {"rows": rows}):
            taken = app._take_waiting_tasks(self.root, Config(**OWNER), SimpleNamespace(submit=lambda b: sent.append(b["text"])))
        self.assertEqual(taken, [1])
        self.assertEqual(sorted(thread.judgments(self.root)), ["r2"], "the chat line still waits for a yes")
        self.assertEqual(sent, ["1 我来"], "nobody judges new items: it becomes the owner's own")


if __name__ == "__main__":
    unittest.main()

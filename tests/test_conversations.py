"""对话中心：小清对话 + 事项 AI 会话合并成一份，带项目、发起人、关联事项、状态。"""
from pathlib import Path
import tempfile
import unittest

from agent_matrix.app import _conversations


class ConversationIndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "state").mkdir()

    def test_item_sessions_are_tagged_with_project_initiator_and_item(self):
        items = [{"n": 90, "title": "迭代超级清单", "origin": {"kind": "会议", "group": "超级清单"}}]
        running = [{"n": 90, "job": "j90", "driver": "Cindy", "engine": "cindy", "status": "open", "can_open": True}]
        out = _conversations(self.root, items, running, [])
        item = next(c for c in out if c["kind"] == "item")
        self.assertEqual(item["n"], 90)
        self.assertEqual(item["title"], "迭代超级清单")
        self.assertEqual(item["project"], "超级清单")
        self.assertEqual(item["initiator"], "会上提出")
        self.assertEqual(item["items"], [90])
        self.assertEqual(item["status"], "回复中")
        self.assertTrue(item["can_open"])

    def test_a_finished_session_and_dedup(self):
        items = [{"n": 52, "title": "发招聘 JD", "origin": {"kind": "手动"}}]
        running = []
        external = [{"n": 52, "native_job": "local:52", "local": True, "driver": "本机 GPT", "status": "done"},
                    {"n": 52, "native_job": "local:52", "local": True, "driver": "本机 GPT", "status": "done"}]
        out = [c for c in _conversations(self.root, items, running, external) if c["kind"] == "item"]
        self.assertEqual(len(out), 1, "the same session is listed once")
        self.assertEqual(out[0]["status"], "已结束")
        self.assertEqual(out[0]["initiator"], "你新建的")


if __name__ == "__main__":
    unittest.main()

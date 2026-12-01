"""The owner's project folder for an item is looked at before and after each run (what changed there is said on the
item); what the owner's other AIs keep that bears on the item is found and handed over; the owner's project root (where
their CLAUDE.md lives) is a candidate folder for the project."""
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from agent_matrix import ownerdir, thread


class OwnerFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.project = self.home / "Documents/Angles"
        (self.project / ".cursor/rules").mkdir(parents=True)
        (self.project / "CLAUDE.md").write_text("需求文档照团队规范写", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("先查需求池", encoding="utf-8")
        (self.project / ".cursor/rules/docs.mdc").write_text("标题用「观己｜模块｜主题｜需求」", encoding="utf-8")
        (self.project / ".env").write_text("SECRET=1", encoding="utf-8")
        (self.project / "requirements").mkdir()
        (self.project / "requirements/widget.md").write_text("小组件调研", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_what_the_owners_other_ais_keep_about_the_item_is_handed_over(self):
        from agent_matrix import aisources
        self.assertEqual(ownerdir.words_for("撰写桌面小组件需求文档", "需求文档", "观己 App"), ["桌面小组件需求文档", "桌面小组件", "需求文档", "观己"])
        hit = {"tool": "ai:cindy", "tool_name": "Cindy", "type": "memory", "path": "/m/feedback_widget.md", "title": "小组件按苹果规范",
               "text": "尺寸、点击区域、刷新频率都按苹果规范写", "mtime": 0}
        with mock.patch.object(aisources, "search", lambda root, words, **k: [hit] if "桌面小组件" in words else []):
            text = ownerdir.related(self.home, "撰写桌面小组件需求文档", project="观己 App")
        self.assertIn("【Cindy · 记忆】《小组件按苹果规范》 `/m/feedback_widget.md`", text)
        self.assertIn("> 尺寸、点击区域、刷新频率都按苹果规范写", text)
        with mock.patch.object(aisources, "search", lambda *a, **k: []):
            self.assertEqual(ownerdir.related(self.home, "撰写周报"), "")

    def test_the_project_root_where_the_owner_keeps_claude_md_is_a_candidate_folder(self):
        from agent_matrix import project_locations
        repo = self.project / "reports/review"
        repo.mkdir(parents=True)
        with mock.patch.object(Path, "home", lambda: self.home):
            self.assertEqual(project_locations._rule_parents([str(repo)]), [str(self.project.resolve())])

    def test_a_change_in_the_owners_folder_during_a_run_is_seen(self):
        before = ownerdir.snapshot(self.project)
        self.assertEqual(ownerdir.changed(before, self.project), [])
        (self.project / "requirements/widget.md").write_text("被改了", encoding="utf-8")
        (self.project / "new.md").write_text("新建", encoding="utf-8")
        self.assertEqual(ownerdir.changed(before, self.project), ["new.md", "requirements/widget.md"])

    def test_the_item_is_told_when_its_run_touched_the_owners_folder(self):
        from agent_matrix import worker
        root = self.home / "data"
        (root / "state").mkdir(parents=True)
        before = ownerdir.snapshot(self.project)
        self.assertEqual(worker.owner_folder_untouched(root, "rec1", self.project, before), [])
        (self.project / "AGENTS.md").write_text("AI 改了", encoding="utf-8")
        worker.owner_folder_untouched(root, "rec1", self.project, before)
        said = thread.history(root, ["rec1"])["rec1"]["messages"]
        self.assertTrue(any("你的项目文件夹" in m["text"] and "AGENTS.md" in m["text"] for m in said), said)


if __name__ == "__main__":
    unittest.main()

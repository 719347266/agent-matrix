"""The owner's project folder for an item is looked at before and after each run (what changed there is said on the
item); what the owner's other AIs keep that bears on the item is found and handed over; the owner's project root (where
their CLAUDE.md lives) is a candidate folder for the project."""
import json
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
        self.assertEqual(worker.folder_changes(root, "rec1", self.project, before), [])
        (self.project / "AGENTS.md").write_text("AI 改了", encoding="utf-8")
        worker.folder_changes(root, "rec1", self.project, before)
        said = thread.history(root, ["rec1"])["rec1"]["messages"]
        self.assertTrue(any("这一轮在项目文件夹" in m["text"] and "AGENTS.md" in m["text"] for m in said), said)


class NativeWork(unittest.TestCase):
    """An item's work runs in the owner's own folder with their own setup; the item's files stay in its own folder."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.root = self.home / "data"
        (self.root / "state").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_folder_is_the_projects_own_or_a_fixed_one_never_one_per_item(self):
        from agent_matrix import projects
        bound = self.home / "Documents/纸月"
        bound.mkdir(parents=True)
        with mock.patch.object(Path, "home", lambda: self.home), \
                mock.patch.object(projects, "project_for_item", lambda r, rid, rows=(): {"r1": {"id": 1, "name": "纸月 App"}, "r2": {"id": 2, "name": "晴川/官网"}}.get(rid)), \
                mock.patch.object(projects, "folder_of", lambda r, pid: str(bound) if pid == 1 else ""):
            self.assertEqual(ownerdir.work_folder(self.root, "r1"), bound)
            self.assertEqual(ownerdir.work_folder(self.root, "r2"), self.home / "Documents/超级清单/晴川 官网")
            self.assertTrue((self.home / "Documents/超级清单/晴川 官网").is_dir(), "made the first time, the same one every time")
            self.assertEqual(ownerdir.work_folder(self.root, "r3"), self.home / "Documents/超级清单/收件箱")
            ownerdir.set_work_root(self.root, str(self.home / "Work"))
            self.assertEqual(ownerdir.work_folder(self.root, "r3"), self.home / "Work/收件箱")
            with self.assertRaises(ValueError):
                ownerdir.set_work_root(self.root, str(self.home / ".agent-matrix/w1"))
            with self.assertRaises(ValueError):
                ownerdir.set_work_root(self.root, "relative/path")

    def test_codex_runs_in_the_owners_folder_with_their_own_setup(self):
        from agent_matrix.engines import CodexRun
        from agent_matrix.models import Config
        with mock.patch("agent_matrix.engines.codex_binary", lambda c: "codex-bin"), mock.patch.object(Path, "home", lambda: self.home):
            run = CodexRun(Config(), self.root / "item")
            self.assertIn("--ignore-user-config", run.argv(), "a job of its own: not the owner's config")
            run.cwd, run.native = self.home / "Documents/🐮项目", True
            argv = run.argv()
            env = run.env()
        self.assertNotIn("--ignore-user-config", argv)
        self.assertEqual(argv[argv.index("-C") + 1], str(self.home / "Documents/🐮项目"))
        self.assertEqual(argv[argv.index("--add-dir") + 1], str(self.root / "item"), "its own files: a folder it may write")
        self.assertEqual(argv[argv.index("-o") + 1], str(self.root / "item/.last.txt"))
        self.assertEqual(env["CODEX_HOME"], str(self.home / ".codex"), "the owner's own GPT folder: the session is in their history")
        self.assertEqual(run.folder, self.home / "Documents/🐮项目")

    def test_claude_runs_in_the_owners_folder_with_its_project_memory(self):
        from agent_matrix.engines import ClaudeRun
        from agent_matrix.models import Config
        with mock.patch("agent_matrix.engines.claude_binary", lambda c: "claude-bin"), \
                mock.patch("agent_matrix.engines.owner_claude_memory", lambda: "/home-memory"):
            run = ClaudeRun(Config(), self.root / "item")
            self.assertEqual(json.loads(run.argv()[run.argv().index("--settings") + 1])["autoMemoryDirectory"], "/home-memory")
            run.cwd, run.native = self.home / "proj", True
            argv = run.argv()
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertNotIn("autoMemoryDirectory", settings, "the project's own memory, by the folder it runs in")
        self.assertEqual(argv[argv.index("--add-dir") + 1], str(self.root / "item"))

    def test_the_ai_is_told_which_folder_is_which(self):
        from agent_matrix import drive
        with mock.patch.object(ownerdir, "work_folder", lambda r, rid: self.home / "proj"):
            text = drive.folders_note(self.root, "r1", self.root / "item")
        self.assertIn(f"当前目录是本人的文件夹 `{self.home / 'proj'}`", text)
        self.assertIn(f"这件事自己的文件夹是 `{self.root / 'item'}`（环境变量 XINXIANG_ITEM_DIR）", text)
        self.assertIn("不要写进本人的文件夹", text)


if __name__ == "__main__":
    unittest.main()

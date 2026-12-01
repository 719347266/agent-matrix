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
        with mock.patch("agent_matrix.engines.codex_binary", lambda c: "codex-bin"):
            run.thread = "01a23188-c3d6-77b1-b5e2-045ab04cb0de"   # a fix round goes on in the same conversation
            again = run.argv()
        self.assertEqual(again[1:4], ["exec", "resume", run.thread])
        self.assertNotIn("--add-dir", again, "`codex exec resume` refuses --add-dir: the round would end at once")
        self.assertNotIn("-C", again)
        self.assertIn(f'sandbox_workspace_write.writable_roots=[{json.dumps(str(self.root / "item"), ensure_ascii=False)}]', again,
                      "the item's own folder stays writable in the resumed round")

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


class UndoRound(unittest.TestCase):
    """撤销这一轮的改动 in a git folder: only what the run changed goes back; the owner's own uncommitted changes, files
    changed again since, never. Outside git only the list is said."""
    def setUp(self):
        import subprocess
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "data"
        (self.root / "state").mkdir(parents=True)
        self.repo = base / "纸月"
        self.folder = self.repo / "app"
        self.folder.mkdir(parents=True)
        self.git = lambda *a: subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@example.com", "-c", "user.name=t", *a],
                                             check=True, capture_output=True)
        self.git("init", "-q")
        for name in ("a.md", "b.md", "e.md", "f.md"):
            (self.folder / name).write_text(f"{name} 提交时\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        (self.folder / "b.md").write_text("本人还没提交的改动\n", encoding="utf-8")
        (self.folder / "c.md").write_text("本人新建、没提交\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_round(self):
        from agent_matrix import worker
        before, start = ownerdir.snapshot(self.folder), ownerdir.git_state(self.folder)
        self.assertEqual(start["dirty"], ["b.md", "c.md"])
        for name in ("a.md", "b.md", "f.md"):
            (self.folder / name).write_text("AI 改的\n", encoding="utf-8")
        (self.folder / "d.md").write_text("AI 新建\n", encoding="utf-8")
        (self.folder / "e.md").unlink()
        touched = worker.folder_changes(self.root, "recR1abcdef", self.folder, before, start)
        self.assertEqual(touched, ["a.md", "b.md", "d.md", "e.md", "f.md"])
        notice = thread.history(self.root, ["recR1abcdef"])["recR1abcdef"]["messages"][-1]
        return ownerdir.undo_link(notice.get("url"))

    def test_only_what_the_run_changed_goes_back(self):
        link = self.run_round()
        self.assertTrue(link and ownerdir.undoable(self.root, link["rid"], link["round"]))
        import os, time
        time.sleep(0.01)
        (self.folder / "f.md").write_text("本人后来又改了\n", encoding="utf-8")
        os.utime(self.folder / "f.md", ns=(time.time_ns(), time.time_ns()))
        said = ownerdir.undo_round(self.root, link["rid"], link["round"])
        self.assertEqual((self.folder / "a.md").read_text(encoding="utf-8"), "a.md 提交时\n")
        self.assertEqual((self.folder / "e.md").read_text(encoding="utf-8"), "e.md 提交时\n", "deleted by the run: back")
        self.assertFalse((self.folder / "d.md").exists(), "made by the run: removed")
        self.assertEqual((self.folder / "b.md").read_text(encoding="utf-8"), "AI 改的\n", "the owner had uncommitted changes: not touched")
        self.assertEqual((self.folder / "c.md").read_text(encoding="utf-8"), "本人新建、没提交\n")
        self.assertEqual((self.folder / "f.md").read_text(encoding="utf-8"), "本人后来又改了\n", "changed again since: not touched")
        self.assertIn("还原了 2 个", said)
        self.assertIn("删掉了这一轮新建的 1 个：d.md", said)
        self.assertIn("b.md（你本来就有没提交的改动）", said)
        self.assertIn("f.md（这一轮之后又改过）", said)
        self.assertEqual(thread.history(self.root, ["recR1abcdef"])["recR1abcdef"]["messages"][-1]["text"], said, "said in the conversation")
        self.assertFalse(ownerdir.undoable(self.root, link["rid"], link["round"]))
        self.assertEqual(ownerdir.undo_round(self.root, link["rid"], link["round"]), "这一轮的改动已经撤销过了。")

    def test_undo_uses_literal_git_paths(self):
        literal = self.folder / "[a].md"
        literal.write_bytes(b"original")
        self.git("add", "--", "app/[a].md")
        self.git("commit", "-qm", "add bracketed filename")
        other = self.folder / "a.md"
        other.write_bytes(b"owner's uncommitted work")
        before, start = ownerdir.snapshot(self.folder), ownerdir.git_state(self.folder)
        literal.write_bytes(b"changed in this round")
        after = ownerdir.snapshot(self.folder)
        key = ownerdir.keep_round(self.root, "rec1", self.folder, before, after, start, ["[a].md"])
        ownerdir.undo_round(self.root, "rec1", key)
        self.assertEqual(literal.read_bytes(), b"original")
        self.assertEqual(other.read_bytes(), b"owner's uncommitted work")

    def test_the_button_is_in_the_items_conversation_until_used(self):
        from agent_matrix import xiaobo_chat
        link = self.run_round()
        shown = [m for m in xiaobo_chat.with_thread(self.root, [], rid="recR1abcdef") if "改了这些文件" in (m.get("text") or "")]
        self.assertEqual(shown[-1]["undo"], link)
        ownerdir.undo_round(self.root, link["rid"], link["round"])
        shown = [m for m in xiaobo_chat.with_thread(self.root, [], rid="recR1abcdef") if "改了这些文件" in (m.get("text") or "")]
        self.assertIsNone(shown[-1]["undo"], "taken back: no button any more")

    def test_outside_git_only_the_list(self):
        from agent_matrix import worker
        plain = Path(self.tmp.name) / "plain"
        plain.mkdir()
        (plain / "x.md").write_text("原来的\n", encoding="utf-8")
        before, start = ownerdir.snapshot(plain), ownerdir.git_state(plain)
        self.assertIsNone(start)
        (plain / "x.md").write_text("AI 改的，长一点\n", encoding="utf-8")
        worker.folder_changes(self.root, "recR2abcdef", plain, before, start)
        notice = thread.history(self.root, ["recR2abcdef"])["recR2abcdef"]["messages"][-1]
        self.assertIn("x.md", notice["text"])
        self.assertIsNone(ownerdir.undo_link(notice.get("url")))


if __name__ == "__main__":
    unittest.main()

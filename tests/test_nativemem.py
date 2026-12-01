"""What the owner says about one project goes back into that project's own memory in the AIs they use there (Claude's
project memory in its own format, Cindy through a 「记到 memory:」 to her conversation in that folder); a habit of theirs
changes their memory template; something about one item stays on that item."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from agent_matrix import nativemem, thread


class Native(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.root = Path(self.tmp.name) / "data"
        (self.root / "state").mkdir(parents=True)
        self.project = self.home / "Documents/🐮纸月"
        self.project.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def cindy(self, rows):
        base = self.home / "Library/Application Support/Cindy"
        base.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(base / "cindy-x.db")
        con.execute("CREATE TABLE sessions (id TEXT, working_dir TEXT, project_dir TEXT, source TEXT, orca_role TEXT, hidden_at TEXT, "
                    "last_activity_at INTEGER, updated_at INTEGER)")
        con.executemany("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)", rows)
        con.commit()
        con.close()

    def test_claude_keeps_a_project_under_its_own_name_for_the_folder(self):
        self.assertEqual(nativemem.claude_slug("/Users/miles/Documents/🐮Angles"), "-Users-miles-Documents---Angles")
        self.assertEqual(nativemem.claude_slug("/a b/c_d"), "-a-b-c-d")

    def test_a_project_note_lands_in_claudes_project_memory_in_its_format(self):
        (nativemem.claude_project(self.project, self.home)).mkdir(parents=True)   # the owner used Claude in this folder
        got = nativemem.write_claude(self.project, title="小组件需求按苹果规范", rule="尺寸和刷新按苹果小组件规范写",
                                     why="本人说的", how="写小组件需求时", home=self.home)
        path = Path(got["path"])
        self.assertEqual(path.parent, nativemem.claude_project(self.project, self.home) / "memory")
        self.assertEqual(got["before"], "")
        self.assertIn("metadata:\n  type: feedback", got["after"])
        self.assertIn("**Why:** 本人说的\n**How to apply:** 写小组件需求时", got["after"])
        index = (path.parent / "MEMORY.md").read_text(encoding="utf-8")
        self.assertIn(f"]({path.name}) — 尺寸和刷新按苹果小组件规范写", index)
        again = nativemem.write_claude(self.project, title="小组件需求按苹果规范", rule="尺寸、刷新、隐私遮挡都按苹果规范写",
                                       home=self.home)
        self.assertEqual(again["before"], got["after"], "the same memory corrected, not a second one")
        self.assertEqual((path.parent / "MEMORY.md").read_text(encoding="utf-8").count(path.name), 1)

    def test_a_long_sentence_gets_a_short_file_name(self):
        got = nativemem.write_claude(self.project, title="需求文档：观己的小组件需求，每个尺寸的规格都附苹果官方文档链接作依据",
                                     rule="每个尺寸的规格都附苹果官方文档链接", home=self.home)
        self.assertLessEqual(len(Path(got["path"]).stem), len("feedback_") + 24)

    def test_cindy_is_told_in_her_conversation_in_that_folder(self):
        self.cindy([("s-old", str(self.project), None, "desktop", None, None, 1, 1),
                    ("s-new", str(self.project), None, "desktop", None, None, 5, 5),
                    ("s-sched", str(self.project), None, "scheduler", None, None, 9, 9),
                    ("s-worker", str(self.project), None, "desktop", "worker", None, 9, 9),
                    ("s-other", str(self.home), None, "desktop", None, None, 9, 9)])
        self.assertEqual(nativemem.cindy_session(self.project, self.home), "s-new", "her own last one there, not a schedule's or a worker's")
        done = nativemem.remember(self.root, self.project, title="t", rule="版本号写在标题里", why="本人说的", home=self.home, send=False)
        self.assertEqual(done, [{"ai": "Cindy", "session": "s-new", "message": "记到 memory: 版本号写在标题里（原因：本人说的）", "queued": None}])
        self.assertEqual(nativemem.remember(self.root, self.home / "nowhere", title="t", rule="x", home=self.home, send=False), [],
                         "a folder the owner never used an AI in: nothing to write to")

    def test_the_note_is_queued_for_the_bridge_to_that_conversation(self):
        self.assertEqual(nativemem.queue_cindy(self.root, "s-new", "记到 memory: 版本号写在标题里"), "queued")
        from agent_matrix import cindy_pickup
        with cindy_pickup.db_for(self.root) as con:
            rows = con.execute("SELECT session, message FROM pickup").fetchall()
        self.assertEqual(rows, [("s-new", "记到 memory: 版本号写在标题里")])
        self.assertTrue(cindy_pickup.signal_file(self.root).exists())
        with self.assertRaises(ValueError):
            nativemem.queue_cindy(self.root, "s-new", "随便一句话")


class Scoped(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_correction_lands_where_it_belongs(self):
        from agent_matrix import habits, memories, ownerdir
        written = []
        with mock.patch.object(ownerdir, "work_folder", lambda r, rid: Path("/p/纸月")), \
                mock.patch.object(nativemem, "remember", lambda root, folder, **k: written.append((str(folder), k["rule"], k["how"])) or
                                  [{"ai": "Claude", "path": "/h/.claude/projects/-p--/memory/feedback_x.md"}]):
            memories.learn(self.root, [{"mode": "template", "kind": "需求文档", "section": "标题", "with": "标题带 2.4 版本号",
                                        "why": "这个项目都这样", "scope": "project"}], "learn-1", record_id="rec1")
            memories.learn(self.root, [{"mode": "template", "kind": "需求文档", "section": "必有内容", "with": "这次先不画原型",
                                        "why": "这件事赶时间", "scope": "item"}], "learn-1", record_id="rec1")
        self.assertEqual(written, [("/p/纸月", "标题带 2.4 版本号", "在这个项目里写「需求文档」时照做")],
                         "the project's own memory (with when it applies), not the owner's habits")
        self.assertEqual(habits.kinds(self.root), [], "neither touched the owner's memory template")
        said = [m["text"] for m in thread.history(self.root, ["rec1"])["rec1"]["messages"]]
        self.assertTrue(any("记进了这个项目自己的记忆：Claude 的项目记忆" in t for t in said), said)
        self.assertTrue(any("只记在这件事上（不进记忆）：这次先不画原型" in t for t in said), said)


if __name__ == "__main__":
    unittest.main()

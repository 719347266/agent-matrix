"""What the owner says about one project goes back into that project's own memory in the AIs they use there (Claude's
project memory in its own format, Cindy through a 「记到 memory:」 to her conversation in that folder); a habit of theirs
changes their memory template; something about one item stays on that item."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

from agent_matrix import nativemem, thread


def cindy_data(test, home):
    if os.name == "nt":
        roaming = home / "AppData" / "Roaming"
        test.enterContext(mock.patch.dict(os.environ, APPDATA=str(roaming)))
        return roaming / "Cindy"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Cindy"
    return home / ".config" / "Cindy"


class Native(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.cindy_data = cindy_data(self, self.home)
        self.root = Path(self.tmp.name) / "data"
        (self.root / "state").mkdir(parents=True)
        self.project = self.home / "Documents/🐮纸月"
        self.project.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def cindy(self, rows):
        base = self.cindy_data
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
        with closing(cindy_pickup.db_for(self.root)) as con:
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
        project = self.root / "纸月"
        with mock.patch.object(ownerdir, "work_folder", lambda r, rid: project), \
                mock.patch.object(nativemem, "remember", lambda root, folder, **k: written.append((folder, k["rule"], k["how"])) or
                                  [{"ai": "Claude", "path": "/h/.claude/projects/-p--/memory/feedback_x.md"}]):
            memories.learn(self.root, [{"mode": "template", "kind": "需求文档", "section": "标题", "with": "标题带 2.4 版本号",
                                        "why": "这个项目都这样", "scope": "project"}], "learn-1", record_id="rec1")
            memories.learn(self.root, [{"mode": "template", "kind": "需求文档", "section": "必有内容", "with": "这次先不画原型",
                                        "why": "这件事赶时间", "scope": "item"}], "learn-1", record_id="rec1")
        self.assertEqual(written, [(project, "标题带 2.4 版本号", "在这个项目里写「需求文档」时照做")],
                         "the project's own memory (with when it applies), not the owner's habits")
        self.assertEqual(habits.kinds(self.root), [], "neither touched the owner's memory template")
        said = [m["text"] for m in thread.history(self.root, ["rec1"])["rec1"]["messages"]]
        self.assertTrue(any("记进了这个项目自己的记忆：Claude 的项目记忆" in t for t in said), said)
        self.assertTrue(any("只记在这件事上（不进记忆）：这次先不画原型" in t for t in said), said)


class CindyQueueAndPage(unittest.TestCase):
    """Notes for Cindy wait for the daily tidy-up and go, several in one message, only to an idle conversation; the
    memory page shows what each AI keeps for a project where it lives and changes it there."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.root = Path(self.tmp.name) / "data"
        (self.root / "state").mkdir(parents=True)
        self.project = self.home / "Documents/🐮纸月[2]"
        self.project.mkdir(parents=True)
        base = self.cindy_data = cindy_data(self, self.home)
        base.mkdir(parents=True)
        self.db = base / "cindy-x.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE sessions (id TEXT, working_dir TEXT, project_dir TEXT, source TEXT, orca_role TEXT, hidden_at TEXT, "
                    "last_activity_at INTEGER, updated_at INTEGER, active_turn_started_at INTEGER, last_turn_ended_at INTEGER, user_send_at INTEGER)")
        con.execute("INSERT INTO sessions VALUES ('s1', ?, NULL, 'desktop', NULL, NULL, 1000, 1000, 900, 1000, 800)", (str(self.project),))
        con.commit()
        con.close()

    def tearDown(self):
        self.tmp.cleanup()

    def set(self, **cols):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE sessions SET " + ",".join(f"{k}=?" for k in cols), tuple(cols.values()))
        con.commit()
        con.close()

    def pickup(self):
        from agent_matrix import cindy_pickup
        if not (self.root / "state/cindy-pickup.sqlite").exists():
            return []
        with closing(cindy_pickup.db_for(self.root)) as con:
            return con.execute("SELECT session, message FROM pickup").fetchall()

    def test_busy_is_a_running_turn_or_the_owner_just_now(self):
        quiet = 1000 / 1000 + nativemem.IDLE_MINUTES * 60 + 1
        self.assertTrue(nativemem.cindy_idle("s1", self.home, now=quiet))
        self.assertFalse(nativemem.cindy_idle("s1", self.home, now=1.5), "used a moment ago")
        self.set(active_turn_started_at=2000, last_turn_ended_at=1000)
        self.assertFalse(nativemem.cindy_idle("s1", self.home, now=10 ** 6), "a turn is running")
        self.assertFalse(nativemem.cindy_idle("nope", self.home, now=10 ** 6))

    def test_notes_wait_and_go_together_to_an_idle_conversation(self):
        with mock.patch.object(nativemem, "uses_claude", lambda *a, **k: False):
            done = nativemem.remember(self.root, self.project, title="t", rule="版本号写在标题里", why="本人说的", home=self.home)
            nativemem.remember(self.root, self.project, title="t", rule="验收逐条编号", home=self.home)
            nativemem.remember(self.root, self.project, title="t", rule="验收逐条编号", home=self.home)
        self.assertEqual(done[0]["queued"], "waiting")
        self.assertEqual(self.pickup(), [], "nothing goes at once")
        self.assertEqual(nativemem.pending_cindy(self.root, self.home)[0]["lines"], ["版本号写在标题里（原因：本人说的）", "验收逐条编号"])
        self.set(active_turn_started_at=5000, last_turn_ended_at=1000)
        report = nativemem.flush_cindy(self.root, self.home, now=10 ** 6)
        self.assertEqual(report[0]["waiting"], "对话正在用，等它空闲")
        self.assertEqual(self.pickup(), [])
        self.set(active_turn_started_at=900, last_turn_ended_at=1000)
        report = nativemem.flush_cindy(self.root, self.home, now=10 ** 6)
        self.assertEqual((report[0]["sent"], report[0]["count"]), ("queued", 2))
        self.assertEqual(self.pickup(), [("s1", "记到 memory:\n1. 版本号写在标题里（原因：本人说的）\n2. 验收逐条编号")])
        self.assertEqual(nativemem.pending_cindy(self.root, self.home), [])

    def test_the_tidy_up_flush_says_how_many_still_wait(self):
        from agent_matrix import cindy_writeback
        nativemem.pend_cindy(self.root, self.project, "版本号写在标题里")
        nativemem.pend_cindy(self.root, self.project, "验收逐条编号")
        self.set(active_turn_started_at=5000, last_turn_ended_at=1000)   # a turn is running
        with mock.patch.object(Path, "home", lambda: self.home):
            self.assertEqual(cindy_writeback.flush(self.root), 2, "busy: both wait for the next call")
            self.assertEqual(self.pickup(), [])
            self.set(active_turn_started_at=900, last_turn_ended_at=1000, last_activity_at=1000, user_send_at=800)
            self.assertEqual(cindy_writeback.flush(self.root), 0, "idle (and quiet for long): sent")
            self.assertEqual(len(self.pickup()), 1, "as one message")
            self.assertEqual(cindy_writeback.flush(self.root), 0, "nothing waiting")

    def test_the_memory_page_shows_each_ais_memory_and_changes_it_where_it_lives(self):
        from agent_matrix.thread import setting
        claude = nativemem.write_claude(self.project, title="标题带版本", rule="标题带版本号", why="本人说的", home=self.home)
        cindy = self.cindy_data / "owners/o1/maker-memory" / nativemem.cindy_key(self.project)
        cindy.mkdir(parents=True)
        (cindy / "feedback_short.md").write_text("---\ntitle: 需求写短\ndescription: 只写改动\n---\n只写这次改的。\n", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("# 项目说明\n先读背景。\n", encoding="utf-8")
        shown = nativemem.project_memories(self.project, self.home)
        self.assertEqual([(m["ai"], m["how"], m["name"]) for m in shown],
                         [("Claude Code", "edit", "标题带版本"), ("Cindy", "tell", "需求写短"), ("项目里的规则文件", "read", "AGENTS")])
        (cindy / "feedback_long.md").write_text("---\ntitle: 长的一条\n---\n" + "很长的一条记忆。" * 100 + "\n", encoding="utf-8")
        long = next(m for m in nativemem.project_memories(self.project, self.home) if m["name"] == "长的一条")
        self.assertFalse(long["full"], "the list carries the start only")
        self.assertEqual(nativemem.read_memory(self.project, long["path"], self.home), ("很长的一条记忆。" * 100), "the whole, to edit it")
        (cindy / "feedback_long.md").unlink()
        said = nativemem.edit(self.root, self.project, claude["path"], "标题带版本号和日期", self.home)
        self.assertIn("已改好 Claude", said)
        text = Path(claude["path"]).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: ") and text.rstrip().endswith("标题带版本号和日期"), "its frontmatter kept")
        self.assertEqual(nativemem.undo_edit(self.root, claude["path"]), "已撤销这次修改。")
        self.assertIn("**Why:** 本人说的", Path(claude["path"]).read_text(encoding="utf-8"))
        said = nativemem.edit(self.root, self.project, str(cindy / "feedback_short.md"), "只写这次改的，配图齐全", self.home)
        self.assertIn("待写回 Cindy", said)
        self.assertEqual(setting(self.root, nativemem.PENDING)[-1]["line"], "把「需求写短」这条记忆改成：只写这次改的，配图齐全")
        self.assertEqual((cindy / "feedback_short.md").read_text(encoding="utf-8").split("---\n")[-1], "只写这次改的。\n", "Cindy's file is hers")
        with self.assertRaises(ValueError):
            nativemem.edit(self.root, self.project, str(self.project / "AGENTS.md"), "改掉", self.home)


    def test_the_owners_lines_for_one_project_follow_into_its_own_memory(self):
        from agent_matrix import habits, projects
        from agent_matrix.thread import setting
        (nativemem.claude_project(self.project, self.home)).mkdir(parents=True)
        habits._write(self.root, "需求文档", {"like": "需求文档", "sources": {}, "examples": [], "history": [], "sections": {
            "标题": [{"text": "「产品｜模块｜主题｜需求」（来自本人 12-01 的纠正）", "from": [], "scope": "纸月"},
                     {"text": "「【端】产品名需求文档」", "from": [], "scope": "晴川"}],
            "结构": [{"text": "背景、目标、需求、验收", "from": []}]}}, by="habits")
        listed = [{"id": 1, "name": "纸月 App", "folder": str(self.project)}, {"id": 2, "name": "晴川", "folder": ""}]
        with mock.patch.object(projects, "all", lambda r: listed), mock.patch.object(Path, "home", lambda: self.home):
            done = nativemem.sync_scoped(self.root, "需求文档", home=self.home)
            self.assertEqual([(d["project"], d["lines"], d["cindy"]) for d in done], [("纸月 App", ["「产品｜模块｜主题｜需求」"], 1)],
                             "only this project's sentences, without where they came from; the shared ones stay in the template")
            text = Path(done[0]["claude"]).read_text(encoding="utf-8")
            self.assertIn("- 「产品｜模块｜主题｜需求」", text)
            self.assertIn("**How to apply:** 在这个项目里写「需求文档」时照做", text)
            self.assertEqual(setting(self.root, nativemem.PENDING)[-1]["line"], "写「需求文档」时：「产品｜模块｜主题｜需求」")
            again = nativemem.sync_scoped(self.root, "需求文档", home=self.home)
            self.assertEqual(again[0]["cindy"], 0, "told Cindy once")
            self.assertEqual(Path(again[0]["claude"]), Path(done[0]["claude"]), "the same memory file, rewritten in place")

    def test_an_emoji_folder_matches_its_claude_project(self):
        from agent_matrix import aisources
        self.assertEqual(aisources.claude_slug(r"C:\纸月\🐮Angles"), "C-------Angles")
        self.assertEqual(aisources.cindy_key(r"E:\01 项目\纸月"), "E--01 项目-纸月")
        self.assertEqual(aisources.cindy_key(r"\\server\share\纸月"), "server-share-纸月")
        self.assertEqual(aisources.claude_slug("/Users/a/Documents/🐮Angles"), "-Users-a-Documents---Angles")
        self.assertEqual(aisources.cindy_key("/Users/a/Desktop/01 项目/观己"), "Users-a-Desktop-01 项目-观己")


if __name__ == "__main__":
    unittest.main()

"""Projects: the owner sorts items; what the owner has not placed is guessed, and a guess is never written."""
import tempfile
import unittest
from pathlib import Path

from agent_matrix import itemlinks, projects
from agent_matrix.models import MatrixError

ROWS = [{"record_id": "r1", "标题": "撰写数据看板需求文档"}, {"record_id": "r2", "标题": "标签更新：加心理、使用行为两大类"},
        {"record_id": "r3", "标题": "付费点和付费归因怎么分析"}, {"record_id": "r4", "标题": "发布活动报名信息"},
        {"record_id": "r5", "标题": "标签更新：加使用行为类"}]


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_nothing_is_sorted_until_there_is_a_project(self):
        self.assertEqual(projects.all(self.root), [])
        self.assertEqual(projects.place(self.root, ROWS), {})

    def test_the_owner_places_items_and_the_rest_is_guessed(self):
        tag = projects.create(self.root, "数据看板")
        hire = projects.create(self.root, "招人")
        self.assertEqual([p["name"] for p in projects.all(self.root)], ["数据看板", "招人"])
        self.assertNotEqual(*[p["color"] for p in projects.all(self.root)])
        projects.assign(self.root, ["r2"], tag)
        itemlinks.link(self.root, "r2", "r3")                    # r3 continues r2: it follows it into the project
        placed = projects.place(self.root, ROWS)
        self.assertEqual(placed["r2"], (tag, projects.OWNER))
        self.assertEqual(placed["r1"], (tag, projects.GUESS))    # the project's name is in the title
        self.assertEqual(placed["r3"], (tag, projects.GUESS))
        self.assertEqual(placed["r5"], (tag, projects.GUESS))    # reads like an item the owner already put there
        self.assertNotIn("r4", placed)                           # nothing says where it belongs
        self.assertEqual(projects.chosen(self.root), {"r2": tag})  # guesses are not written
        projects.assign(self.root, ["r4"], hire)
        projects.assign(self.root, ["r3"], 0)                    # "none" is a choice too: not guessed over
        placed = projects.place(self.root, ROWS)
        self.assertEqual(placed["r4"], (hire, projects.OWNER))
        self.assertNotIn("r3", placed)

    def test_rename_remove_and_bad_input(self):
        a = projects.create(self.root, "  运营  复盘 ")
        self.assertEqual(projects.all(self.root)[0]["name"], "运营 复盘")
        self.assertEqual(projects.create(self.root, "运营 复盘"), a)          # the same name is the same project
        b = projects.create(self.root, "2.3 版本")
        with self.assertRaises(MatrixError):
            projects.rename(self.root, b, "运营 复盘")
        with self.assertRaises(MatrixError):
            projects.create(self.root, "   ")
        with self.assertRaises(MatrixError):
            projects.assign(self.root, ["r1"], 999)
        projects.rename(self.root, b, "2.4 版本")
        projects.assign(self.root, ["r1", "r2"], b)
        projects.remove(self.root, b)
        self.assertEqual([p["name"] for p in projects.all(self.root)], ["运营 复盘"])
        self.assertEqual(projects.place(self.root, ROWS), {})                # its items are unsorted again
        self.assertEqual(projects.chosen(self.root), {})

    def test_unified_project_dossier_folder_binding_and_conversations(self):
        from unittest.mock import patch
        from agent_matrix import app, engines, xiaobo
        from agent_matrix.models import Config
        proj_dir = self.root / "demo-repo"
        proj_dir.mkdir()
        pid = projects.create(self.root, "示例 App", folder=str(proj_dir))
        # Backing dossier created automatically and visible in xiaobo.dossiers with folder
        doss = {d["name"]: d for d in xiaobo.dossiers(self.root)}
        self.assertIn("示例 App", doss)
        self.assertEqual(Path(doss["示例 App"]["folder"]).resolve(), proj_dir.resolve())
        # find_by_folder matches nested subdirs inside bound folder
        sub = proj_dir / "src"
        sub.mkdir()
        self.assertEqual(projects.find_by_folder(self.root, str(sub))["name"], "示例 App")
        # the bound folder is one 小清 may read (the plan lists it as read-only), never one the AI may write into:
        # the item AI writes only inside its own work folder, so no --add-dir
        self.assertTrue(xiaobo.allowed(self.root, str(sub)))
        work = self.root / "work-item"
        work.mkdir()
        with patch("agent_matrix.engines.claude_binary", return_value="/usr/local/bin/claude"):
            argv = engines.ClaudeRun(Config(), work).argv()
        self.assertNotIn("--add-dir", argv)
        # renaming the project carries its 档案 along
        xiaobo.write_dossier(self.root, "示例 App", "项目", "# 示例 App\n\n背景")
        old = projects.rename(self.root, pid, "示例 App 2")
        xiaobo.rename_dossier(self.root, old, "示例 App 2")
        self.assertTrue(xiaobo._dossier_path(self.root, "示例 App 2").is_file())
        self.assertFalse(xiaobo._dossier_path(self.root, "示例 App").is_file())
        projects.rename(self.root, pid, "示例 App")
        xiaobo.rename_dossier(self.root, "示例 App 2", "示例 App")
        # _conversations maps integer project ID → real project name & keeps persisted historical sessions
        items = [{"n": 10, "rid": "r1", "title": "测试任务", "project": pid,
                  "sessions": [{"job": "item-r1-abc", "driver": "本机 Claude", "engine": "claude",
                                "session": "sid-1", "status": "done", "started": "11-28 15:00", "can_open": True}]}]
        ext = [{"job": "local:claude:ext1", "driver": "Claude 命令行", "engine": "claude",
                "title": "原生调试", "cwd": str(sub), "status": "idle", "local": True, "can_open": True}]
        items[0]["sessions"].append({"job": "item-r1-old", "driver": "本机 Claude", "engine": "claude", "session": "sid-0",
                                     "status": "done", "started": "2026-01-02 09:00", "can_open": True})
        convs = app._conversations(self.root, items, [], ext)
        by_id = {c["id"]: c for c in convs}
        # one time form whatever the source wrote ('MM-DD HH:MM' or a full date), so newest really is first
        self.assertRegex(by_id["item-r1-abc"]["at"], r"^\d{4}-11-28 15:00$")
        order = [c["id"] for c in convs if c["kind"] == "item"]
        self.assertLess(order.index("item-r1-abc"), order.index("item-r1-old"))
        self.assertEqual(by_id["item-r1-abc"]["project"], "示例 App")
        self.assertEqual(by_id["local:claude:ext1"]["project"], "示例 App")


if __name__ == "__main__":
    unittest.main()

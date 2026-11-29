"""关于你: who the owner is reaches every AI before any work."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from agent_matrix import drive, memory


class Profile(unittest.TestCase):
    def test_written_once_read_by_every_job(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            self.assertEqual(memory.profile_text(root), "")
            memory.set_profile(root, "岗位：示例 App 产品经理，负责会员和增长\n交付习惯：先给结论，表格优先")
            self.assertTrue((root / "state/profile.md").is_file())
            job = drive._open(root, {"id": "learn-1", "kind": "learn", "title": "t", "folder": d, "ref": {}, "output": [],
                                     "instructions": "做这件事"}, "Antigravity")
            self.assertIn("## 本人是谁、在做什么", job["instructions"])
            self.assertIn("示例 App 产品经理", job["instructions"])
            self.assertTrue(job["instructions"].endswith("做这件事"))
            memory.set_profile(root, "  ")
            self.assertEqual(memory.profile(root)["text"], "")


if __name__ == "__main__":
    unittest.main()


def _fake_home(home):
    """A computer with Claude Code (instructions, a memory, a chat), Codex, the ChatGPT app and two code projects."""
    import json, time
    for f in (".claude/CLAUDE.md", ".claude/projects/-code-shop/memory/MEMORY.md", ".claude/projects/-code-shop/s1.jsonl", ".codex/AGENTS.md",
              "code/shop/.git/HEAD", "code/shop/src/app.py", "Documents/notes/.git/HEAD", "Applications/ChatGPT.app/x"):
        (home / f).parent.mkdir(parents=True, exist_ok=True)
        (home / f).write_text("x", encoding="utf-8")
    (home / ".claude.json").write_text(json.dumps({"projects": {str(home / "code" / "shop" / "src"): {}, str(home / "Library" / "x"): {}}}), encoding="utf-8")
    old = time.time() - 400 * 86400
    os.utime(home / "Documents" / "notes" / ".git" / "HEAD", (old, old))
    return home


class Discover(unittest.TestCase):
    def test_finds_the_ai_tools_and_projects_on_this_computer(self):
        from unittest.mock import patch
        from agent_matrix import discover
        with tempfile.TemporaryDirectory() as d:
            home = _fake_home(Path(d))
            import os
            (home / "AppData/Local/Programs/ChatGPT").mkdir(parents=True)
            with patch("pathlib.Path.home", return_value=home), patch.dict(os.environ, {"LOCALAPPDATA": str(home / "AppData/Local"), "APPDATA": str(home / "AppData/Roaming")}):
                found = discover.scan()
        tools = {t["key"]: t for t in found["tools"]}
        self.assertTrue({"ai:claude", "ai:codex", "ai:chatgpt"} <= set(tools))
        self.assertEqual(tools["ai:claude"]["note"], "2 份说明和记忆、近 30 天 1 次对话")
        self.assertTrue(tools["ai:claude"]["readable"])
        self.assertFalse(tools["ai:chatgpt"]["readable"], "its chats live online")
        names = [p["name"] for p in found["projects"]]
        self.assertEqual(names, ["shop", "notes"], "the folder Claude worked in is its project; used with AI first; app data is skipped")
        self.assertEqual(found["projects"][0]["via"], ["Claude Code"])
        self.assertEqual(found["projects"][1]["age"], "一年多前")


class Scan(unittest.TestCase):
    def test_ticked_places_become_one_job_for_the_driving_ai_and_what_it_writes_is_in_effect(self):
        from unittest.mock import patch
        from agent_matrix import aidrivers
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            aidrivers.hello(root, "Antigravity")
            home = _fake_home(root / "home")
            with patch("pathlib.Path.home", return_value=home):
                with self.assertRaises(ValueError):
                    memory.ask_scan(root, ["nowhere", "ai:chatgpt"])
                memory.ask_scan(root, ["feishu", "folders", "ai:claude", "project:" + str(home / "code" / "shop")])
                self.assertEqual(memory.scan_asked(root)["labels"], ["飞书近 30 天", "桌面和文稿里的文件", "Claude Code", "shop"])
                self.assertIn("profile", drive.kinds_for(root, "Antigravity"))
                job = drive.next_job(root, None, "Antigravity", kinds=["profile"])
            self.assertEqual(job["kind"], "profile")
            for part in ("飞书近 30 天、桌面和文稿里的文件、1 个 AI（Claude Code）、1 个项目（shop）", "lark-cli docs +search", "## 交付习惯", "不抄聊天原文",
                         str(home / ".claude" / "CLAUDE.md"), "type 为 user", str(home / "code" / "shop"), "git log --since=30.days"):
                self.assertIn(part, job["instructions"])
            self.assertNotIn("wechat-cli", job["instructions"], "only the places that were ticked")
            self.assertNotIn(".codex", job["instructions"], "an AI that was not ticked is not read")
            self.assertIsNone(drive._prepare_profile(root, None, "Antigravity"), "one at a time")
            folder = Path(job["folder"])
            (folder / "画像.md").write_text("## 岗位和职责\n太短", encoding="utf-8")
            self.assertEqual(drive.submit(root, None, job["id"])["status"], "fix")
            body = "\n".join(f"## {h}\n{h}的内容写在这里，至少有一些真实信息可以读。（飞书文档）" for h in
                             ("岗位和职责", "公司与产品", "正在推进的事", "常一起干活的人", "交付习惯", "常用工具和地方"))
            (folder / "画像.md").write_text(body, encoding="utf-8")
            with patch("agent_matrix.inbox.add"):
                self.assertEqual(drive.submit(root, None, job["id"])["status"], "done")
            self.assertIsNone(memory.scan_asked(root))
            self.assertIn("交付习惯", memory.profile(root)["text"], "no draft to confirm: it is in effect at once")
            self.assertIsNone(memory.draft(root))
            from agent_matrix import tidy
            [c] = tidy.recent(root)
            self.assertEqual(c["label"], "关于你")
            self.assertEqual(tidy.undo(root, c["id"]), "")
            self.assertEqual(memory.profile(root)["text"].strip(), "", "撤销 takes it away")

    def test_confirmed_profile_only_changes_at_a_reviewed_anchor(self):
        from agent_matrix import tidy
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            original = "## 职责\n负责产品\n\n## 交付\n先给结论"
            memory.set_profile(root, original)
            memory.save_draft(root, "老草稿")
            with self.assertRaises(ValueError):
                memory.drop_draft(root, use=True)
            def scan(changes):
                memory.ask_scan(root, ["folders"])
                req = memory.scan_asked(root)
                memory.ask_scan(root, ["folders"])
                self.assertEqual(req, memory.scan_asked(root))
                job = drive.next_job(root, None, "测试", kinds=["profile"])
                self.assertEqual(job["output"], ["profile-updates.json"])
                self.assertNotIn("lark-cli", job["instructions"])
                (Path(job["folder"]) / job["output"][0]).write_text(json.dumps({"changes": changes}))
                with patch("agent_matrix.inbox.add") as notify:
                    out = drive.submit(root, None, job["id"])
                    self.assertEqual(notify.called, bool(out.get("proposed")))
                return out
            change = {"type": "profile", "old": "负责产品", "new": "负责产品和定价", "why": "本周交接了定价职责"}
            self.assertEqual(scan([])["proposed"], 0)
            self.assertEqual(scan([change])["proposed"], 1)
            self.assertEqual(scan([change])["proposed"], 0)
            self.assertEqual(scan([dict(change, new="负责产品和增长")])["proposed"], 1)
            self.assertEqual(memory.profile(root)["text"].strip(), original.replace("负责产品", "负责产品和增长"),
                             "a small change is made at once; a newer one at the same spot replaces it instead of piling up")
            self.assertEqual(tidy.updates(root), [], "nothing waits")
            self.assertEqual(memory.draft(root)["text"].strip(), "老草稿")


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()

"""本机其他 AI 的资料: what the owner's other AIs keep on this computer (memory, rules, skills, the owner's words in
their chats), read only where the owner agreed, never a credential, indexed locally and kept up to date cheaply."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from agent_matrix import aisources
from agent_matrix.thread import set_setting


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Sources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "data"
        (self.root / "state").mkdir(parents=True)
        self.home = Path(self.tmp.name) / "home"
        h = self.home
        self.project = h / "Documents" / "Angles"
        write(h / ".claude/CLAUDE.md", "# 我的规矩\n需求文档按背景、目标、需求、验收写")
        write(h / ".claude/projects" / aisources._slug(self.project) / "memory/feedback_prd.md",
              "---\nname: 需求文档要画原型\n---\n需求文档必须有原型和玩法")
        write(h / ".claude/projects/-Users-me--agent-matrix-w9bd2c09a-rec1/memory/x.md", "这个系统自己跑的 AI 记下的")
        write(h / ".claude/skills/requirement-doc-sync-flow/SKILL.md", "---\nname: requirement-doc-sync-flow\n---\n需求文档同步：先查需求池")
        write(h / ".claude/.credentials.json", '{"token": "secret-claude"}')
        write(h / ".claude/settings.json", '{"env": {"ANTHROPIC_API_KEY": "sk-ant-should-not-be-read"}}')
        chat = [{"type": "user", "cwd": str(self.project), "timestamp": "2026-11-30T10:00:00Z",
                 "message": {"content": "需求文档要按团队模板写，不要【1】这种引用"}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "好的，我会按模板写（AI 的话）"}]}},
                {"type": "user", "isMeta": True, "message": {"content": "<system-reminder>注入的</system-reminder>"}},
                {"type": "user", "message": {"content": "我的 key 是 sk-abcdefghijklmnop1234，记一下"}},
                {"type": "user", "message": {"content": "# 提炼本人的写法\n当前文件夹的 habits.json（这个系统交给 AI 的说明）"}}]
        write(h / ".claude/projects" / aisources._slug(self.project) / "s1.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in chat))
        write(h / ".codex/AGENTS.md", "回答用中文")
        write(h / ".codex/memories/MEMORY.md", "# Codex 记忆\n本人喜欢表格")
        write(h / ".codex/auth.json", '{"OPENAI_API_KEY": "sk-should-not-be-read"}')
        write(h / ".agents/skills/lark-doc/SKILL.md", "---\nname: lark-doc\n---\n飞书文档读写")
        write(self.project / "CLAUDE.md", "# Angles\n观己的需求文档放在需求目录")
        write(self.project / ".env", "SECRET_KEY=abc")
        write(self.project / ".claude/skills/prd/SKILL.md", "---\nname: prd\n---\n写 PRD")
        set_setting(self.root, "profile_checked_sources", {"ai:claude": "x", "ai:codex": "x", "project:" + str(self.project): "x"})

    def tearDown(self):
        self.tmp.cleanup()

    def indexed(self):
        con = sqlite3.connect(self.root / "state/ai-sources.db")
        try:
            return {p: (s, t, pr) for p, s, t, pr in con.execute("SELECT path, source, type, project FROM files WHERE hash!=''")}
        finally:
            con.close()

    def test_each_tools_memory_rules_skills_and_the_owners_words_are_found(self):
        got = aisources.sync(self.root, home=self.home, pause=0)
        self.assertTrue(got["done"])
        rows = self.indexed()
        kinds = {(s, t) for s, t, _ in rows.values()}
        for want in [("ai:claude", "rules"), ("ai:claude", "memory"), ("ai:claude", "skill"), ("ai:claude", "chat"),
                     ("ai:codex", "rules"), ("ai:codex", "memory"), ("ai:codex", "skill"),
                     ("project:" + str(self.project), "rules"), ("project:" + str(self.project), "skill")]:
            self.assertIn(want, kinds)
        memory = next(v for p, v in rows.items() if p.endswith("feedback_prd.md"))
        self.assertEqual(memory[2], str(self.project), "a Claude memory knows its project")
        self.assertFalse(any("agent-matrix-w9bd2c09a" in p for p in rows), "this system's own AI runs are not the owner's other AIs")
        hits = aisources.search(self.root, ["引用"], types=["chat"])
        self.assertEqual(len(hits), 1)
        self.assertIn("不要【1】这种引用", hits[0]["text"])
        self.assertNotIn("AI 的话", hits[0]["text"], "only the owner's words")
        self.assertNotIn("注入的", hits[0]["text"])
        self.assertEqual(aisources.search(self.root, ["提炼本人的写法"]), [], "a prompt this system handed an AI is not the owner's words")

    def test_credentials_and_settings_are_never_read_and_secrets_are_blanked(self):
        opened = []
        real = aisources._read_text
        with mock.patch.object(aisources, "_read_text", side_effect=lambda p, *a: opened.append(str(p)) or real(p, *a)):
            aisources.sync(self.root, home=self.home, pause=0)
        for name in (".credentials.json", "settings.json", "auth.json", ".env"):
            self.assertFalse(any(p.endswith(name) for p in opened), name)
            self.assertFalse(any(p.endswith(name) for p in self.indexed()), name)
        for bad in ("~/.claude/.credentials.json", "/x/.codex/auth.json", "/p/.env.local", "/k/id_rsa", "/a/server.pem", "/a/config.toml",
                    "/a/.mcp.json", "/h/Library/Application Support/Google/Chrome/Default/Cookies"):
            self.assertTrue(aisources.sensitive(bad), bad)
        self.assertFalse(aisources.sensitive("/h/.claude/skills/prd/SKILL.md"))
        chat = aisources.search(self.root, ["记一下"])[0]["text"]
        self.assertIn(aisources.HIDDEN, chat)
        self.assertNotIn("sk-abcdefghijklmnop1234", chat)
        self.assertEqual(aisources.redact("Bearer abcdefghijklmnopqrstu ghp_" + "a" * 36), f"{aisources.HIDDEN} {aisources.HIDDEN}")

    def test_only_what_changed_is_read_again_and_what_is_gone_leaves(self):
        aisources.sync(self.root, home=self.home, pause=0)
        opened = []
        real = aisources._read_text
        with mock.patch.object(aisources, "_read_text", side_effect=lambda p, *a: opened.append(str(p)) or real(p, *a)):
            again = aisources.sync(self.root, home=self.home, pause=0)
        self.assertEqual((again["changed"], opened), (0, []), "nothing changed: nothing opened")
        rules = self.home / ".codex/AGENTS.md"
        rules.write_text("回答用中文，标题不要编号", encoding="utf-8")
        os.utime(rules, (time.time() + 5, time.time() + 5))
        (self.home / ".codex/memories/MEMORY.md").unlink()
        with mock.patch.object(aisources, "_read_text", side_effect=lambda p, *a: opened.append(str(p)) or real(p, *a)):
            got = aisources.sync(self.root, home=self.home, pause=0)
        self.assertEqual(opened, [str(rules)])
        self.assertEqual(got["removed"], 1)
        self.assertIn("标题不要编号", aisources.search(self.root, ["标题不要编号"])[0]["text"])
        self.assertEqual(aisources.search(self.root, ["本人喜欢表格"]), [])

    def test_search_ranks_and_filters(self):
        aisources.sync(self.root, home=self.home, pause=0)
        hits = aisources.search(self.root, ["需求文档", "原型"])
        self.assertEqual(hits[0]["title"], "需求文档要画原型", "the one about both words, named so, comes first")
        self.assertEqual({h["type"] for h in aisources.search(self.root, ["需求"], types=["skill"])}, {"skill"})
        self.assertEqual({h["tool"] for h in aisources.search(self.root, ["需求"], tools=["ai:codex"])}, set())
        mine = aisources.search(self.root, ["需求"], project=str(self.project))
        self.assertTrue(mine and all(h["project"] == str(self.project) for h in mine))
        self.assertEqual(hits[0]["tool_name"], "Claude Code")
        self.assertLessEqual(max(len(h["text"]) for h in hits), aisources.EXCERPT + 1)
        self.assertEqual(aisources.search(self.root, []), [])

    def test_switching_a_source_off_takes_it_out_at_once_and_sync_skips_it(self):
        aisources.sync(self.root, home=self.home, pause=0)
        aisources.set_off(self.root, "ai:codex", True)
        self.assertFalse(any(s == "ai:codex" for s, _, _ in self.indexed().values()))
        aisources.sync(self.root, home=self.home, pause=0)
        self.assertFalse(any(s == "ai:codex" for s, _, _ in self.indexed().values()))
        view = {x["key"]: x for x in aisources.overview(self.root, home=self.home)}
        self.assertTrue(view["ai:codex"]["off"])
        self.assertEqual(view["ai:claude"]["counts"], {"rules": 1, "memory": 1, "skill": 1, "chat": 1})
        self.assertTrue(view["ai:claude"]["last_sync"])
        self.assertTrue(view["project:" + str(self.project)]["project"])
        aisources.set_off(self.root, "ai:codex", False)
        aisources.sync(self.root, home=self.home, pause=0)
        self.assertTrue(any(s == "ai:codex" for s, _, _ in self.indexed().values()), "back on: read again")

    def test_without_consent_nothing_is_read(self):
        set_setting(self.root, "profile_checked_sources", {})
        got = aisources.sync(self.root, home=self.home, pause=0)
        self.assertEqual((got["files"], self.indexed()), (0, {}))

    def test_the_time_budget_stops_a_round_and_the_next_one_goes_on(self):
        first = aisources.sync(self.root, home=self.home, budget_seconds=0, pause=0)
        self.assertFalse(first["done"])
        self.assertEqual(first["changed"], 0)
        for _ in range(5):
            if aisources.sync(self.root, home=self.home, pause=0)["done"]:
                break
        self.assertTrue(self.indexed())

    def test_cindy_conversations_keep_the_owners_words_only(self):
        base = self.home / "Library/Application Support/Cindy"
        base.mkdir(parents=True)
        con = sqlite3.connect(base / "cindy-x.db")
        con.execute("CREATE TABLE sessions (id TEXT, title TEXT, source TEXT, orca_role TEXT)")
        con.execute("CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT, created_at INTEGER)")
        con.executemany("INSERT INTO sessions VALUES (?,?,?,?)", [("s1", "写需求", "desktop", "lead"), ("w1", "worker", "desktop", "worker"),
                                                                ("b1", "定时", "scheduler", "")])
        ms = int(time.time() * 1000)
        con.executemany("INSERT INTO messages VALUES (?,?,?,?)", [
            ("s1", "user", json.dumps({"text": "我要背景、目标、需求、验收这个框架"}), ms),
            ("s1", "user", json.dumps({"orcaSource": "worker", "content": "我按框架写好了"}), ms + 1),
            ("s1", "assistant", json.dumps({"text": "AI 回答"}), ms + 2),
            ("w1", "user", json.dumps({"text": "worker 的任务"}), ms), ("b1", "user", json.dumps({"text": "每日晨报"}), ms)])
        con.commit()
        con.close()
        set_setting(self.root, "profile_checked_sources", {"ai:cindy": "x"})
        with mock.patch.object(aisources, "_appdata", lambda home, name: base if name == "Cindy" else home / "nope"):
            aisources.sync(self.root, home=self.home, pause=0)
            hits = aisources.search(self.root, ["框架", "任务", "晨报"])
            self.assertEqual(len(hits), 1)
            self.assertIn("背景、目标、需求、验收", hits[0]["text"])
            self.assertNotIn("我按框架写好了", hits[0]["text"])
            self.assertEqual(aisources.sync(self.root, home=self.home, pause=0)["changed"], 0, "an unchanged conversation is not read again")

    def test_one_sync_at_a_time_in_the_background(self):
        started = []
        with mock.patch.object(aisources, "sync", side_effect=lambda *a, **k: (started.append(1), time.sleep(0.2))):
            self.assertTrue(aisources.start(self.root, home=self.home))
            self.assertFalse(aisources.start(self.root, home=self.home), "one already running")
            time.sleep(0.4)
        self.assertEqual(started, [1])


if __name__ == "__main__":
    unittest.main()

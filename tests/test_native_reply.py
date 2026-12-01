"""对话只有一份，留在各 AI 自己的会话里：事项对话里一轮执行的过程和回复，按会话指针从 Codex / Claude / Cindy 的原生会话读出来
显示；读不到时显示留下的摘要和「在 X 中打开」。计划、交付、本人的操作这些「事」照常记在事项上。"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_matrix import itemwork, jobstore, sessions, thread, xiaobo_chat
from agent_matrix.timeutil import TZ

SID = "01a23075-54b3-7593-9715-6e76b0f32e48"
CLAUDE_SID = "5d58444e-791a-4baf-8298-f9401c613965"


def z(t):   # how Codex and Claude stamp their lines
    return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class NativeReplies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.home = Path(tmp.name) / "root", Path(tmp.name) / "home"
        (self.root / "state").mkdir(parents=True)
        self.home.mkdir()
        clean = {k: v for k, v in os.environ.items() if k not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR")}
        for p in (patch.object(Path, "home", return_value=self.home), patch.dict(os.environ, clean, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        sessions._PARSED.clear()
        sessions._FOUND.clear()
        self.t0 = datetime.now(TZ).replace(microsecond=0) - timedelta(hours=1)

    def at(self, seconds):
        return self.t0 + timedelta(seconds=seconds)

    def job(self, jid, session, engine, start, end, driver="本机 GPT"):
        jobstore._save(self.root, {"id": jid, "kind": "item", "n": 12, "ref": {"record_id": "rec12"}, "folder": str(self.root),
                                   "driver": driver, "status": "open", "created": self.at(start).isoformat()})
        with closing(jobstore._db(self.root)) as db, db:
            db.execute("UPDATE jobs SET status='done', updated=? WHERE id=?", (self.at(end).isoformat(), jid))
        sessions.bind(self.root, jid, session, engine=engine)

    def rollout(self, rounds):
        folder = self.home / ".codex/sessions/2026/12/01"
        folder.mkdir(parents=True, exist_ok=True)
        rows = [{"timestamp": z(self.at(0)), "type": "session_meta", "payload": {"id": SID}}]
        for start, said, ran, answer in rounds:
            rows += [{"timestamp": z(self.at(start)), "type": "event_msg", "payload": {"type": "task_started"}},
                     {"timestamp": z(self.at(start + 5)), "type": "response_item",
                      "payload": {"type": "message", "role": "assistant", "phase": "commentary", "content": [{"type": "output_text", "text": said}]}},
                     {"timestamp": z(self.at(start + 9)), "type": "response_item",
                      "payload": {"type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["ls", ran]})}},
                     {"timestamp": z(self.at(start + 30)), "type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": answer}}]
        (folder / f"rollout-2026-12-01T00-00-00-{SID}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                                                                         encoding="utf-8")

    def test_each_run_reads_its_own_part_of_one_codex_conversation(self):
        self.rollout([(10, "1/2 读任务单", "任务单.md", "第一轮：交付.md 写好了"), (100, "改标题", "交付.md", "第二轮：标题改好了"),
                      (310, "第三轮在改验收", "结果.json", "第三轮：验收补齐了")])
        self.job("job-a", SID, "gpt", 0, 200)      # two rounds of one job (a fix round after the check)
        self.job("job-b", SID, "gpt", 300, 400)    # a later job goes on in the same conversation
        self.assertEqual(sessions.run_answer(self.root, "job-a", until=self.at(41).isoformat()), {"text": "第一轮：交付.md 写好了", "app": "Codex"})
        self.assertEqual(sessions.run_answer(self.root, "job-a", until=self.at(131).isoformat())["text"], "第二轮：标题改好了")
        self.assertEqual(sessions.run_answer(self.root, "job-b")["text"], "第三轮：验收补齐了")
        only_b = sessions.run_entries(self.root, "job-b")
        self.assertEqual([(e["who"], e["text"]) for e in only_b], [("ai", "第三轮在改验收"), ("run", "ls 结果.json"), ("sys", "这一轮做完了")],
                         "only this run's part, not the rounds before it")
        whole = sessions.transcript(self.root, None, "job-b", run=True)
        self.assertTrue(whole["run"])
        self.assertEqual(len(whole["entries"]), 3)
        self.assertEqual(sessions.where_open(self.root, "job-b")["app"], "Codex")

    def test_a_claude_conversation_and_a_cindy_one(self):
        folder = self.home / ".claude/projects/-Users-x-notes"
        folder.mkdir(parents=True)
        lines = [{"type": "user", "timestamp": z(self.at(11)), "message": {"role": "user", "content": "做 #12"}},
                 {"type": "assistant", "timestamp": z(self.at(12)), "message": {"content": [{"type": "text", "text": "先读任务单"},
                                                                                            {"type": "tool_use", "name": "Read", "input": {"file_path": "任务单.md"}}]}},
                 {"type": "assistant", "timestamp": z(self.at(40)), "message": {"content": [{"type": "text", "text": "写好了：交付.md"}]}}]
        (folder / f"{CLAUDE_SID}.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines), encoding="utf-8")
        self.job("job-c", CLAUDE_SID, "claude", 0, 60, driver="本机 Claude")
        self.assertEqual(sessions.run_answer(self.root, "job-c"), {"text": "写好了：交付.md", "app": "Claude"})
        self.assertEqual([e["who"] for e in sessions.run_entries(self.root, "job-c")], ["ai", "run", "ai"])
        base = self.home / "Library/Application Support/Cindy"
        base.mkdir(parents=True)
        with closing(sqlite3.connect(base / "cindy-test.db")) as db, db:
            db.execute("CREATE TABLE sessions (id TEXT)")
            db.execute("CREATE TABLE messages (id TEXT, session_id TEXT, role TEXT, content TEXT, created_at INTEGER)")
            db.execute("INSERT INTO sessions VALUES ('cindy-sess-1')")
            for i, (role, content, s) in enumerate([("assistant", "开始做", 12), ("tool_use", json.dumps({"toolName": "Bash", "input": {"command": "ls"}}), 13),
                                                    ("assistant", "做完了，交付在 交付.md", 50), ("assistant", "下一件事的话", 500)]):
                db.execute("INSERT INTO messages VALUES (?,?,?,?,?)", (f"m{i}", "cindy-sess-1", role, content, int(self.at(s).timestamp() * 1000)))
        self.job("job-d", "cindy-sess-1", "cindy", 0, 60, driver="Cindy")
        self.assertEqual(sessions.run_answer(self.root, "job-d"), {"text": "做完了，交付在 交付.md", "app": "Cindy"})
        self.assertEqual([e["text"] for e in sessions.run_entries(self.root, "job-d")], ["开始做", "Bash: ls", "做完了，交付在 交付.md"])

    def test_the_item_line_is_a_pointer_with_a_summary_and_the_page_reads_the_words(self):
        self.rollout([(10, "1/2 读任务单", "任务单.md", "第一轮：交付.md 写好了。\n\n下面是三条要你定的事……")])
        self.job("job-a", SID, "gpt", 0, 60)
        work = Path(self.root / "item")
        work.mkdir()
        (work / ".last.txt").write_text("第一轮：交付.md 写好了。\n\n下面是三条要你定的事……", encoding="utf-8")
        run = SimpleNamespace(root=self.root, rid="rec12", workdir=work, job_id="job-a", run_label="Codex · GPT-6")
        with patch("agent_matrix.thread._now", return_value=self.at(41).isoformat()):
            itemwork.Item.mirror_reply(run, "gpt")
        stored = thread.history(self.root, ["rec12"])["rec12"]["messages"][-1]
        self.assertEqual((stored["text"], stored["url"]), ("第一轮：交付.md 写好了。…", sessions.NATIVE + "job-a"), "kept here: a summary and where the words are")
        shown = [m for m in xiaobo_chat.with_thread(self.root, [], rid="rec12") if m.get("kind") == "thread"][-1]
        self.assertEqual((shown["text"], shown["native"], shown["url"]), ("第一轮：交付.md 写好了。\n\n下面是三条要你定的事……", "Codex", None),
                         "the page reads the whole answer from Codex")
        turn = next(m for m in xiaobo_chat.with_thread(self.root, [], rid="rec12") if m.get("kind") == "item_run")
        self.assertEqual(turn["job"], "job-a", "the run's whole process opens from its turn")
        for f in (self.home / ".codex/sessions").rglob("*.jsonl"):
            f.unlink()   # another computer, or the conversation was cleaned up
        sessions._PARSED.clear()
        sessions._FOUND.clear()
        shown = [m for m in xiaobo_chat.with_thread(self.root, [], rid="rec12") if m.get("kind") == "thread"][-1]
        self.assertEqual(shown["text"], "第一轮：交付.md 写好了。…", "cannot be read: the summary")
        self.assertEqual((shown["open"]["job"], shown["open"]["app"]), ("job-a", "Codex"), "and where to open it")
        self.assertTrue(sessions.transcript(self.root, None, "job-a", run=True)["unreadable"])

    def test_a_run_whose_conversation_cannot_be_found_keeps_its_words_here(self):
        self.job("job-x", "e2b1c0de-0000-4000-8000-000000000001", "api", 0, 60, driver="API Key")   # kept nowhere a store names
        work = Path(self.root / "item")
        work.mkdir()
        (work / ".last.txt").write_text("直连接口的回复全文", encoding="utf-8")
        run = SimpleNamespace(root=self.root, rid="rec12", workdir=work, job_id="job-x", run_label="API")
        itemwork.Item.mirror_reply(run, "api")
        stored = thread.history(self.root, ["rec12"])["rec12"]["messages"][-1]
        self.assertEqual((stored["text"], stored["url"]), ("直连接口的回复全文", None), "nothing is lost")

    def test_any_ai_is_read_by_the_generic_reader(self):
        # Gemini CLI: one JSON file per conversation, the id's first 8 characters in its name, messages with type / content / toolCalls
        sid = "9f8e7d6c-1111-4222-8333-444455556666"
        chats = self.home / ".gemini/tmp/abc123/chats"
        chats.mkdir(parents=True)
        (chats / f"session-2026-12-01T09-00-{sid[:8]}.json").write_text(json.dumps({"sessionId": sid, "messages": [
            {"type": "user", "content": "做 #12", "timestamp": z(self.at(5))},
            {"type": "gemini", "content": "先查资料", "timestamp": z(self.at(10)),
             "toolCalls": [{"name": "google_web_search", "args": {"query": "小组件 规范"}}]},
            {"type": "gemini", "content": "写好了：交付.md", "timestamp": z(self.at(40))}]}, ensure_ascii=False), encoding="utf-8")
        self.job("job-g", sid, "gemini", 0, 60, driver="本机 Gemini")
        self.assertEqual(sessions.run_answer(self.root, "job-g"), {"text": "写好了：交付.md", "app": "Gemini"})
        self.assertEqual([e["text"] for e in sessions.run_entries(self.root, "job-g")], ["先查资料", "google_web_search: 小组件 规范", "写好了：交付.md"])
        # an API key (DeepSeek, Kimi …) run through Claude Code keeps its conversation in that run's own settings folder
        api = self.home / ".agent-matrix/claude-api/projects/-x"
        api.mkdir(parents=True)
        (api / f"{CLAUDE_SID}.jsonl").write_text(json.dumps({"type": "assistant", "timestamp": z(self.at(30)),
                                                             "message": {"content": [{"type": "text", "text": "DeepSeek 写好了"}]}}, ensure_ascii=False),
                                                 encoding="utf-8")
        self.job("job-k", CLAUDE_SID, "api", 0, 60, driver="API Key")
        self.assertEqual(sessions.run_answer(self.root, "job-k"), {"text": "DeepSeek 写好了", "app": "Claude"})
        # an AI added later by the owner: where it keeps its conversations, read by the generic reader (OpenAI-style lines)
        other = self.home / ".newai/history"
        other.mkdir(parents=True)
        nid = "7a7a7a7a-2222-4333-8444-555566667777"
        (other / f"{nid}.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [
            {"role": "user", "content": "做 #12", "created_at": int(self.at(5).timestamp())},
            {"role": "assistant", "content": [{"type": "text", "text": "新 AI 写好了"}], "created_at": int(self.at(20).timestamp())}]), encoding="utf-8")
        self.job("job-n", nid, "other", 0, 60, driver="新 AI")
        self.assertIsNone(sessions.run_answer(self.root, "job-n"), "not known yet")
        thread.set_setting(self.root, "native_stores", [{"app": "新 AI", "homes": ["~/.newai"], "files": "history/{session}.jsonl"}])
        sessions._FOUND.clear()
        self.assertEqual(sessions.run_answer(self.root, "job-n"), {"text": "新 AI 写好了", "app": "新 AI"})

    def test_the_summary_is_the_first_thing_said(self):
        self.assertEqual(sessions.summary("## 做完了\n\n- 第一条"), "做完了…")
        self.assertEqual(sessions.summary("一句话"), "一句话")
        self.assertEqual(len(sessions.summary("字" * 400)), sessions.SUMMARY_CHARS)


if __name__ == "__main__":
    unittest.main()

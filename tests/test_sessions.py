"""Exercise the same public job/session data used by the sidebar and item detail."""
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from agent_matrix import app, drive, local_sessions, sessions, thread
from agent_matrix.models import Config, MatrixError


class SessionTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        poll = patch("agent_matrix.update.check_soon")
        poll.start()
        self.addCleanup(poll.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = Config()

    def job(self, jid, driver="Cindy", lease=20):
        return drive._open(self.root, {"id": jid, "kind": "item", "n": 12, "ref": {"record_id": "rec12"},
                          "folder": str(self.root), "lease_until": (drive.now()+timedelta(minutes=lease)).isoformat(),
                          "instructions": "", "output": []}, driver)

    def test_bound_conversation_in_live_sidebar_and_history(self):
        job = self.job("task-a")
        url = "https://example.org/conversations/one"
        sessions.bind(self.root, job["id"], url)
        state = app.build_state(self.root)
        self.assertEqual([(s["n"], s["link"], s["can_open"]) for s in state["running"]], [(12, url, True)])
        self.assertEqual(sessions.by_item(self.root)["rec12"][0]["link"], url)
        self.assertEqual(local_sessions.open_session(self.root, self.config, job["id"]), {"link": url})

    def test_expired_lease_disappears_but_keeps_its_original_link(self):
        job = self.job("expired", lease=-3)
        sessions.bind(self.root, job["id"], "https://example.org/c/12")
        self.assertEqual(sessions.running(self.root), [])
        history = sessions.by_item(self.root)["rec12"]
        self.assertEqual(history[0]["status"], "expired")
        self.assertTrue(history[0]["can_open"])

    def test_local_resume_reports_launch_failure(self):
        job = self.job("claude-job", "本机 Claude")
        sessions.bind(self.root, job["id"], "demo-123")
        with patch("agent_matrix.workenv.claude_binary", return_value="/usr/bin/claude"), patch(
            "agent_matrix.sessions.subprocess.run", side_effect=OSError("Terminal unavailable")):
            with self.assertRaises(MatrixError):
                local_sessions.open_session(self.root, self.config, job["id"])

    def test_finished_job_reopens_its_native_host_after_sidebar_disappears(self):
        job = self.job("owned", "本机 GPT")
        sessions.bind(self.root, job["id"], "worker-id")
        host = local_sessions._record("cindy", "desktop-chat", "无关标题", 1234, sdk="worker-id")
        items = [{"rid": "rec12", "n": 12}]
        with patch.object(local_sessions, "discover", return_value={host["key"]: host}):
            running = sessions.running(self.root)
            local_sessions.view(self.root, sessions.by_item(self.root), running, items)
            self.assertEqual(running[0]["native_job"], "local:cindy:desktop-chat")
        drive._close(self.root, job, "done")
        with patch.object(local_sessions, "discover", return_value={}), patch.object(local_sessions, "open_native") as opened:
            history = sessions.by_item(self.root)
            local_sessions.view(self.root, history, [], items)
            self.assertEqual(len(history["rec12"]), 1)
            self.assertEqual(history["rec12"][0]["status"], "done")
            local_sessions.open_session(self.root, self.config, history["rec12"][0]["native_job"], original=True)
            opened.assert_called_once_with("cindy://session/desktop-chat")

    def test_closed_rounds_keep_their_own_addresses_and_reject_late_writes(self):
        for jid, sid in [("round1", "first-chat"), ("round2", "next-chat")]:
            job = self.job(jid)
            sessions.bind(self.root, jid, sid)
            drive._close(self.root, job, "done")
        sessions.bind(self.root, "round1", "wrong-thread", only_open=True)
        history = sessions.by_item(self.root)["rec12"]
        self.assertEqual({s["link"] for s in history}, {"cindy://session/first-chat", "cindy://session/next-chat"})
        apps = self.root / "Applications"
        (apps / "Cindy.app").mkdir(parents=True)
        with patch.object(sessions, "APPS", apps), patch.object(local_sessions, "open_native") as opened:
            local_sessions.open_session(self.root, self.config, "round1", original=True)
            opened.assert_called_once_with("cindy://session/first-chat")
        self.assertIsNone(sessions.conversation_link("file:///private/file"))
        self.assertIsNone(sessions.conversation_link("cindy://session/id?new=1"))

    def test_original_gpt_uses_its_saved_engine_and_exact_id(self):
        job = self.job("builtin", "本机 Claude")
        sessions.bind(self.root, job["id"], "only-this-thread", engine="gpt")
        drive._close(self.root, job, "done")
        apps = self.root / "Applications"
        (apps / "ChatGPT.app").mkdir(parents=True)
        with patch.object(sessions, "APPS", apps), patch.object(local_sessions, "open_gpt_in_chatgpt", return_value={"opened": "codex"}) as opened:
            self.assertEqual(local_sessions.open_session(self.root, self.config, job["id"], original=True), {"opened": "codex", "engine": "gpt"})
            opened.assert_called_once_with("only-this-thread")

    def test_original_cindy_pickup_survives_a_changed_route_without_resending(self):
        from contextlib import closing
        from agent_matrix import cindy_pickup
        with closing(cindy_pickup.db_for(self.root)) as db, db:
            db.executemany("INSERT INTO pickup(request_key,session,rid,message,receipt) VALUES(?,?,?,?,?)",
                           [("p1", "delivered-chat", "rec12", "", "delivery"), ("p2", "unconfirmed-chat", "rec12", "", None)])
        history = {}
        cindy_pickup.delivered_sessions(self.root, history)
        self.assertEqual([s["session"] for s in history["rec12"]], ["delivered-chat"])
        with patch.object(local_sessions, "open_native") as opened:
            local_sessions.open_session(self.root, self.config, history["rec12"][0]["job"], original=True)
            opened.assert_called_once_with("cindy://session/delivered-chat")
        with self.assertRaises(MatrixError):
            cindy_pickup.delivered_session(self.root, "2")

    def test_old_run_needs_a_unique_matching_schedule_receipt(self):
        import sqlite3
        from datetime import datetime
        from contextlib import closing
        job = self.job("original")
        drive._close(self.root, job, "done")
        with closing(drive._db(self.root)) as db, db:
            db.execute("UPDATE jobs SET title='原始标题' WHERE id='original'")
        claimed = int(datetime.fromisoformat(drive.get(self.root, "original")["created"]).timestamp()) * 1000
        path = self.root / "host.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("CREATE TABLE sessions(id,list_preview,hidden_at,last_activity_at);"
                             "CREATE TABLE schedules(id,name); CREATE TABLE schedule_runs(session_id,schedule_id,fired_at,finished_at);")
            db.execute("INSERT INTO schedules VALUES(1,?)", (local_sessions.schedule_name(self.root),))
            for sid, preview in [("one", "小清 #12 原始标题 已交付"), ("two", "小清 #12 原始标题 修改")]:
                db.execute("INSERT INTO sessions VALUES(?,?,NULL,?)", (sid, preview, claimed + 1000))
                db.execute("INSERT INTO schedule_runs VALUES(?,1,?,?)", (sid, claimed - 1000, claimed + 1000))
        with patch.object(local_sessions, "_cindy_db", return_value=path):
            self.assertFalse(sessions.by_item(self.root, recover=local_sessions.recover_cindy)["rec12"][0]["can_open"])
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE sessions SET list_preview='小清 #99 另一件事' WHERE id='two'")
            local_sessions._last_recovery.pop(self.root)
            self.assertEqual(sessions.by_item(self.root, recover=local_sessions.recover_cindy)["rec12"][0]["link"], "cindy://session/one")
        self.assertEqual(sessions._job(self.root, "original")["session"], "one")

    def test_legacy_marker_is_saved_and_never_follows_a_later_round(self):
        import os
        from datetime import datetime
        self.job("legacy", "本机 GPT")
        job = drive.get(self.root, "legacy")
        drive._close(self.root, job, "done")
        marker = self.root / ".thread"
        marker.write_text("first-thread")
        claimed = datetime.fromisoformat(job["created"]).timestamp()
        os.utime(marker, (claimed, claimed))
        self.assertEqual(sessions.by_item(self.root)["rec12"][0]["session"], "first-thread")
        marker.write_text("unrelated-later-thread")
        os.utime(marker, (claimed+1000, claimed+1000))
        self.assertEqual(sessions._job(self.root, "legacy")["session"], "first-thread")
        self.job("unknown", "本机 GPT")
        drive._close(self.root, drive.get(self.root, "unknown"), "done")
        self.assertIsNone(next(s for s in sessions.by_item(self.root)["rec12"] if s["job"] == "unknown")["session"])

    def test_private_notes_visible_in_item_but_omitted_from_ai_context(self):
        thread.add(self.root, "rec12", "me", "feedback", "这条发给 AI")
        thread.add(self.root, "rec12", "me", "note", "只给我看的普通备注")
        thread.closed(self.root, "rec12", "你", "标记完成", "这段也是私人的")
        thread.add(self.root, "rec12", "system", "closed", "旧版完成备注：私有内容")
        result = drive._history_text(self.root, "rec12", limit=1)
        self.assertIn("这条发给 AI", result)
        for secret in ("普通备注", "这段也是私人的", "旧版完成备注"):
            self.assertNotIn(secret, result)
        audit = thread.closures(self.root)["rec12"]
        self.assertEqual((audit["by"], audit["note"]), ("你", "这段也是私人的"))
        self.assertTrue(audit["at"])
        self.assertTrue(any(m["kind"]=="note" for m in thread.history(self.root)["rec12"]["messages"]))


class TerminalPickTests(unittest.TestCase):
    def test_the_owners_own_terminal_comes_first(self):
        import subprocess
        from unittest.mock import patch
        from agent_matrix import sessions

        def pick(running, installed):
            fake = lambda argv, **kw: subprocess.CompletedProcess(argv, 0 if argv[-1] in running else 1)
            with patch("os.path.exists", lambda p: any(p.startswith(f"/Applications/{a}") for a in installed)):
                return sessions._terminal(fake)
        self.assertEqual(pick({"iTerm2"}, ["Tabby", "iTerm"]), "iterm")        # the one in use wins
        self.assertEqual(pick(set(), ["Tabby", "iTerm"]), "tabby")             # none running: installed one
        self.assertEqual(pick({"Tabby", "iTerm2"}, ["Tabby", "iTerm"]), "tabby")
        self.assertEqual(pick(set(), []), "terminal")                          # Apple's Terminal last


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()

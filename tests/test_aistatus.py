"""An AI that cannot be used (limit used up, sign-in expired …) is said plainly, not retried until it is over, and
cleared by its next answer; a failed turn's error text is never taken for its answer."""
from datetime import datetime, timedelta
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_matrix import activity, aistatus, thread as conversation, worker
from agent_matrix.engines import ClaudeRun, diagnose
from agent_matrix.models import Config
from agent_matrix.timeutil import TZ

LIMIT = json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your limit · resets 9:30pm (Asia/Taipei)"})


class FakeRun:
    def __init__(self, returncode=0, tail=(), error="", messages=0, timed_out=False):
        self.returncode, self.tail, self.error, self.messages, self.timed_out = returncode, list(tail), error, messages, timed_out


class Root:
    def __enter__(self):
        self.d = tempfile.TemporaryDirectory()
        root = Path(self.d.name)
        (root / "state").mkdir()
        return root

    def __exit__(self, *exc):
        self.d.cleanup()


class DiagnoseTest(unittest.TestCase):
    def test_limits_say_when_they_are_over(self):
        d = diagnose("claude", [LIMIT])
        self.assertEqual(d["kind"], "quota")
        self.assertIn("本机 Claude 的额度用完了", d["text"])
        self.assertTrue(d["until"].endswith("21:30+08:00"))
        d = diagnose("codex", [json.dumps({"type": "error", "message": "You've hit your usage limit. Try again in 1 hour 5 minutes."})])
        self.assertEqual(d["kind"], "quota")
        self.assertIn("恢复", d["text"])

    def test_other_kinds(self):
        self.assertEqual(diagnose("codex", ["unexpected status 429 Too Many Requests: Rate limit reached"])["kind"], "rate")
        self.assertEqual(diagnose("claude", ["Invalid API key · Please run /login"])["kind"], "login")
        self.assertEqual(diagnose("api", ["401 Unauthorized"])["kind"], "key")
        self.assertEqual(diagnose("api", ["API Error: 402 Insufficient Balance"])["kind"], "balance")
        self.assertEqual(diagnose("codex", ["something odd"])["kind"], "other")

    def test_a_model_the_service_does_not_have_is_named(self):
        # 11-23: every learning round failed on this and was reported as 「no learned.json」
        gone = ('unexpected status 404 Not Found: Model "gpt-6.2-astra" is not available, '
                'url: https://example.invalid/v1/responses, request id: 1')
        for name in ("codex", "api"):
            d = diagnose(name, [json.dumps({"type": "error", "message": gone})])
            self.assertEqual(d["kind"], "model")
            self.assertIn("「gpt-6.2-astra」", d["text"])
            self.assertNotIn("example.invalid", d["text"])
        self.assertEqual(diagnose("codex", ["The model `o9` does not exist"])["kind"], "model")


class ClaudeErrorResultTest(unittest.TestCase):
    def test_error_result_is_not_the_answer(self):
        with tempfile.TemporaryDirectory() as d:
            run = ClaudeRun(Config(), Path(d))
            run._event(LIMIT, None)
            self.assertFalse((Path(d) / ".last.txt").exists())
            self.assertIn("hit your limit", run.error)
            run._event(json.dumps({"type": "result", "result": "连通"}), None)
            self.assertEqual((Path(d) / ".last.txt").read_text(), "连通")


class AiStatusTest(unittest.TestCase):
    def test_kept_until_over_then_cleared_by_an_answer(self):
        with Root() as root:
            later = (datetime.now(TZ) + timedelta(hours=1)).isoformat(timespec="minutes")
            aistatus.mark(root, "claude", {"kind": "quota", "text": "本机 Claude 的额度用完了", "until": later})
            self.assertEqual(aistatus.down(root, "claude")["kind"], "quota")
            self.assertIsNone(aistatus.mark(root, "codex", {"kind": "other", "text": "x"}), "only what stops everything is kept")
            worker._check_ai(root, ClaudeRun, FakeRun())   # it answered
            self.assertIsNone(aistatus.down(root, "claude"))

    def test_over_when_its_time_has_come(self):
        with Root() as root:
            past = (datetime.now(TZ) - timedelta(minutes=1)).isoformat(timespec="minutes")
            aistatus.mark(root, "claude", {"kind": "quota", "text": "x", "until": past})
            self.assertEqual(aistatus.active(root), {})

    def test_a_limit_without_a_time_is_tried_again_later(self):
        with Root() as root:
            entry = aistatus.mark(root, "gemini", {"kind": "quota", "text": "x", "until": ""})
            self.assertGreater(datetime.fromisoformat(entry["until"]), datetime.now(TZ) + timedelta(minutes=20))


class WorkerTest(unittest.TestCase):
    def test_a_used_up_ai_stops_the_round(self):
        with Root() as root:
            with self.assertRaises(aistatus.Down) as caught:
                worker._check_ai(root, ClaudeRun, FakeRun(returncode=1, tail=[LIMIT]))
            self.assertIn("额度用完", str(caught.exception))
            self.assertEqual(aistatus.down(root, "claude")["kind"], "quota")
            worker._check_ai(root, ClaudeRun, FakeRun(returncode=0))   # it answered again
            self.assertIsNone(aistatus.down(root, "claude"))

    def test_codex_reconnecting_then_answering_is_fine(self):
        with Root() as root:
            worker._check_ai(root, ClaudeRun, FakeRun(returncode=0, error="Reconnecting... 429 Too Many Requests", messages=2))
            self.assertEqual(aistatus.active(root), {})

    def test_why_is_said_in_words(self):
        self.assertIn("额度用完", worker._why(ClaudeRun, FakeRun(returncode=1, tail=[LIMIT])))

    def test_nothing_is_sent_while_every_ai_in_use_is_out(self):
        with Root() as root:
            conversation.set_setting(root, "engine", "claude")
            later = (datetime.now(TZ) + timedelta(hours=1)).isoformat(timespec="minutes")
            aistatus.mark(root, "claude", {"kind": "quota", "text": "本机 Claude 的额度用完了，21:30 恢复", "until": later})
            with mock.patch("agent_matrix.drive.next_job") as taken:
                out = worker.run_loop(root, Config())
            taken.assert_not_called()
            self.assertEqual(out["jobs"], 0)
            self.assertIn("额度用完", out["paused"])


class FailuresTest(unittest.TestCase):
    def test_each_failure_once_with_reason_and_count_and_gone_once_it_works(self):
        with Root() as root:
            for why in ("超时了", "飞书没回", "本机 Claude 的额度用完了"):
                activity.log(root, "error", "提取聊天待办：没做成", detail=why, status="failed")
            activity.log(root, "error", "代做 check 出错", detail="飞书调用失败", status="failed")
            out = {e["what"]: e for e in activity.failures(root)}
            self.assertEqual(out["提取聊天待办"]["count"], 3)
            self.assertEqual(out["提取聊天待办"]["why"], "本机 Claude 的额度用完了")
            activity.log(root, "detect", "提取聊天待办", status="ok")
            self.assertNotIn("提取聊天待办", {e["what"] for e in activity.failures(root)})


if __name__ == "__main__":
    unittest.main()


class ModelListTest(unittest.TestCase):
    """A check made while the account is out (limit used up) learns nothing about the models: the list is kept, and the
    picker still shows that AI, saying it is out and until when."""

    def test_blocked_check_keeps_the_list(self):
        from agent_matrix import modelcheck, xiaobo_chat
        with Root() as root:
            conversation.set_setting(root, "models:claude", {"at": "11-27 18:00", "models": [{"value": "opus", "label": "Opus 5.5", "id": "claude-opus-5-5"}]})
            limit = {"ok": False, "real": "", "error": "本机 Claude 的额度用完了，21:30 恢复", "kind": "quota", "seconds": 1}
            with mock.patch.object(modelcheck, "probe", return_value=limit):
                out = modelcheck.check(root, Config(), "claude", models=None)
            self.assertEqual([m["value"] for m in out["models"]], ["opus"])
            self.assertEqual(out["blocked"]["kind"], "quota")
            later = (datetime.now(TZ) + timedelta(minutes=20)).isoformat(timespec="minutes")
            aistatus.mark(root, "claude", {"kind": "quota", "text": "本机 Claude 的额度用完了", "until": later})
            with mock.patch("agent_matrix.workenv.claude_binary", return_value="/bin/claude"), \
                    mock.patch("agent_matrix.workenv.codex_binary", return_value=""), mock.patch("agent_matrix.workenv.gemini_binary", return_value=""):
                got = xiaobo_chat.available(Config(), root)
            self.assertEqual(got["claude"]["models"], [["opus", "Opus 5.5"]])
            self.assertEqual(got["claude"]["down"]["kind"], "quota")

    def test_never_listed_and_out_gets_the_usual_names(self):
        from agent_matrix import modelcheck
        with Root() as root:
            limit = {"ok": False, "real": "", "error": "x", "kind": "quota", "seconds": 1}
            with mock.patch.object(modelcheck, "probe", return_value=limit):
                out = modelcheck.check(root, Config(), "claude")
            self.assertEqual([m["label"] for m in out["models"]], ["账号默认", "Opus", "Sonnet", "Haiku"])

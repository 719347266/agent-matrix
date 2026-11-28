"""A network blip is not a sign-in problem: reads are tried again, a check that failed only because the network was
down falls back on the last good one, and the owner sees one plain line, not 「机器人授权不可用」 for every step."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_matrix import activity, feishu
from agent_matrix.feishu import Feishu, FeishuError, retryable
from agent_matrix.models import Config, MatrixError

GOOD = {"ok": True, "data": {"appId": "cli_x", "identities": {
    "user": {"status": "ready", "available": True, "verified": True, "openId": "ou_me"},
    "bot": {"status": "ready", "available": True, "verified": True}}}}
DOWN = {"ok": True, "data": {"appId": "cli_x", "identities": {
    "user": {"status": "verify_failed", "available": False, "verified": False, "openId": "ou_me",
             "message": 'verify failed: Get "https://open.feishu.cn/x": net/http: TLS handshake timeout'},
    "bot": {"status": "verify_failed", "available": False, "verified": False,
            "message": 'Post "https://accounts.feishu.cn/oauth/v3/token": dial tcp: i/o timeout'}}}}
REVOKED = {"ok": True, "data": {"appId": "cli_x", "identities": {
    "user": {"status": "ready", "available": True, "verified": True, "openId": "ou_me"},
    "bot": {"status": "verify_failed", "available": False, "verified": False, "message": "invalid app secret"}}}}


def runner(*answers):
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        a = answers[min(len(seen) - 1, len(answers) - 1)]
        if isinstance(a, Exception):
            raise a
        return SimpleNamespace(returncode=0 if a.get("ok", True) else 1, stdout=json.dumps(a), stderr="")
    run.seen = seen
    return run


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def client(self, run):
        c = Feishu(Config(app_id="cli_x", owner_open_id="ou_me", lark_binary="lark-cli"), self.root, runner=run)
        c.retry_delays = (0, 0)
        return c

    def test_only_reads_are_sent_again(self):
        self.assertTrue(retryable(["im", "+chat-messages-list"]))
        self.assertTrue(retryable(["base", "+record-batch-update", "--dry-run"]))
        self.assertFalse(retryable(["im", "+messages-send"]))
        self.assertFalse(retryable(["base", "+record-batch-update"]))
        self.assertFalse(retryable(["api", "POST", "/open-apis/x"]))

    def test_a_read_cut_by_the_network_is_tried_again(self):
        run = runner(subprocess.TimeoutExpired("lark-cli", 60), {"ok": True, "data": {"items": [1]}})
        c = self.client(run)
        self.assertEqual(c._exec(["im", "+chat-messages-list", "--chat-id", "oc"]), {"items": [1]})
        self.assertEqual(len(run.seen), 2)

    def test_a_send_is_not_repeated(self):
        run = runner(subprocess.TimeoutExpired("lark-cli", 60), {"ok": True, "data": {}})
        with self.assertRaises(FeishuError) as caught:
            self.client(run)._exec(["im", "+messages-send", "--user-id", "ou_me"])
        self.assertEqual(len(run.seen), 1)
        self.assertIn("网络不稳", str(caught.exception))

    def test_a_check_failed_by_the_network_uses_the_last_good_one(self):
        feishu._GOOD.clear()
        c = self.client(runner(GOOD, DOWN))
        self.assertTrue(c.auth()["bot"]["verified"])
        status = c.auth()   # the network went down: the sign-in verified a moment ago still holds
        self.assertTrue(status["bot"]["verified"])
        c.verify_owner(status)

    def test_another_program_uses_the_check_this_one_passed(self):
        feishu._GOOD.clear()
        self.client(runner(GOOD)).auth()   # one program verifies…
        self.assertTrue((self.root / "state/feishu-auth-ok.json").is_file())
        feishu._GOOD.clear()               # …another one starts with nothing in memory and the network down
        status = self.client(runner(DOWN)).auth()
        self.assertTrue(status["bot"]["verified"])
        self.assertEqual(list((self.root / "state").glob("*.tmp")), [], "nothing half-written left behind")

    def test_without_a_good_one_it_says_network_not_sign_in(self):
        feishu._GOOD.clear()
        c = self.client(runner(DOWN))
        with self.assertRaises(FeishuError) as caught:
            c.verify_owner(c.auth())
        self.assertEqual(caught.exception.code, "network")
        self.assertNotIn("授权不可用", str(caught.exception))

    def test_a_real_sign_in_problem_is_still_said(self):
        feishu._GOOD.clear()
        c = self.client(runner(REVOKED))
        with self.assertRaisesRegex(MatrixError, "机器人授权不可用"):
            c.verify_owner(c.auth())

    def test_blips_in_many_steps_are_one_line(self):
        activity.log(self.root, "error", "代做 check 出错", detail="飞书调用失败（timeout）（网络不稳，下一轮自动再试）；已停止", status="failed")
        activity.log(self.root, "error", "本机 Claude领活出错", detail="飞书调用失败（network）（网络不稳，下一轮自动再试）；已停止", status="failed")
        lines = activity.failures(self.root)
        self.assertEqual([e["what"] for e in lines], ["飞书暂时连不上"])
        self.assertEqual(lines[0]["count"], 2)

    def test_502_and_storage_errors_retry_and_fallback_to_last_good_auth(self):
        # 502 on read is retried automatically
        err_502 = {"ok": False, "error": {"code": "502", "message": "502 Bad Gateway"}}
        run = runner(err_502, {"ok": True, "data": {"items": [42]}})
        c = self.client(run)
        self.assertEqual(c._exec(["im", "+chat-messages-list", "--chat-id", "oc"]), {"items": [42]})
        self.assertEqual(len(run.seen), 2)
        # Transient storage/keychain error during auth() falls back to last-good cached auth
        feishu._GOOD.clear()
        err_storage = {"ok": False, "error": {"code": "storage", "message": "keychain temporarily locked"}}
        c2 = self.client(runner(GOOD, err_storage, err_storage, err_storage))
        self.assertTrue(c2.auth()["bot"]["verified"])
        status = c2.auth()
        self.assertTrue(status["bot"]["verified"])
        c2.verify_owner(status)

    def test_recovered_beat_auto_clears_prior_failure(self):
        activity.log(self.root, "error", "会议检查出错", detail="FeishuError: 飞书调用失败（502）", status="failed")
        self.assertEqual(len(activity.failures(self.root)), 1)
        # Once 会议检查 heartbeat succeeds strictly after the failure, the stale alert disappears
        activity.beat(self.root, "会议检查", "待处理 0 场")
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.root / "state/activity.db")) as db:
            db.execute("UPDATE beats SET at = '2099-01-01T00:00:00+08:00' WHERE component = '会议检查'")
            db.commit()
        self.assertEqual(activity.failures(self.root), [])


if __name__ == "__main__":
    unittest.main()

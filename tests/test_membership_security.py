"""会员凭证的轻量防篡改：公钥内置、文件被改、账号/设备不匹配、时钟回拨、本机计数被删后由服务器补回。"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

try:
    from test_cloudaccount import FakeCloud, credential, PUB, SEED, _b64   # unittest discover -s tests
except ImportError:
    from tests.test_cloudaccount import FakeCloud, credential, PUB, SEED, _b64
from agent_matrix import cloudaccount as ca, membership, trust
from agent_matrix.models import Config


class Security(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cloud = FakeCloud()
        self.addCleanup(self.cloud.stop)
        self.config = Config(cloud_cn_url=self.cloud.url, meeting_watch_enabled=False, chat_watch_enabled=False, feishu_tasks_enabled=False)
        self.cloud.plan = "pro"
        ca.start_login(self.root, self.config, "cn", "feishu")
        for f in self.cloud.flows.values():
            f["done"] = True
        ca.poll_login(self.root)
        ca.sync(self.root)

    def held(self):
        return json.loads((self.root / "state/cloud/entitlement.json").read_text())

    def test_pro_works_and_everything_goes_through_one_entry(self):
        self.assertTrue(membership.can(self.root, "wechat"))
        self.assertTrue(membership.can(self.root, "unlimited_sources"))
        self.assertFalse(membership.can(self.root, "something_else"))
        self.assertEqual(membership.integrity(self.root), "")

    def test_editing_the_credential_file_gives_the_free_plan(self):
        h = self.held()
        head, body, sig = h["credential"].split(".")
        claims = json.loads(ca._b64(body))
        claims["plan"] = "pro"
        claims["limits"]["max_sources"] = None
        forged = f"{head}.{_b64(json.dumps(claims).encode())}.{sig}"
        (self.root / "state/cloud/entitlement.json").write_text(json.dumps({**h, "credential": forged}))
        self.assertEqual(membership.integrity(self.root), "tampered")
        self.assertFalse(membership.can(self.root, "wechat"))
        self.assertEqual(membership.limits(self.root)["max_sources"], 2)

    def test_a_key_that_is_not_built_in_is_refused_even_if_pinned(self):
        os.environ.pop("SUPERLIST_TRUSTED_KEYS")
        try:
            self.assertEqual(membership.integrity(self.root), "untrusted_key", "pinned.json holds a key that is not built in")
            self.assertFalse(membership.can(self.root, "wechat"))
        finally:
            os.environ["SUPERLIST_TRUSTED_KEYS"] = PUB.hex()

    def test_built_in_key_is_the_running_account_service_key(self):
        self.assertTrue(trust.trusted("832403724eda572dbfe3a77d18be70aba72ac069940a92a6b62ad48b6ce3514f"))
        os.environ.pop("SUPERLIST_TRUSTED_KEYS")
        try:
            self.assertFalse(trust.trusted(PUB.hex()), "a test key is not trusted unless added on purpose")
        finally:
            os.environ["SUPERLIST_TRUSTED_KEYS"] = PUB.hex()

    def test_another_account_or_computer_credential_is_a_mismatch(self):
        acc = ca.account(self.root)
        now = time.time()
        other = credential({"type": "entitlement", "aud": "superlist-desktop-entitlement", "sub": "someone-else", "device_id": acc["device_id"],
                            "iss": "superlist:cn", "plan": "pro", "limits": {}, "iat": now, "exp": now + 86400})
        (self.root / "state/cloud/entitlement.json").write_text(json.dumps({"credential": other, "user_id": acc["user_id"]}))
        self.assertEqual(membership.integrity(self.root), "mismatch")
        self.assertFalse(membership.can(self.root, "wechat"))

    def test_turning_the_clock_back_does_not_keep_pro_alive(self):
        self.assertTrue(membership.can(self.root, "wechat"))
        exp = ca.entitlement(self.root)["exp"]
        # a week and a day on the clock: the credential ran out, and this computer noted that it got there
        ca._write(self.root, "clock.json", {"t": exp + 86400})
        self.assertFalse(membership.can(self.root, "wechat"), "clock turned back behind a time already reached")
        self.assertEqual(membership.integrity(self.root), "clock")
        # the clock was only a little off (sleep, sync): no harm
        ca._write(self.root, "clock.json", {"t": time.time() + 120})
        self.assertTrue(membership.can(self.root, "wechat"))

    def test_the_servers_count_comes_back_after_local_files_are_deleted(self):
        membership.record_auto(self.root, 7)
        membership.report(self.root, self.config)
        (self.root / "state/cloud/membership.json").unlink()
        self.assertEqual(membership.used(self.root), 0)
        membership.report(self.root, self.config)
        self.assertEqual(membership.used(self.root), 7)


if __name__ == "__main__":
    unittest.main()

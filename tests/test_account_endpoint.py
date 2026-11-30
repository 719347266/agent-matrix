import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import config, cloudaccount, legacy_account, trust


class AccountEndpointTests(unittest.TestCase):
    def test_fresh_explicit_and_legacy_settings(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"SUPERLIST_CLOUD_CN": ""}):
            root = Path(d)
            p = root / "config.yaml"
            self.assertEqual(cloudaccount.servers(config.load(p)), {"global": "https://sg.hyperlist.top"})
            p.write_text("cloud_cn_url: https://hyperlist.replog.top\n")
            self.assertEqual(cloudaccount.servers(config.load(p)), {"global": "https://sg.hyperlist.top"})
            original = 'unrelated: example\ncloud_cn_url: http://127.0.0.1:48020\n'
            p.write_text(original)
            self.assertEqual(legacy_account.update(root), "choose")
            self.assertEqual(p.read_text(), original)
            folder = root / "state/cloud"
            folder.mkdir(parents=True)
            account = folder / "account.json"
            account.touch()
            self.assertEqual(legacy_account.update(root, True), "keep")
            account.unlink()
            self.assertEqual(legacy_account.update(root, True), "updated")
            self.assertIn("unrelated: example", p.read_text())
            self.assertEqual(legacy_account.update(root), "keep")
            for custom in ("http://localhost:4000", "https://example.org"):
                p.write_text("cloud_cn_url: " + custom)
                self.assertEqual(legacy_account.update(root, True), "keep")
                self.assertEqual(cloudaccount.servers(config.load(p))["cn"], custom)
    def test_remote_service_rejects_local_development_key(self):
        for key in trust.DEV_KEYS:
            self.assertFalse(trust.trusted(key, "https://hyperlist.replog.top"))
            self.assertTrue(trust.trusted(key, "http://127.0.0.1:48020"))

"""Mac 内测包构建脚本：包里不许带用户数据、密钥、令牌。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import mac_bundle  # noqa: E402


class ProtectionSwitch(unittest.TestCase):
    def test_the_official_build_protects_by_default_and_tests_can_opt_out(self):
        from unittest import mock
        with mock.patch.object(mac_bundle, "build") as build:
            mac_bundle.main(["build", "--out", "/tmp/x"])
            self.assertTrue(build.call_args.kwargs["protect"])
            mac_bundle.main(["build", "--out", "/tmp/x", "--allow-unprotected"])
            self.assertFalse(build.call_args.kwargs["protect"])


class ScanTests(unittest.TestCase):
    def make(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "x.app"
        for name, data in files.items():
            p = root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        return root

    def test_clean_package_passes(self):
        mac_bundle.scan(self.make({"Contents/Resources/site/agent_matrix/accounts.py": b"x = 1\n", "Contents/Resources/default-config.yaml": b"cloud_cn_url: http://127.0.0.1:48020\n"}))

    def test_user_data_and_keys_are_refused(self):
        for name in ("state/state.db", "AuthKey_X.p8", "local.env", "config.yaml", "k.key", "accounts.db"):
            with self.subTest(name), self.assertRaises(SystemExit):
                mac_bundle.scan(self.make({"Contents/Resources/" + name: b"x"}))

    def test_a_private_key_or_token_inside_a_text_file_is_refused(self):
        for body in (b"-----BEGIN PRIVATE KEY-----\nabc", b"smtp_password: hunter2hunter2", b"token xoxb-1234567890-abcdefghij", b"sk-" + b"a" * 30):
            with self.subTest(body[:12]), self.assertRaises(SystemExit):
                mac_bundle.scan(self.make({"Contents/Resources/site/m.py": body}))

    def test_the_bundle_never_claims_to_be_a_distribution_build(self):
        src = (Path(mac_bundle.__file__)).read_text()
        self.assertIn("不是 Developer ID 公证包，不能对外分发", src)


if __name__ == "__main__":
    unittest.main()

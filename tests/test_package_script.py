import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("package_script", Path(__file__).resolve().parents[1] / "tools/package.py")
pkg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pkg)


class OutputFolder(unittest.TestCase):
    def test_new_version_goes_to_plain_folder(self):
        root = Path(tempfile.mkdtemp())
        self.assertEqual(pkg.output_dir(root, "0.5.0", "abc1234"), root / "超级清单-0.5.0")

    def test_same_commit_reuses_its_folder(self):
        root = Path(tempfile.mkdtemp())
        (root / "超级清单-0.5.0").mkdir()
        (root / "超级清单-0.5.0/校验值.txt").write_text("提交：abc1234（abc1234ff）\n", encoding="utf-8")
        self.assertEqual(pkg.output_dir(root, "0.5.0", "abc1234"), root / "超级清单-0.5.0")

    def test_other_commit_never_overwrites_a_delivered_package(self):
        root = Path(tempfile.mkdtemp())
        (root / "超级清单-0.5.0").mkdir()
        (root / "超级清单-0.5.0/校验值.txt").write_text("提交：fff0000（fff0000aa）\n", encoding="utf-8")
        self.assertEqual(pkg.output_dir(root, "0.5.0", "abc1234"), root / "超级清单-0.5.0-abc1234")
        bare = Path(tempfile.mkdtemp())   # 以前手工放的包，没有记录
        (bare / "超级清单-0.5.0").mkdir()
        self.assertEqual(pkg.output_dir(bare, "0.5.0", "abc1234"), bare / "超级清单-0.5.0-abc1234")

    def test_local_account_service_is_recognised(self):
        for bad in ("http://127.0.0.1:48020", "http://localhost:48020", '{"cloud_cn_url": "http://0.0.0.0:1"}'):
            self.assertTrue(pkg.LOCAL_ACCOUNT.search(bad), bad)
        self.assertFalse(pkg.LOCAL_ACCOUNT.search('{"cloud_cn_url": "https://sg.hyperlist.top"}'))
        self.assertFalse(pkg.LOCAL_ACCOUNT.search("{}"))


class DmgCheck(unittest.TestCase):
    def mounted(self, extra, bundle_id="com.agent-matrix.monitor", calls=None):
        """verify_dmg against a fake mounted dmg holding a protected app plus `extra` files."""
        import plistlib
        from unittest import mock

        def run(*args, **kwargs):
            if calls is not None:
                calls.append(args)
            if args[:2] == ("hdiutil", "attach"):
                app = Path(args[-2]) / "超级清单.app"
                site = app / "Contents/Resources/site/agent_matrix"
                (site / "prompts").mkdir(parents=True)
                (site / "__init__.pyc").write_bytes(b"")
                (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.5.0", "SuperListBuildCommit": "abc1234",
                                                                          "CFBundleIdentifier": bundle_id}))
                for name, data in extra.items():
                    (site / name).parent.mkdir(parents=True, exist_ok=True)
                    (site / name).write_bytes(data)
            return ""
        with mock.patch.object(pkg, "run", side_effect=run):
            pkg.verify_dmg(Path("x.dmg"), "0.5.0", "abc1234ff", None)

    def test_a_release_with_the_developer_sign_in_is_stopped(self):
        self.mounted({"app/ui/main.js": b"console.log(1)"})
        for leak in ({"app/ui/devlogin.js": b"/* */"}, {"app/ui/onboarding.js": "使用专用账号登录".encode()},
                     {"cloudaccount.pyc": b"\x00/v1/auth/password/login\x00"}):
            with self.assertRaises(pkg.Stop) as stopped:
                self.mounted(leak)
            self.assertIn("开发者账号", str(stopped.exception))


class ReleaseId(unittest.TestCase):
    """只有正式安装包用 com.agent-matrix.monitor；打包时留在工作目录、挂载点里的副本不留在系统的 App 登记里。"""

    def test_a_dmg_whose_app_is_not_the_release_id_is_stopped(self):
        with self.assertRaises(pkg.Stop) as stopped:
            DmgCheck().mounted({}, bundle_id="com.agent-matrix.monitor.test")
        self.assertIn("App ID", str(stopped.exception))

    def test_the_mounted_copy_is_taken_off_the_list_of_apps(self):
        from unittest import mock

        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            lsregister = Path(tmp) / "lsregister"
            lsregister.touch()
            with mock.patch.object(pkg, "LSREGISTER", str(lsregister)):
                DmgCheck().mounted({}, calls=calls)
        detach = next(c for c in calls if c[:2] == ("hdiutil", "detach"))
        unregister = (str(lsregister), "-u", detach[2] / "超级清单.app")
        self.assertEqual([c for c in calls if c[0] == str(lsregister)], [unregister])
        self.assertLess(calls.index(unregister), calls.index(detach))

    def test_the_release_build_asks_for_the_release_id_and_forgets_its_work_copy(self):
        src = (Path(__file__).resolve().parents[1] / "tools/package.py").read_text(encoding="utf-8")
        mac = src[src.index("def mac("):src.index("def verify_dmg(")]
        self.assertIn('"build", "--out", out, "--release"', mac)
        self.assertIn("forget(app, log)", mac)


if __name__ == "__main__":
    unittest.main()

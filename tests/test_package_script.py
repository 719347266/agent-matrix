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


if __name__ == "__main__":
    unittest.main()

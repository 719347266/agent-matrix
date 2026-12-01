"""安装包保护：字节码替代源码、提示词加密、保护后程序仍能导入并读到提示词；检查能抓到遗漏。"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("protect", ROOT / "tools" / "protect.py")
protect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(protect)


class Protect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pkg = Path(cls.tmp.name) / "site" / "agent_matrix"
        shutil.copytree(ROOT / "src" / "agent_matrix", cls.pkg, ignore=shutil.ignore_patterns("__pycache__"))
        talk = cls.pkg / "prompts" / "talk.md"
        cls.plain = talk.read_text(encoding="utf-8")
        talk.write_text(cls.plain, encoding="utf-8", newline="\r\n")  # Windows checkout, on every test host
        protect.build(cls.pkg)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_no_source_and_no_plain_prompts_left(self):
        self.assertEqual(protect.problems(self.pkg.parent), [])
        self.assertFalse(list(self.pkg.rglob("*.py")))
        self.assertFalse(list((self.pkg / "prompts").rglob("*.md")))
        self.assertTrue((self.pkg / "prompts" / "talk.md.enc").is_file())
        self.assertNotIn("本人".encode(), (self.pkg / "prompts" / "talk.md.enc").read_bytes())
        self.assertEqual(protect.check(self.pkg.parent), 0)

    def test_the_protected_package_runs_and_reads_its_prompts(self):
        code = ("import agent_matrix.membership, agent_matrix.assist, agent_matrix.listen, agent_matrix.app\n"
                "from agent_matrix import promptfile\n"
                "print(promptfile.read('/nonexistent', 'talk.md'))\n"
                "print('PRODUCT', len(promptfile.read('/nonexistent', 'product/ai.md')))\n"
                "print('NAMES', len(promptfile.names()))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             env={**os.environ, "PYTHONPATH": str(self.pkg.parent), "PYTHONDONTWRITEBYTECODE": "1"}, cwd=self.tmp.name)
        self.assertEqual(out.returncode, 0, out.stderr[-800:])
        self.assertIn(self.plain.strip()[:40], out.stdout)
        self.assertIn("PRODUCT", out.stdout)
        self.assertFalse(list(self.pkg.rglob("*.py")), "running it did not bring the source back")

    def test_check_catches_what_was_left(self):
        with tempfile.TemporaryDirectory() as d:
            leak = Path(d) / "Contents" / "agent_matrix"
            (leak / "prompts").mkdir(parents=True)
            (leak / "x.py").write_text("print(1)")
            (leak / "prompts" / "talk.md").write_text("plain")
            got = protect.problems(Path(d))
            self.assertEqual(len(got), 2)
            self.assertEqual(protect.check(Path(d)), 1)

    def test_the_developer_sign_in_never_reaches_a_release(self):
        self.assertFalse((self.pkg / "devlogin.pyc").exists() or (self.pkg / "devlogin.py").exists())
        self.assertFalse((self.pkg / "app/ui/devlogin.js").exists())
        self.assertEqual(protect.dev_problems(self.pkg), [], "no words of it and no server call anywhere in the package")
        self.assertTrue((ROOT / "src/agent_matrix/devlogin.py").is_file(), "the source checkout keeps it for developers")
        with tempfile.TemporaryDirectory() as directory:
            pkg = Path(directory) / "agent_matrix"
            shutil.copytree(self.pkg, pkg)
            shutil.copy(ROOT / "src/agent_matrix/app/ui/devlogin.js", pkg / "app/ui/devlogin.js")
            (pkg / "app/ui/extra.js").write_text("api('/api/cloud',{op:'password_login'})", encoding="utf-8")
            (pkg / "leak.pyc").write_bytes("x = '专用账号'".encode("utf-8"))
            got = protect.problems(pkg.parent)
            self.assertIn("开发版专用文件：app/ui/devlogin.js", got)
            self.assertIn("开发者账号入口（password_login）：app/ui/extra.js", got)
            self.assertIn("开发者账号入口（专用账号）：leak.pyc", got)
            self.assertEqual(protect.check(pkg.parent), 1, "the build stops")
            protect.strip_dev_only(pkg)
            self.assertFalse((pkg / "app/ui/devlogin.js").exists())

    def test_missing_imported_ui_module_fails_the_bundle_check(self):
        with tempfile.TemporaryDirectory() as directory:
            pkg = Path(directory) / "agent_matrix"
            shutil.copytree(self.pkg / "app", pkg / "app")
            (pkg / "__init__.pyc").touch()
            (pkg / "app/ui/chat.js").unlink()
            self.assertIn("缺少页面资源：chat.js", protect.problems(pkg.parent))

    def test_encryption_round_trip_and_tamper(self):
        from agent_matrix import promptcrypt
        k = b"k" * 32
        blob = promptcrypt.encrypt(k, "提示词 text".encode())
        self.assertEqual(promptcrypt.decrypt(k, blob).decode(), "提示词 text")
        with self.assertRaises(ValueError):
            promptcrypt.decrypt(k, blob[:-1] + bytes([blob[-1] ^ 1]))
        with self.assertRaises(ValueError):
            promptcrypt.decrypt(b"x" * 32, blob)


if __name__ == "__main__":
    unittest.main()

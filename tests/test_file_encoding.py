"""A bulk rewrite (like the rename to 小清) once put a second byte-order mark at the top of the Windows scripts:
PowerShell then no longer sees `param(...)` as the first line and the installer build fails. Every file starts with at
most one."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FileEncodingTest(unittest.TestCase):
    def test_no_file_starts_with_two_byte_order_marks(self):
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
        bad = [f for f in files if f and (ROOT / f).is_file() and (ROOT / f).read_bytes()[:6] == b"\xef\xbb\xbf" * 2]
        self.assertEqual(bad, [])

    def test_powershell_scripts_start_with_comments_or_param(self):
        for path in (ROOT / "windows").glob("*.ps1"):
            first = path.read_bytes().removeprefix(b"\xef\xbb\xbf").lstrip()[:1]
            self.assertIn(first, (b"#", b"p", b"P", b"<", b"$", b"["), path.name)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_matrix import winruntime


class RuntimeCheckTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = self.root / "python"
        self.runtime.mkdir()
        (self.root / "BUILD.json").write_text("{}")
        for name in winruntime.FILES:
            (self.runtime / name).write_bytes(name.encode())
        winruntime.make_repair_archive(self.runtime)
        self.exe = str(self.runtime / "pythonw.exe")

    def test_repairs_and_rechecks_only_bundled_files(self):
        for name in winruntime.FILES[:2]:
            (self.runtime / name).unlink()
        (self.runtime / winruntime.FILES[2]).write_bytes(b"broken")
        def probe():
            return [n for n in winruntime.FILES if not (self.runtime / n).is_file()
                    or (self.runtime / n).read_bytes() != n.encode()]
        with patch.object(winruntime.sys, "executable", self.exe), patch.object(winruntime, "problems", side_effect=probe):
            self.assertEqual(winruntime.check(), [])

    def test_failed_recheck_or_unreadable_archive_is_reported(self):
        with patch.object(winruntime.sys, "executable", self.exe), patch.object(winruntime, "problems", return_value=["ssl"]):
            self.assertEqual(winruntime.check(), ["ssl"])
            (self.root / winruntime.ARCHIVE).write_bytes(b"bad zip")
            self.assertIn("ssl", winruntime.check())

    def test_external_python_is_never_repaired(self):
        (self.root / "BUILD.json").unlink()
        (self.runtime / "_ssl.pyd").unlink()
        with patch.object(winruntime.sys, "executable", self.exe), patch.object(winruntime, "problems", return_value=["ssl"]):
            self.assertEqual(winruntime.check(), ["ssl"])
            self.assertFalse((self.runtime / "_ssl.pyd").exists())

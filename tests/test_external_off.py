"""「AI 提示词驱动」已停用：外部 AI 的入口命令和页面接口默认不对外（XINXIANG_ALLOW_EXTERNAL=1 仅供开发调试）。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from agent_matrix import drive, app


class Off(unittest.TestCase):
    def test_cli_entries_for_external_ais_refuse(self):
        with mock.patch.dict(os.environ, {"XINXIANG_ALLOW_EXTERNAL": "0"}):
            with tempfile.TemporaryDirectory() as d:
                for cmd in ("hello", "next", "guide", "wake-hook", "handoff"):
                    out = io.StringIO()
                    with redirect_stdout(out):
                        rc = drive.main([cmd, "--config", str(Path(d) / "config.yaml")])
                    self.assertEqual(rc, 1, cmd)
                    self.assertFalse(json.loads(out.getvalue())["ok"])

    def test_page_gets_no_driver_data_and_builtin_ai_stays_on(self):
        with mock.patch.dict(os.environ, {"XINXIANG_ALLOW_EXTERNAL": "0"}):
            self.assertFalse(app.aidrivers_external())


if __name__ == "__main__":
    unittest.main()

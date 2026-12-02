"""Windows：通知只用系统 toast；点通知打开那件事；托盘只发后台排好的通知，每条一次。"""
import base64
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_matrix import wintoast


class Toast(unittest.TestCase):
    def test_xml_is_escaped_and_a_click_opens_the_item(self):
        xml = wintoast.toast_xml('合同 <A&B> "急"', "AI 交付了，等你验收", "item-12")
        self.assertIn('activationType="protocol" launch="hyperlist://open/item-12"', xml)
        self.assertIn("合同 &lt;A&amp;B&gt; \"急\"", xml)
        self.assertIn("<text>AI 交付了，等你验收</text>", xml)

    def test_only_known_targets_open(self):
        self.assertEqual(wintoast.target_of("hyperlist://open/item-12"), "item-12")
        self.assertEqual(wintoast.target_of("hyperlist://open/inbox"), "inbox")
        for bad in ("hyperlist://open/item-12;calc", "hyperlist://evil/item-1", "http://open/item-1", "hyperlist://open/../x", ""):
            self.assertEqual(wintoast.target_of(bad), "list", bad)

    def test_sent_through_the_system_with_this_apps_name(self):
        calls = []

        def run(args, **kw):
            calls.append((args, kw))
            return subprocess.CompletedProcess(args, 0)
        self.assertEqual(wintoast.show("报销", "卡住了，要你处理", "item-3", run=run), "toast")
        args, kw = calls[0]
        self.assertEqual(args[0], "powershell.exe")
        script = args[-1]
        self.assertIn(f"CreateToastNotifier('{wintoast.APP_ID}')", script)
        sent = base64.b64decode(re.search(r"FromBase64String\('([^']+)'\)", script).group(1)).decode("utf-8")
        self.assertIn("<text>报销</text>", sent, "Chinese goes through as UTF-8, not the console code page")
        self.assertEqual(kw["creationflags"], wintoast.NO_WINDOW)

    def test_falls_back_to_the_tray_balloon_when_the_toast_cannot_be_sent(self):
        shown = []
        fail = lambda args, **kw: subprocess.CompletedProcess(args, 1)
        self.assertEqual(wintoast.show("标题", "正文", run=fail, fallback=lambda t, b: shown.append((t, b))), "balloon")
        self.assertEqual(wintoast.show("开发版", "从源码跑", installed=False, fallback=lambda t, b: shown.append((t, b))), "balloon")
        self.assertEqual(shown, [("标题", "正文"), ("开发版", "从源码跑")])


class TrayNotifications(unittest.TestCase):
    def tray(self, root):
        from agent_matrix import tray
        t = tray.Tray.__new__(tray.Tray)
        t.root, t.seen_path, t.last_seen, t.sent = Path(root), Path(root) / "state/tray.json", 0, []
        t.toast = lambda x: t.sent.append((x["title"], x.get("body"), x.get("target")))
        (Path(root) / "state").mkdir()
        return t

    def test_each_queued_notification_once_and_nothing_old_on_first_run(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = self.tray(tmp.name)
        old = [{"id": 1, "title": "旧的", "body": "x", "target": "item-1"}]
        t.notify_new(old)
        self.assertEqual(t.sent, [], "first run learns where the list stands")
        new = old + [{"id": 2, "title": "报销", "body": "卡住了，要你处理", "target": "item-3"}]
        t.notify_new(new)
        t.notify_new(new)
        self.assertEqual(t.sent, [("报销", "卡住了，要你处理", "item-3")])

    def test_many_at_once_become_one(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = self.tray(tmp.name)
        t.notify_new([{"id": 1, "title": "起点", "body": "", "target": "list"}])
        t.notify_new([{"id": i, "title": f"事{i}", "body": "", "target": f"item-{i}"} for i in range(2, 8)])
        self.assertEqual(t.sent, [("超级清单 · 6 条新动态", "事2、事3、事4 等", "list")])

    def test_a_tray_on_a_temporary_data_folder_never_notifies(self):
        from agent_matrix import tray
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = tray.Tray.__new__(tray.Tray)
        t.root = Path(tmp.name)
        with patch("agent_matrix.wintoast.show") as shown:
            t.toast({"title": "测试", "body": "不该弹", "target": "list"})
        shown.assert_not_called()

    def test_the_tray_reads_the_notification_queue_not_the_activity_log(self):
        from agent_matrix import tray
        src = Path(tray.__file__).read_text(encoding="utf-8")
        self.assertIn('(s.get("alerts") or {}).get("items")', src)
        self.assertNotIn('"prework": "AI 有进展"', src)


class OpenFromNotification(unittest.TestCase):
    def test_a_clicked_notification_opens_the_item_in_the_window(self):
        from agent_matrix import winclient
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake_sys = SimpleNamespace(flags=SimpleNamespace(utf8_mode=1), argv=["x"], executable=sys.executable, stdout=sys.stdout)
        opened = []
        with patch.object(winclient, "sys", fake_sys), patch.object(winclient, "data_root", return_value=Path(tmp.name)), \
                patch.object(winclient, "url_of", return_value="http://127.0.0.1:47865/"), \
                patch.object(winclient, "open_window", side_effect=opened.append), patch.dict(os.environ, {}):
            self.assertEqual(winclient.main(["--open", "hyperlist://open/item-12"]), 0)
            self.assertEqual(winclient.main(["--open", "hyperlist://open/list"]), 0)
            self.assertEqual(winclient.main(["--open", "hyperlist://open/item-1&calc"]), 0)
        self.assertEqual(opened, ["http://127.0.0.1:47865/#item-12", "http://127.0.0.1:47865/", "http://127.0.0.1:47865/"])

    def test_the_installer_registers_the_name_and_the_link(self):
        iss = (Path(__file__).resolve().parents[1] / "windows" / "installer.iss").read_text(encoding="utf-8-sig")
        self.assertIn(f'AppUserModelID: "{wintoast.APP_ID}"', iss)
        self.assertIn(r'Subkey: "Software\Classes\hyperlist\shell\open\command"', iss)
        self.assertIn("agent_matrix.winclient --open", iss)


if __name__ == "__main__":
    unittest.main()

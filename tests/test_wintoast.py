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
from unittest.mock import Mock, patch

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

    def test_a_failed_system_toast_is_not_reported_as_delivered(self):
        for run in (Mock(return_value=subprocess.CompletedProcess([], 1)), Mock(side_effect=OSError)):
            self.assertEqual(wintoast.show("标题", "正文", run=run), "")
            run.assert_called_once()


class TrayNotifications(unittest.TestCase):
    def tray(self, root):
        from agent_matrix import tray
        t = tray.Tray.__new__(tray.Tray)
        t.root, t.seen_path, t.last_seen, t.sent = Path(root), Path(root) / "state/tray.json", None, []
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

    def test_each_backend_notice_keeps_its_title_and_target_after_an_empty_first_poll(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = self.tray(tmp.name)
        t.notify_new([])
        notices = [{"id": i, "title": f"事{i}", "body": f"正文{i}", "target": f"item-{i}"} for i in range(1, 7)]
        t.notify_new(notices)
        t.notify_new(notices)
        self.assertEqual(t.sent, [(n["title"], n["body"], n["target"]) for n in notices])

    def test_a_tray_on_a_temporary_data_folder_never_notifies(self):
        from agent_matrix import tray
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = tray.Tray.__new__(tray.Tray)
        t.root = Path(tmp.name)
        t.icon, t.refresh = Mock(), Mock()
        with patch.object(tray.sys, "platform", "win32"), patch("agent_matrix.wintoast.show") as shown, \
                patch.object(tray.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="已处理")):
            t.toast({"title": "测试", "body": "不该弹", "target": "list"})
            t.command("1 完成")(None, None)
        shown.assert_not_called()
        t.icon.notify.assert_not_called()
        t.refresh.assert_called_once()

    def test_windows_only_delivers_installed_toasts_and_preserves_the_item_link(self):
        from agent_matrix import permissions, tray
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            temp = base / "Temp"
            t = tray.Tray.__new__(tray.Tray)
            t.root, t.icon = base / "TempProjects", Mock()
            notice = {"title": "报销", "body": "等你验收", "target": "item-3"}
            with patch.object(tray.sys, "platform", "win32"), patch.object(tempfile, "gettempdir", return_value=str(temp)), \
                    patch.object(permissions, "install_dir_windows") as installed, patch.object(wintoast, "show", return_value="") as show:
                for directory in (None, temp / "test-install"):
                    installed.return_value = directory
                    t.toast(notice)
                show.assert_not_called()
                installed.return_value = base / "Programs" / "Xinxiang"
                t.toast(notice)
                show.assert_called_once_with("报销", "等你验收", "item-3")
                t.icon.notify.assert_not_called()

    def test_the_tray_reads_the_notification_queue_not_the_activity_log(self):
        from agent_matrix import tray
        with tempfile.TemporaryDirectory() as root:
            t = self.tray(root)
            t.icon = Mock()
            notice = {"id": 1, "title": "后台通知", "body": "正文", "target": "item-1"}
            alerts = {"enabled": True, "items": []}
            snapshot = {"level": "ok", "need_you": [], "headline": "正常", "alerts": alerts,
                        "notify": [{"id": 123, "title": "旧事件"}]}
            with patch.object(tray.monitor, "build", return_value=snapshot):
                t.refresh()
                alerts.update(enabled=False, items=[notice])
                t.refresh()
                self.assertEqual(t.sent, [])
                alerts["enabled"] = True
                t.refresh()
                self.assertEqual(t.sent, [("后台通知", "正文", "item-1")])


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

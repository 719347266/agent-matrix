"""系统权限：按选了的功能列、读不到 / 被挂起能查出来、每项掉了都有提示和打开设置的入口、Windows 对应的几项。"""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_matrix import permissions as perms, projects
from agent_matrix.thread import set_setting
from agent_matrix.timeutil import TZ

ROOT = Path(__file__).resolve().parents[1]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()
        self.root = self.home / "data"   # not protected
        self.root.mkdir()
        (self.root / "config.yaml").write_text("{}\n")

    def keys(self, items):
        return [x["key"] for x in items]


class WhatIsNeeded(Base):
    def test_mac_with_nothing_chosen_asks_only_for_notifications_and_the_background(self):
        items = perms.needs(self.root, SimpleNamespace(wechat_enabled=False), home=self.home, platform="darwin")
        self.assertEqual(self.keys(items), ["notify", "background"], "no WeChat, no AI notes, no protected folder: no 完全磁盘访问")

    def test_each_chosen_feature_says_why_it_needs_full_disk_access(self):
        set_setting(self.root, "profile_checked_sources", {"ai:claude": True, "feishu:me": True})
        folder = self.home / "Desktop" / "我的项目"
        set_setting(self.root, projects.FOLDERS_KEY, {"1": str(folder)})
        items = perms.needs(self.root, SimpleNamespace(wechat_enabled=True), home=self.home, platform="darwin")
        self.assertEqual(self.keys(items), ["fda", "notify", "background"])
        fda = items[0]
        self.assertEqual(fda["uses"], ["wechat", "folders", "ai"])
        self.assertEqual(fda["why"], ["读微信聊天和各 AI 的记忆、对话，在桌面里的项目中干活"], "one line")
        self.assertIn("待验收", items[1]["why"][0], "通知 says what it will tell")
        self.assertEqual(fda["paths"], [str(folder)], "the shell probes the protected project folder")

    def test_a_project_folder_outside_protected_places_needs_nothing(self):
        set_setting(self.root, projects.FOLDERS_KEY, {"1": str(self.home / "code" / "x")})
        self.assertNotIn("fda", self.keys(perms.needs(self.root, None, home=self.home, platform="darwin")))

    def test_data_kept_in_documents_is_probed_first_because_without_it_nothing_starts(self):
        root = self.home / "Documents" / "清单"
        root.mkdir(parents=True)
        items = perms.needs(root, None, home=self.home, platform="darwin")
        self.assertEqual(items[0]["key"], "fda")
        self.assertEqual(items[0]["paths"][0], str(root / "config.yaml"))
        self.assertEqual(items[0]["why"], ["超级清单的数据在文稿里，没有它后台起不来"])
        self.assertEqual(items[0]["uses"], ["data"])

    def test_protected_places(self):
        for p in ["Desktop", "Documents/a/b", "Downloads/x", "Library/Mobile Documents/com~apple~CloudDocs/x", "Library/CloudStorage/x"]:
            self.assertTrue(perms.protected(self.home / p, self.home), p)
        # This mount lives at the macOS filesystem root, even on a Windows test host.
        with patch.object(os, "getcwd", return_value="/"):
            self.assertTrue(perms.protected("/Volumes/外接盘/项目", self.home))
        for p in ["code/x", "Library/Application Support/Superlist", "DesktopNotes"]:
            self.assertFalse(perms.protected(self.home / p, self.home), p)

    def test_windows_lists_notifications_startup_and_folders(self):
        items = perms.needs(self.root, None, home=self.home, platform="win32")
        self.assertEqual(self.keys(items), ["notify", "background", "storage"])
        self.assertEqual(items[1]["title"], "开机自启")


class Probe(Base):
    def test_ok_missing_denied(self):
        ok = self.root / "config.yaml"
        locked = self.root / "locked"
        locked.mkdir()
        scandir = os.scandir

        def scan(path):
            if path == locked:
                raise PermissionError(str(path))
            return scandir(path)

        with patch.object(os, "scandir", side_effect=scan):
            seen = perms.probe([ok, self.root, self.root / "nope", locked], timeout=2)
        self.assertEqual(seen, {str(ok): "ok", str(self.root): "ok", str(self.root / "nope"): "missing", str(locked): "denied"})

    def test_a_read_that_never_returns_is_hung_and_does_not_hold_up_the_rest(self):
        held = self.root / "held"
        release = threading.Event()
        read_one = perms._read_one

        def read(path):
            if path == str(held):
                release.wait(timeout=5)
                return "ok"
            return read_one(path)

        try:
            with patch.object(perms, "_read_one", side_effect=read):
                start = time.monotonic()
                seen = perms.probe([held, self.root / "config.yaml"], timeout=0.3)
                self.assertLess(time.monotonic() - start, 3)
        finally:
            release.set()
        self.assertEqual(seen[str(held)], "hang")
        self.assertEqual(seen[str(self.root / "config.yaml")], "ok")

    def test_an_interrupted_read_counts_as_hung(self):
        with patch.object(Path, "exists", return_value=True), patch.object(Path, "is_dir", return_value=False), \
                patch("builtins.open", side_effect=InterruptedError(4, "Interrupted system call")):
            self.assertEqual(perms.probe(["/x"], timeout=1), {"/x": "hang"})


class View(Base):
    def setUp(self):
        super().setUp()
        self.root = self.home / "Documents" / "清单"   # data in a protected place: 完全磁盘访问 is listed
        self.root.mkdir(parents=True)
        (self.root / "config.yaml").write_text("{}\n")

    def shell(self, **kw):
        return {"at": datetime.now(TZ).isoformat(timespec="seconds"), "probe": {}, "notify": "authorized", "background": "on", **kw}

    def view(self, shell, **kw):
        return perms.view(self.root, None, home=self.home, platform="darwin", self_check=False, shell=shell, **kw)

    def item(self, v, key):
        return next(x for x in v["items"] if x["key"] == key)

    def test_all_on(self):
        v = self.view(self.shell(probe={str(self.root / "config.yaml"): "ok"}))
        self.assertEqual(v["off"], [])
        self.assertEqual([x["state"] for x in v["items"]], ["on", "on", "on"])

    def test_folders_hung_say_full_disk_access_is_probably_broken(self):
        v = self.view(self.shell(probe={str(self.root / "config.yaml"): "hang"}))
        fda = self.item(v, "fda")
        self.assertEqual(fda["state"], "off")
        self.assertIn("挂起", fda["problem"])
        self.assertIn("完全磁盘访问失效", fda["problem"])
        self.assertIn("「清单」", fda["problem"], "names the folder, not the file")
        self.assertIn("关掉再打开", fda["fix"])
        self.assertEqual(fda["settings"], perms.MAC_SETTINGS["fda"])
        self.assertTrue(fda["affects"])

    def test_refused_reads(self):
        fda = self.item(self.view(self.shell(probe={str(self.root / "config.yaml"): "denied"})), "fda")
        self.assertIn("拒绝", fda["problem"])

    def test_notifications_switched_off_or_never_allowed(self):
        self.assertIn("关掉", self.item(self.view(self.shell(notify="denied")), "notify")["problem"])
        never = self.item(self.view(self.shell(notify="notDetermined")), "notify")
        self.assertEqual(never["state"], "off")
        self.assertIn("还没有允许", never["problem"])
        self.assertEqual(self.item(self.view(self.shell(notify="provisional")), "notify")["state"], "on")

    def test_background_switched_off_uses_the_shells_reason(self):
        v = self.view(self.shell(background="off", background_detail="登录项里「超级清单后台」被关掉了"))
        bg = self.item(v, "background")
        self.assertEqual((bg["state"], bg["problem"]), ("off", "登录项里「超级清单后台」被关掉了"))
        self.assertIn("background", v["off"])
        self.assertEqual(bg["settings"], perms.MAC_SETTINGS["background"])

    def test_nothing_known_yet_is_not_reported_as_off(self):
        v = self.view({})
        self.assertEqual(v["off"], [])
        self.assertEqual({x["state"] for x in v["items"]}, {"unknown"})

    def test_an_old_shell_report_is_not_trusted(self):
        folder = perms.shared_dir(self.home)
        folder.mkdir(parents=True)
        old = (datetime.now(TZ) - timedelta(minutes=perms.STALE_MINUTES + 5)).isoformat(timespec="seconds")
        (folder / "shell-permissions.json").write_text(json.dumps({"at": old, "notify": "denied"}))
        self.assertEqual(perms.shell_report(self.home), {})
        (folder / "shell-permissions.json").write_text(json.dumps({"at": datetime.now(TZ).isoformat(), "notify": "denied"}))
        self.assertEqual(perms.shell_report(self.home)["notify"], "denied")

    def test_the_background_probes_its_own_folders_and_a_hang_shows(self):
        with patch.object(perms, "probe", return_value={str(self.root / "config.yaml"): "hang"}) as looked:
            v = perms.view(self.root, None, home=self.home, platform="darwin", shell={}, background="on")
        looked.assert_called_once_with([str(self.root / "config.yaml")])
        self.assertEqual(v["off"], ["fda"])

    def test_manifest_tells_the_shell_what_to_probe(self):
        data = perms.write_manifest(self.root, None, home=self.home, platform="darwin")
        saved = json.loads((perms.shared_dir(self.home) / "permissions.json").read_text())
        self.assertEqual(saved["paths"], [str(self.root / "config.yaml")])
        self.assertEqual(saved["needs"], ["fda", "notify", "background"])
        self.assertEqual(data["label"], perms.LABEL)


class Background(unittest.TestCase):
    def run_with(self, disabled, loaded=0, printed="\tstate = running\n\tlast exit code = 0\n"):
        def run(args, **kw):
            out = disabled if args[1] == "print-disabled" else printed
            return subprocess.CompletedProcess(args, 0 if args[1] == "print-disabled" else loaded, stdout=out, stderr="")
        return perms.background_mac(501, run=run)

    def test_a_job_that_keeps_exiting_is_off_and_a_hang_in_its_log_points_at_full_disk_access(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "listen.log"
        log.write_text("Exception ignored while running getpath:\nInterruptedError: [Errno 4] Interrupted system call\n"
                       "Fatal Python error: error evaluating path\n")
        printed = f"\tstate = spawn scheduled\n\tstderr path = {log}\n\truns = 254\n\tlast exit code = 1\n\t\tstate = active\n"
        run = lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout=printed if args[1] == "print" else "", stderr="")
        job = perms.launchd_job(501, run=run)
        self.assertEqual(job, {"state": "off", "why": "crashing", "last_exit": 1, "hung_at_start": True})
        home = Path(tmp.name)
        root = home / "Desktop" / "清单"
        root.mkdir(parents=True)
        (root / "config.yaml").write_text("{}")
        with patch.object(perms, "launchd_job", return_value=job), patch.object(perms, "probe", return_value={str(root / "config.yaml"): "ok"}):
            v = perms.view(root, None, home=home, platform="darwin", shell={})
        got = {x["key"]: (x["state"], x["problem"]) for x in v["items"]}
        self.assertEqual(got["fda"][0], "off", "this process reads fine, but the background task cannot even start")
        self.assertIn("完全磁盘访问失效", got["fda"][1])
        self.assertEqual(got["background"][0], "off")
        self.assertIn("退出码 1", got["background"][1])
        self.assertIn("重启电脑后不会自己起来", got["background"][1])
        bg = next(x for x in v["items"] if x["key"] == "background")
        self.assertEqual((bg["open"], bg["settings"]), ("fda", perms.MAC_SETTINGS["fda"]), "its fix is the folder permission, not 登录项")
        self.assertIn("完全磁盘访问", bg["fix"])
        log.write_text("ModuleNotFoundError: No module named 'x'\n")
        self.assertFalse(perms.launchd_job(501, run=run)["hung_at_start"], "another reason: not blamed on the permission")

    def test_states(self):
        self.assertEqual(self.run_with('"com.agent-matrix.listen" => enabled'), "on")
        self.assertEqual(self.run_with('"com.agent-matrix.listen" => disabled'), "off", "switched off in 登录项")
        self.assertEqual(self.run_with("", loaded=113), "off", "not installed")

        def broken(*a, **k):
            raise OSError("no launchctl")
        self.assertEqual(perms.background_mac(501, run=broken), "unknown")


class Windows(Base):
    def setUp(self):
        super().setUp()
        self.appdata = self.home / "AppData" / "Roaming"
        self.link = self.appdata / perms.STARTUP_LINK
        self.link.parent.mkdir(parents=True)
        self.link.write_text("lnk")
        env = patch.dict(os.environ, {"APPDATA": str(self.appdata)})
        env.start()
        self.addCleanup(env.stop)

    def registry(self, toast=1, approved=b"\x02" + b"\x00" * 11):
        values = {"ToastEnabled": toast, "超级清单.lnk": approved}
        return lambda path, name: values.get(name)

    def test_all_on(self):
        seen = perms.windows_checks(self.root, registry=self.registry())
        self.assertEqual((seen["notify"], seen["background"], seen["storage"]), ("on", "on", "on"))

    def test_notifications_off(self):
        self.assertEqual(perms.windows_checks(self.root, registry=self.registry(toast=0))["notify"], "off")

    def test_startup_switched_off_in_task_manager(self):
        seen = perms.windows_checks(self.root, registry=self.registry(approved=b"\x03" + b"\x00" * 11))
        self.assertEqual((seen["background"], seen["startup_link"]), ("off", "disabled"))

    def test_startup_shortcut_gone(self):
        self.link.unlink()
        seen = perms.windows_checks(self.root, registry=self.registry())
        self.assertEqual((seen["background"], seen["startup_link"]), ("off", "missing"))
        v = perms.view(self.root, None, platform="win32", self_check=False, shell={}, windows=seen)
        bg = next(x for x in v["items"] if x["key"] == "background")
        self.assertIn("快捷方式不见了", bg["problem"])
        self.assertEqual(bg["settings"], "ms-settings:startupapps")

    def test_a_folder_that_cannot_be_written(self):
        blocked = self.home / "装在这里"
        blocked.write_text("a file where the folder should be")
        seen = perms.windows_checks(self.root, install_dir=blocked, registry=self.registry())
        self.assertEqual(seen["storage"], "off")
        self.assertEqual(seen["detail"]["storage"], [str(blocked)])
        v = perms.view(self.root, None, platform="win32", self_check=False, shell={}, windows=seen)
        storage = next(x for x in v["items"] if x["key"] == "storage")
        self.assertIn(str(blocked), storage["problem"])
        self.assertEqual(v["off"], ["storage"])

    def test_installed_copy_is_recognised(self):
        top = self.home / "Programs" / "Xinxiang"
        (top / "python").mkdir(parents=True)
        (top / "xinxiang.ico").write_text("")
        self.assertEqual(perms.install_dir_windows(top / "python" / "pythonw.exe"), top)
        self.assertIsNone(perms.install_dir_windows(self.home / ".venv" / "bin" / "python"))


class OpenSettings(Base):
    def test_mac_opens_the_page_and_shows_the_app_for_full_disk_access(self):
        calls = []
        self.assertTrue(perms.open_settings("fda", app_path="/Applications/超级清单后台.app", platform="darwin", run=lambda a, **k: calls.append(a)))
        self.assertEqual(calls, [["open", perms.MAC_SETTINGS["fda"]], ["open", "-R", "/Applications/超级清单后台.app"]])
        calls.clear()
        self.assertTrue(perms.open_settings("notify", platform="darwin", run=lambda a, **k: calls.append(a)))
        self.assertEqual(calls, [["open", perms.MAC_SETTINGS["notify"]]])
        self.assertFalse(perms.open_settings("nope", platform="darwin", run=lambda a, **k: calls.append(a)))

    def test_windows_puts_a_missing_startup_shortcut_back(self):
        appdata = self.home / "AppData"
        top = self.home / "Programs" / "Xinxiang"
        (top / "python").mkdir(parents=True)
        (top / "xinxiang.ico").write_text("")
        calls = []

        def run(args, **kw):
            calls.append(args)
            if args[0] == "powershell.exe":
                link = appdata / perms.STARTUP_LINK
                link.parent.mkdir(parents=True, exist_ok=True)
                link.write_text("lnk")
            return subprocess.CompletedProcess(args, 0)
        with patch.dict(os.environ, {"APPDATA": str(appdata)}), patch.object(perms.sys, "executable", str(top / "python" / "pythonw.exe")), \
                patch.object(os, "startfile", create=True) as startfile:
            self.assertTrue(perms.open_settings("background", platform="win32", run=run))
            self.assertIn("agent_matrix.winclient --no-window", calls[0][-1])
            startfile.assert_not_called()
            self.assertTrue(perms.open_settings("background", platform="win32", run=run), "shortcut there: open 启动 settings")
            startfile.assert_called_once_with("ms-settings:startupapps")
            startfile.reset_mock()
            self.assertTrue(perms.open_settings("storage", app_path=str(self.root), platform="win32", run=run))
            startfile.assert_called_once_with(str(self.root))


class Api(Base):
    def test_look_again_and_open(self):
        from agent_matrix import app, cloudaccount as ca, account_gate as gate, winclient
        winclient.ensure_config(self.root)
        gate._cache.clear()
        ca._write(self.root, "account.json", {"server": "http://127.0.0.1:48020", "user_id": "u", "access_token": "a",
                                              "refresh_token": "r", "access_until": time.time() + 1000})
        p = patch.object(ca, "call", return_value={"id": "u"})
        p.start()
        self.addCleanup(p.stop)
        server = app.make_server(self.root, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(body):
            c = http.client.HTTPConnection("127.0.0.1", server.server_port)
            c.request("POST", "/api/permissions", json.dumps(body), {"Content-Type": "application/json", "X-Xinxiang-Token": server.token})
            r = c.getresponse()
            data = json.loads(r.read() or b"{}")
            c.close()
            return r.status, data

        looked = {"platform": "mac", "items": [{"key": "notify", "state": "off"}], "off": ["notify"], "checked_at": "now"}
        with patch.object(perms, "refresh", return_value=looked):
            self.assertEqual(post({}), (200, {"ok": True, "permissions": looked}))
        with patch.object(perms, "open_settings", return_value=True) as opened:
            self.assertEqual(post({"op": "open", "key": "notify"})[0], 200)
        self.assertEqual(opened.call_args.args, ("notify",))
        with patch.object(perms, "open_settings", return_value=False):
            self.assertEqual(post({"op": "open", "key": "nope"})[0], 400)
        from agent_matrix import notices
        self.assertEqual(post({"op": "notify", "on": False})[0], 200)
        self.assertFalse(notices.settings(self.root)["enabled"], "the owner's switch in 超级清单")
        self.assertEqual(post({"op": "notify", "on": True})[0], 200)
        self.assertTrue(notices.settings(self.root)["enabled"])
        self.assertEqual(post({"op": "quiet", "on": True, "from": "22:30", "to": "07:00"})[0], 200)
        self.assertEqual(notices.settings(self.root)["quiet"], {"on": True, "from": "22:30", "to": "07:00"})
        status, said = post({"op": "quiet", "on": True, "from": "25:00"})
        self.assertEqual((status, said["reply"]), (400, "时间写成 23:00 这样"))
        with patch.object(perms, "set_background", return_value={"ok": True, "shell": True}) as switched, \
                patch.object(perms, "refresh", return_value=looked):
            status, said = post({"op": "background", "on": False})
        self.assertEqual((status, said["shell"]), (200, True), "the page then asks the Mac app to switch its login item")
        self.assertEqual(switched.call_args.args[1:], (False,))
        set_setting(self.root, perms.CACHE, looked)
        self.assertEqual(app.build_state(self.root)["permissions"]["off"], ["notify"], "the page gets the last look without waiting")


class OwnerSwitches(Base):
    """开着的每一项都能关、关了能再开：通知是超级清单自己的总开关，后台运行是开机自动运行，完全磁盘访问只能去系统设置关。"""

    def mac_view(self, shell):
        return perms.view(self.root, None, home=self.home, platform="darwin", self_check=False, shell=shell)

    def item(self, v, key):
        return next(x for x in v["items"] if x["key"] == key)

    def shell(self, **kw):
        return {"at": datetime.now(TZ).isoformat(timespec="seconds"), "probe": {}, "notify": "authorized", "background": "on", **kw}

    def test_notifications_off_on_off_in_superlist(self):
        from agent_matrix import notices
        self.assertEqual(self.item(self.mac_view(self.shell()), "notify")["state"], "on")
        notices.set_enabled(self.root, False)
        x = self.item(self.mac_view(self.shell()), "notify")
        self.assertEqual((x["state"], x["problem"], x["enabled"]), ("closed", "", False), "turned off by the owner: not a problem")
        self.assertEqual(self.mac_view(self.shell())["off"], [], "and no card at the top")
        notices.set_enabled(self.root, True)
        self.assertEqual(self.item(self.mac_view(self.shell()), "notify")["state"], "on")
        self.assertEqual(self.item(self.mac_view(self.shell(notify="denied")), "notify")["state"], "off", "switched off in System Settings: detected")
        self.assertEqual(self.item(self.mac_view(self.shell()), "notify")["quiet_hours"], {"on": True, "from": "23:00", "to": "08:00"})

    def test_a_cached_look_follows_a_switch_flipped_after_it(self):
        from agent_matrix import notices
        set_setting(self.root, perms.CACHE, self.mac_view(self.shell()))
        with patch.object(perms, "shell_report", return_value={}):
            notices.set_enabled(self.root, False)
            self.assertEqual(self.item(perms.cached(self.root), "notify")["state"], "closed")
            notices.set_enabled(self.root, True)
            self.assertEqual(self.item(perms.cached(self.root), "notify")["state"], "on")

    def test_background_off_and_on_again_on_a_mac(self):
        calls = []

        def run(args, **kw):
            calls.append(args[:2])
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        with patch.object(perms, "packaged", return_value=False):
            self.assertEqual(perms.set_background(self.root, False, platform="darwin", uid=501, run=run), {"ok": True, "shell": False})
            self.assertEqual(calls, [["launchctl", "disable"]])
            x = self.item(self.mac_view(self.shell(background="off", background_detail="登录项里「超级清单后台」被关掉了")), "background")
            self.assertEqual((x["state"], x["problem"]), ("closed", ""), "the owner turned it off: shown as 已关闭, not nagged")
            calls.clear()
            self.assertTrue(perms.set_background(self.root, True, platform="darwin", uid=501, run=run)["ok"])
            self.assertEqual(calls, [["launchctl", "enable"], ["launchctl", "print"], ["launchctl", "kickstart"]])
            self.assertEqual(self.item(self.mac_view(self.shell(background="off")), "background")["state"], "off",
                             "on again: if it is still off, that is a problem again")
        with patch.object(perms, "packaged", return_value=True):
            self.assertEqual(perms.set_background(self.root, False, platform="darwin", run=run), {"ok": True, "shell": True},
                             "the packaged app's login item is the app's own: the shell switches it")

    def test_background_off_and_on_again_on_windows(self):
        appdata = self.home / "AppData"
        link = appdata / perms.STARTUP_LINK
        link.parent.mkdir(parents=True)
        link.write_text("lnk")
        with patch.dict(os.environ, {"APPDATA": str(appdata)}):
            self.assertTrue(perms.set_background(self.root, False, platform="win32")["ok"])
            self.assertFalse(link.exists(), "start with Windows: the shortcut is gone")
            with patch.object(perms, "restore_startup_windows", side_effect=lambda **k: link.write_text("lnk") or True) as put_back:
                self.assertTrue(perms.set_background(self.root, True, platform="win32")["ok"])
            put_back.assert_called_once()
            self.assertTrue(link.exists())

    def test_windows_notifications_switched_off_for_superlist_only(self):
        from agent_matrix.wintoast import APP_ID
        values = {"ToastEnabled": 1, "Enabled": 0}
        seen = perms.windows_checks(self.root, registry=lambda path, name: values.get(name) if name != "Enabled" or APP_ID in path else None)
        self.assertEqual(seen["notify"], "off")


class Packaging(unittest.TestCase):
    def test_both_apps_explain_why_they_read_protected_folders(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import mac_usage
        for key in ("NSDesktopFolderUsageDescription", "NSDocumentsFolderUsageDescription", "NSDownloadsFolderUsageDescription",
                    "NSRemovableVolumesUsageDescription", "NSNetworkVolumesUsageDescription"):
            self.assertIn(key, mac_usage.USAGE)
        script = (ROOT / "macapp" / "build.sh").read_text()
        self.assertEqual(script.count("$usage"), 2, "超级清单 and 超级清单后台 both carry them")
        self.assertIn("Permissions.swift", script)
        bundle = (ROOT / "tools" / "mac_bundle.py").read_text()
        self.assertIn("**mac_usage.USAGE", bundle)
        self.assertIn('"Permissions.swift"', bundle)
        self.assertIn('stamp="$(shasum -a 256 Launcher.swift | cut -c1-16)"', script,
                      "the helper is still rebuilt only when Launcher.swift changes: its 完全磁盘访问 survives this update")

    def test_startup_page_shows_the_fix_for_this_failure_first(self):
        html = (ROOT / "native" / "startup" / "startup.html").read_text()
        self.assertIn("state.actions", html)
        self.assertIn("checking", html)
        swift = (ROOT / "macapp" / "Permissions.swift").read_text()
        self.assertIn("后台读不到你的文件夹", swift)
        self.assertIn("完全磁盘访问", swift)
        self.assertIn('"open:fda"', swift)
        cs = (ROOT / "windows" / "window" / "Startup.cs").read_text()
        self.assertIn('op="data"', cs)
        self.assertIn("读写不了自己的数据文件夹", cs)


if __name__ == "__main__":
    unittest.main()

"""来源接入自动执行：开着的来源，产品自己检测、安装、授权、试读；每一步看得到；后台补不了的说清缺什么。"""
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agent_matrix import sourcesetup as ss, toolbox
from agent_matrix.config import load, save
from agent_matrix.models import Config
from agent_matrix.thread import set_setting


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "data"
        self.root.mkdir()
        save(self.root / "config.yaml", Config(item_store="device"))
        tools = Path(tmp.name) / "tools"
        env = patch.dict(os.environ, {"SUPERLIST_TOOLS_DIR": str(tools)})
        env.start()
        self.addCleanup(env.stop)
        poll = patch.object(ss, "POLL", 0.02)
        poll.start()
        self.addCleanup(poll.stop)
        self.tmp = Path(tmp.name)
        self.addCleanup(self.settle)

    def settle(self):
        """No connection thread of this test may run on into the next one."""
        end = time.time() + 10
        while time.time() < end and any(ss.running(k) for k in ss.ORDER):
            time.sleep(0.02)

    def wait(self, key, states=("ok", "needs", "failed"), seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            rec = ss.record(self.root, key)
            settled = set(states) <= {"ok", "needs", "failed"}
            if rec.get("state") in states and (not settled or not ss.running(key)):
                return rec
            time.sleep(0.02)
        self.fail(f"{key} still {ss.record(self.root, key)}")

    def fake_cli(self, name="lark-cli"):
        path = self.tmp / name
        path.write_text("fake")
        return str(path)


class Done:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out, code, err


class FakeLark:
    """lark-cli for a brand-new user: not configured → the app made in the browser → signed in in the browser → reads."""

    def __init__(self, configured=False, signed_in=False, reads=True):
        self.configured, self.signed_in, self.reads = configured, signed_in, reads
        self.release = threading.Event()   # the owner finishing in the browser
        self.calls = []

    def run(self, args, timeout=60, **kw):
        tail = args[1:]
        self.calls.append(tail)
        if tail[:2] == ["auth", "status"]:
            if not self.configured:   # like the real one: the complaint comes on stderr, with a non-zero exit
                return Done("", 1, json.dumps({"ok": False, "error": {"type": "config", "subtype": "not_configured"}}))
            user = {"status": "ready", "verified": True} if self.signed_in else {"status": "needs_login", "verified": False}
            return Done(json.dumps({"ok": True, "data": {"identities": {"user": user, "bot": {"status": "ready", "verified": True}}}}))
        if tail[:3] == ["auth", "login", "--no-wait"]:
            return Done(json.dumps({"verification_uri_complete": "https://accounts.feishu.cn/oauth/device?code=X", "device_code": "D1"}))
        if tail[:3] == ["auth", "login", "--device-code"]:
            self.release.wait(5)
            self.signed_in = True
            return Done("{}")
        if tail[:2] == ["calendar", "+agenda"]:
            return Done("[]") if self.reads else Done("", 1, json.dumps({"error": {"message": "no permission calendar:calendar:readonly"}}))
        return Done("{}")

    def popen(self, args, **kw):
        lark = self

        class Proc:
            returncode = None

            def __init__(self):
                self.stdout = io.StringIO("打开以下链接配置应用:\n  https://open.feishu.cn/page/cli?user_code=ABC&from=cli\n等待配置应用...\n")

            def poll(self):
                if lark.release.is_set():
                    lark.configured = True
                    self.returncode = 0
                return self.returncode

            def kill(self):
                self.returncode = -9
        return Proc()


class Feishu(Base):
    def setUp(self):
        super().setUp()
        cfg = load(self.root / "config.yaml")
        cfg.lark_binary = self.fake_cli()
        save(self.root / "config.yaml", cfg)
        set_setting(self.root, "want_feishu", True)
        self.opened = []
        p = patch.object(ss, "open_url", side_effect=self.opened.append)
        p.start()
        self.addCleanup(p.stop)

    def start(self, lark, interactive=True):
        self.addCleanup(lark.release.set)
        run = patch.object(ss, "_run", side_effect=lark.run)
        popen = patch.object(ss.subprocess, "Popen", side_effect=lark.popen)
        run.start()
        popen.start()
        self.addCleanup(run.stop)
        self.addCleanup(popen.stop)
        return ss.start(self.root, "feishu", interactive=interactive)

    def test_a_new_user_is_taken_through_making_the_app_and_signing_in_in_the_browser(self):
        lark = FakeLark()
        self.assertEqual(self.start(lark)["state"], "checking", "the page sees 检测中 at once")
        rec = self.wait("feishu", states=("waiting",))
        self.assertIn("已打开浏览器", rec["step"])
        self.assertEqual(rec["url"], "https://open.feishu.cn/page/cli?user_code=ABC&from=cli")
        self.assertEqual(self.opened, [rec["url"]], "the browser was opened with the address the command printed")
        lark.release.set()   # the owner made the app and approved
        rec = self.wait("feishu")
        self.assertEqual(rec["state"], "ok", rec)
        self.assertIn("已接入", rec["step"])
        self.assertIn("https://accounts.feishu.cn/oauth/device?code=X", self.opened, "then the sign-in page")
        self.assertIn(["calendar", "+agenda"], [c[:2] for c in lark.calls], "it really read once")
        self.assertTrue(load(self.root / "config.yaml").feishu_as_source, "items on this computer: Feishu is read as a source")

    def test_in_the_background_nothing_opens_and_it_says_what_is_missing(self):
        lark = FakeLark()
        self.start(lark, interactive=False)
        rec = self.wait("feishu")
        self.assertEqual((rec["state"], rec["action"]), ("needs", "retry"))
        self.assertIn("创建飞书应用", rec["step"])
        self.assertEqual(self.opened, [])
        self.assertEqual([p["key"] for p in ss.problems(self.root)], ["feishu"], "the card at the top lists it")

    def test_signed_in_but_cannot_read_says_why(self):
        lark = FakeLark(configured=True, signed_in=True, reads=False)
        self.start(lark)
        rec = self.wait("feishu")
        self.assertEqual(rec["state"], "failed")
        self.assertIn("读不到飞书", rec["error"])
        self.assertIn("calendar:calendar:readonly", rec["error"])
        self.assertEqual(rec["action"], "retry")


class Toolbox(Base):
    def test_the_owners_own_tool_is_used_and_nothing_is_installed(self):
        mine = self.fake_cli("lark-cli")
        with patch.object(toolbox, "npm_install") as install:
            self.assertEqual(toolbox.ensure("lark-cli", "@larksuite/cli", configured=mine), mine)
        install.assert_not_called()

    def test_installs_into_its_own_folder_never_the_global_one(self):
        calls = []

        def run(args, **kw):
            calls.append(args)
            native = toolbox.modules_dir() / "@larksuite" / "cli" / "bin" / ("lark-cli.exe" if os.name == "nt" else "lark-cli")
            native.parent.mkdir(parents=True, exist_ok=True)
            native.write_text("bin")
            return Done()
        with patch.object(toolbox.shutil, "which", side_effect=lambda name, **kw: "/usr/bin/npm" if name == "npm" else None):
            got = toolbox.ensure("lark-cli", "@larksuite/cli", native_path="@larksuite/cli/bin/lark-cli", run=run)
        self.assertTrue(got.startswith(str(toolbox.tools_dir())))
        self.assertEqual(calls[0][:4], ["/usr/bin/npm", "install", "-g", "--prefix"])
        self.assertEqual(calls[0][4], str(toolbox.npm_prefix()), "its own prefix: no sudo, no global npm config touched")

    def test_the_npm_mirror_is_tried_when_the_default_registry_fails(self):
        calls = []

        def run(args, **kw):
            calls.append(args)
            return Done(code=1, err="npm ERR! network timeout") if len(calls) == 1 else Done()
        with patch.object(toolbox.shutil, "which", side_effect=lambda name, **kw: "/usr/bin/npm" if name == "npm" else None):
            toolbox.npm_install("@larksuite/cli", run=run)
        self.assertNotIn("--registry", calls[0])
        self.assertEqual(calls[1][-2:], ["--registry", "https://registry.npmmirror.com"])
        with patch.object(toolbox.shutil, "which", side_effect=lambda name, **kw: "/usr/bin/npm" if name == "npm" else None), \
                self.assertRaises(toolbox.MatrixError) as failed:
            toolbox.npm_install("@larksuite/cli", run=lambda a, **k: Done(code=1, err="npm ERR! 404"), label="飞书命令行")
        self.assertIn("安装飞书命令行没成功：npm ERR! 404", str(failed.exception))

    def test_no_node_at_all_downloads_one_with_progress(self):
        version, system = "v22.12.0", ("win" if os.name == "nt" else "darwin")
        name = f"node-{version}-{system}-{toolbox._arch()}"
        said = []

        def download(url, dest, progress):
            self.assertIn(f"/{version}/{name}", url)
            if os.name == "nt":
                import zipfile
                with zipfile.ZipFile(dest, "w") as z:
                    z.writestr(f"{name}/npm.cmd", "@echo off")
                    z.writestr(f"{name}/node.exe", "")
            else:
                with tarfile.open(dest, "w:gz") as t:
                    for inner in ("bin/npm", "bin/node"):
                        data = b"#!/bin/sh\n"
                        info = tarfile.TarInfo(f"{name}/{inner}")
                        info.size, info.mode = len(data), 0o755
                        t.addfile(info, io.BytesIO(data))
            for pct in (10, 60, 100):
                progress(f"正在下载 Node.js（{pct}%）", pct)
        with patch.object(toolbox.shutil, "which", return_value=None):
            npm = toolbox.install_node(lambda text, pct: said.append(pct), fetch=lambda url, t: json.dumps([{"version": version, "lts": "Jod"}]),
                                       download=download)
        self.assertTrue(npm.startswith(str(toolbox.node_dir())))
        self.assertEqual([p for p in said if p][-3:], [10, 60, 100], "the page shows how far the download is")

    def test_the_tools_folder_comes_after_the_owners_own_path(self):
        with patch.dict(os.environ, {"PATH": os.pathsep.join(["/usr/local/bin", "/usr/bin"])}):
            parts = toolbox.path_env().split(os.pathsep)
        self.assertEqual(parts[:2], ["/usr/local/bin", "/usr/bin"])
        self.assertIn(str(toolbox.npm_prefix() / ("" if os.name == "nt" else "bin")).rstrip(os.sep), [p.rstrip(os.sep) for p in parts])


class WhatIsOn(Base):
    def test_the_sources_the_owner_chose_or_already_reads(self):
        self.assertEqual(ss.enabled(self.root), [])
        set_setting(self.root, "want_feishu", True)
        set_setting(self.root, "want_slack", True)
        cfg = load(self.root / "config.yaml")
        cfg.wechat_enabled, cfg.telegram_enabled = True, True
        save(self.root / "config.yaml", cfg)
        set_setting(self.root, "profile_checked_sources", {"ai:claude": True, "feishu": True})
        self.assertEqual(ss.enabled(self.root), ["feishu", "wechat", "slack", "telegram", "ai"])

    def test_sources_that_need_something_only_the_owner_has_say_what_and_where(self):
        for key, action, words in (("slack", "open:slack", "User Token"), ("telegram", "open:telegram", "token"),
                                   ("jira", "open:jira", "API token"), ("mail", "open:mail", "添加一个邮箱")):
            ss.start(self.root, key)
            rec = self.wait(key)
            self.assertEqual((rec["state"], rec["action"]), ("needs", action), key)
            self.assertIn(words, rec["step"], key)

    def test_a_run_cut_short_by_a_restart_says_so(self):
        set_setting(self.root, "want_feishu", True)
        set_setting(self.root, ss.KEY + "feishu", {"key": "feishu", "state": "installing", "step": "正在安装飞书命令行", "updated": "2026-12-02T10:00:00"})
        rec = ss.view(self.root)["jobs"]["feishu"]
        self.assertEqual(rec["state"], "failed")
        self.assertIn("重试", rec["error"])

    def test_the_background_retries_what_is_due_and_leaves_the_rest(self):
        from datetime import datetime, timedelta
        now = datetime(2026, 12, 2, 12, 0)
        self.assertTrue(ss._due({}, now), "never looked at")
        self.assertFalse(ss._due({"state": "ok", "updated": (now - timedelta(hours=1)).isoformat()}, now))
        self.assertTrue(ss._due({"state": "ok", "updated": (now - timedelta(hours=13)).isoformat()}, now))
        self.assertFalse(ss._due({"state": "failed", "updated": (now - timedelta(minutes=5)).isoformat()}, now))
        self.assertTrue(ss._due({"state": "failed", "updated": (now - timedelta(minutes=31)).isoformat()}, now))
        set_setting(self.root, "want_slack", True)
        set_setting(self.root, ss.KEY + "slack", {"state": "ok", "updated": now.isoformat()})
        with patch.object(ss, "start") as start:
            self.assertEqual(ss.auto(self.root, interactive=False, now=now), [])
            self.assertEqual(ss.auto(self.root, interactive=False, now=now + timedelta(hours=13)), ["slack"])
        start.assert_called_once_with(self.root, "slack", interactive=False)


class LetGo(Base):
    """「不接了」: one the owner does not want now is switched off and no longer connected or asked about."""

    def test_its_switch_goes_off_and_it_is_no_longer_asked_about(self):
        set_setting(self.root, "want_slack", True)
        cfg = load(self.root / "config.yaml")
        cfg.slack_token, cfg.wecom_enabled = "xoxp-kept", True
        save(self.root / "config.yaml", cfg)
        set_setting(self.root, ss.KEY + "slack", {"state": "failed", "step": "接入失败", "error": "Slack 读不到", "action": "retry"})
        set_setting(self.root, ss.KEY + "wecom", {"state": "needs", "step": "企业微信要扫码登录", "action": "retry"})
        self.assertEqual([p["key"] for p in ss.problems(self.root)], ["wecom", "slack"])
        ss.turn_off(self.root, "slack")
        ss.turn_off(self.root, "wecom")
        self.assertEqual(ss.enabled(self.root), [])
        self.assertEqual(ss.problems(self.root), [], "the card at the top has nothing left to ask")
        cfg = load(self.root / "config.yaml")
        self.assertFalse(cfg.wecom_enabled, "a source with a switch: the switch is off")
        self.assertEqual(cfg.slack_token, "xoxp-kept", "a saved token is kept (断开 is a separate, deliberate step)")
        with patch.object(ss, "start") as start:
            ss.auto(self.root, interactive=False)
        start.assert_not_called()

    def test_choosing_it_again_brings_it_back(self):
        cfg = load(self.root / "config.yaml")
        cfg.slack_token = "xoxp-kept"
        save(self.root / "config.yaml", cfg)
        ss.turn_off(self.root, "slack")
        self.assertNotIn("slack", ss.enabled(self.root))
        set_setting(self.root, "want_slack", True)   # 「接入」 / its switch on
        self.assertIn("slack", ss.enabled(self.root))
        set_setting(self.root, "want_slack", False)
        ss.turn_on(self.root, "slack")
        self.assertIn("slack", ss.enabled(self.root), "a token it already has: read again once chosen again")
        with self.assertRaises(ValueError):
            ss.turn_off(self.root, "nope")


class Api(Base):
    def test_start_and_watch(self):
        import http.client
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

        def post(path, body):
            c = http.client.HTTPConnection("127.0.0.1", server.server_port)
            c.request("POST", path, json.dumps(body), {"Content-Type": "application/json", "X-Xinxiang-Token": server.token})
            r = c.getresponse()
            data = json.loads(r.read() or b"{}")
            c.close()
            return r.status, data
        gate_open = threading.Event()

        def slow(job):
            job.installing("正在安装飞书命令行", 40)
            gate_open.wait(5)
            return "已接入"
        with patch.dict(ss.CONNECT, {"feishu": slow}):
            self.addCleanup(gate_open.set)
            status, got = post("/api/sources/setup", {"op": "start", "key": "feishu"})
            self.assertEqual(status, 200)
            self.assertEqual(got["order"], ["feishu"], "starting it switches it on")
            time.sleep(0.1)
            status, got = post("/api/sources/setup", {})
            self.assertEqual((got["jobs"]["feishu"]["state"], got["jobs"]["feishu"]["progress"]), ("installing", 40))
            self.assertTrue(got["busy"])
            gate_open.set()
            self.wait("feishu")
            self.assertEqual(post("/api/sources/setup", {})[1]["jobs"]["feishu"]["state"], "ok")
            status, got = post("/api/setup", {"what": "feishu"})
            self.assertTrue(got.get("runner"), "the old 「接入」 button is connected by 小清 itself, not an AI in a terminal")
            status, got = post("/api/sources/setup", {"op": "off", "key": "feishu"})
            self.assertEqual((status, got["order"]), (200, []), "不接了: no longer connected or asked about")
            status, got = post("/api/sources/setup", {"op": "start", "key": "feishu"})
            self.assertEqual(got["order"], ["feishu"], "choosing it again brings it back")
            gate_open.set()
            self.wait("feishu")
        self.assertEqual(post("/api/sources/setup", {"op": "off", "key": "nope"})[0], 400)
        self.assertEqual(post("/api/sources/setup", {"op": "start", "key": "nope"})[0], 400)
        self.assertIn("sourcesetup", app.build_state(self.root)["settings"])

    def test_the_background_looks_every_ten_minutes(self):
        src = (Path(__file__).resolve().parents[1] / "src/agent_matrix/listen.py").read_text(encoding="utf-8")
        self.assertIn('self.every("sourcesetup", 600)', src)
        self.assertIn("sourcesetup.auto(self.root, interactive=False)", src)
        self.assertIn("toolbox.activate()", src)


if __name__ == "__main__":
    unittest.main()

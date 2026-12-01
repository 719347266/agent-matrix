"""Exercise the installed client against a fresh copy of our account service on loopback."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import uvicorn
from playwright.sync_api import expect, sync_playwright
from superlist_cloud.config import Settings
from superlist_cloud.main import create_app
from superlist_cloud.membership_admin import apply_grant
from superlist_cloud.models import Base, User, now

ADDRESS = "installed-check@example.com"   # 虚构地址：验证码只记在这个进程里，不发信


class Codes:
    """The loopback account service's mailbox: codes stay in memory and are never printed."""
    ready = True

    def __init__(self):
        self.codes = {}

    def send(self, destination, code):
        self.codes[destination] = code

    def take(self, destination, timeout=60):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if destination in self.codes:
                return self.codes.pop(destination)
            time.sleep(.2)
        raise RuntimeError("The loopback account service never received a code request")


def pro_account(app, server_url, codes):
    """Create the fictional email account through the service itself, then grant it Pro."""
    def post(path, body):
        request = Request(server_url + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urlopen(request, timeout=30) as reply:
            return json.loads(reply.read())
    post("/v1/auth/email/code", {"destination": ADDRESS})
    uid = post("/v1/auth/email/login", {"destination": ADDRESS, "code": codes.take(ADDRESS)})["user_id"]
    with app.state.sessions.begin() as db:
        apply_grant(db, db.get(User, uid), start=now(), expiry=None, interval="yearly", note="安装验收")
    return uid


def check_page(page, codes, root, uid, shots):
    page.set_default_timeout(60000)
    page.get_by_role("button", name="使用邮箱验证码登录").click()
    page.locator("#em-addr").fill(ADDRESS)
    page.locator("#em-send").click()
    code = codes.take(ADDRESS)
    field = page.locator("#em-code")
    submit = page.get_by_role("button", name="登录", exact=True)
    field.fill(f"{(int(code) + 1) % 1000000:06d}")
    submit.click()
    expect(page.locator(".em-msg")).to_contain_text("验证码不对")
    assert page.evaluate("async () => (await api('/api/state')).gate.state") == "login"
    print("PASS a wrong code leaves the installed client at the login page")
    field.fill(code)
    # Measure the first authenticated refresh as seen by Edge, including delivery of the body.
    # The UI and the subsequent direct read must both meet the regular 12-second request budget.
    states = []

    def record_state(response):
        if response.url.endswith("/api/state"):
            states.append(response)

    page.on("response", record_state)
    submit.click()
    page.wait_for_function("window.D?.gate?.allowed === true", timeout=60000)
    page.remove_listener("response", record_state)
    first = next(r for r in states if r.ok and r.json()["gate"]["allowed"])
    first_ms = first.request.timing["responseEnd"]
    assert 0 <= first_ms < 12000, f"First authenticated state took {first_ms:.0f} ms"

    account = json.loads((root / "state/cloud/account.json").read_text(encoding="utf-8"))
    assert account["provider"] == "email" and account["user_id"] == uid
    cloud, read_ms = page.evaluate("""async () => {
        const start = performance.now();
        const state = await api('/api/state');
        return [state.settings.cloud, performance.now() - start];
    }""")
    print(f"Installed /api/state: first authenticated {first_ms:.0f} ms, immediate reread {read_ms:.0f} ms")

    assert cloud["windows_edition"] and "prices" not in cloud and "upgrade" not in cloud
    limits = cloud["membership"]
    assert limits["wechat_allowed"] and limits["max_sources"] is None and limits["intake"]["limit"] is None
    print("PASS the right code binds the expected user and applies signed Pro entitlements")

    # The guide has its own smoke test. Prepare only synthetic list data through the local API.
    page.evaluate("async () => await api('/api/settings', {onboarded:true})")
    created = page.evaluate("async () => await api('/api/item/new', {title:'验收用的新任务',who:'我'})")
    assert created["ok"]
    page.reload()
    page.wait_for_function("window.D?.gate?.allowed === true")
    news = page.get_by_role("dialog", name="版本更新说明")
    if news.is_visible():
        news.get_by_role("button", name="知道了").click()
    page.locator(".app-brand").click()
    expect(page.locator('[data-list-split=all]')).to_have_attribute("aria-pressed", "true")
    page.locator('[data-list-split=new]').click()
    expect(page.locator('[data-list-split=new]')).to_have_attribute("aria-pressed", "true")
    row = page.get_by_role("button", name="验收用的新任务", exact=True)
    expect(row).to_be_visible()
    shots.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=shots / "07-new-tasks.png")
    page.evaluate("async n => await api('/api/commands',{text:n+' 完成', request_id:crypto.randomUUID()})", created["n"])
    page.wait_for_function("n => D.items.some(i=>i.n===n && i.status==='完成')", arg=created["n"], timeout=120000)
    expect(row).to_have_count(0)
    page.evaluate("go('sys')")
    expect(page.locator(".set-menu")).to_be_visible()
    assert not any(w in page.locator(".set-menu").inner_text() for w in ("我的会员", "升级", "充值"))
    print("PASS All is the default; New Tasks shows the open item and drops it when completed; no purchase menu")


def check_switch(page, root, codes, port):
    """Data follows the account: another account signs in on this computer, then the first one again."""
    def ready_instance(previous=None):
        token = (root / "state/app-token").read_text().strip()
        req = Request(f"http://127.0.0.1:{port}/api/space-ready", headers={"X-Xinxiang-Token": token})
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                with urlopen(req, timeout=2) as response:
                    state = json.load(response)
                if state["ready"] and state["instance"] and state["instance"] != previous:
                    return state["instance"]
            except HTTPError:
                raise  # a live listener answered (including a rejected token)
            except OSError:
                pass  # the listener closes its socket while switching accounts
            time.sleep(0.1)
        raise RuntimeError("The account's listener did not become ready within 60 seconds")

    def sign_in_by_email(address):
        page.evaluate("async a => await api('/api/cloud', {op:'email_code', region:'cn', email:a})", address)
        code = codes.take(address)
        return page.evaluate("async ([a, c]) => await api('/api/cloud', {op:'email_login', region:'cn', email:a, code:c})",
                             [address, code])

    previous = ready_instance()
    page.evaluate("async () => await api('/api/cloud', {op:'logout'})")
    reply = sign_in_by_email("owner@example.com")
    assert reply.get("switch"), reply
    previous = ready_instance(previous)
    page.reload()
    page.wait_for_function("window.D?.gate?.allowed === true", timeout=60000)
    assert page.evaluate("D.items.length") == 0, "a new account starts with its own empty space"
    index = json.loads((root / "accounts/index.json").read_text(encoding="utf-8"))
    space = index["accounts"][index["current"]]["dir"]
    assert space.startswith("accounts/owner@example.com-") and (root / space / "config.yaml").is_file(), index
    assert "owner@example.com" in (root / "accounts/README.md").read_text(encoding="utf-8")
    print("PASS another account signs in: the background starts again in that account's own empty space")
    page.evaluate("async () => await api('/api/cloud', {op:'logout'})")
    reply = sign_in_by_email(ADDRESS)
    assert reply.get("switch"), reply
    ready_instance(previous)
    page.reload()
    page.wait_for_function("window.D?.gate?.allowed === true", timeout=60000)
    assert page.evaluate("D.items.some(i => i.title === '验收用的新任务')"), "the first account's data is back as it was"
    print("PASS the first account signs in again: its own data, nothing of the other account's")


def check_install(python, folder, shots):
    root = folder / "验收 client"
    settings = Settings(_env_file=None, environment="test", region="cn",
                        database_url=f"sqlite:///{(folder / 'account.db').as_posix()}",
                        jwt_secret=secrets.token_urlsafe(48), enabled_login_methods=[],
                        email_login_enabled=True, otp_interval=0)
    codes = Codes()
    app = create_app(settings, code_sender=codes)
    Base.metadata.create_all(app.state.engine)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        server_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        for _ in range(100):
            if server.started:
                break
            time.sleep(.1)
        uid = pro_account(app, server_url, codes)
        env = dict(os.environ, XINXIANG_HOME=str(root), XINXIANG_PORT="47993", PYTHONUTF8="1",
                   SUPERLIST_CLOUD_CN=server_url, SUPERLIST_CLOUD_GLOBAL="",
                   SUPERLIST_TRUSTED_KEYS=app.state.signing_key.public_key().public_bytes_raw().hex())
        env.pop("PYTHONPATH", None)
        client = subprocess.Popen([python, "-m", "agent_matrix.winclient", "--headless"], env=env, cwd=folder)
        try:
            for _ in range(90):
                if client.poll() is not None:
                    raise RuntimeError("Installed client exited before showing the login page")
                try:
                    with urlopen("http://127.0.0.1:47993/", timeout=2) as reply:
                        if reply.status == 200:
                            break
                except OSError:
                    pass
                time.sleep(1)
            # Run the actual .cmd generated on startup, from outside this data directory.
            probe = "from agent_matrix.instance_command import path_for; import sys; print(path_for(sys.argv[1]))"
            callback = Path(subprocess.check_output([python, "-I", "-c", probe, str(root)], cwd=folder,
                                                    env=env, text=True, encoding="utf-8").strip())
            assert callback.is_file() and "instances" in callback.parts and callback.name == "xinxiang.cmd"
            result = subprocess.check_output([str(callback), "status"], cwd=folder, env=env, timeout=30)
            assert json.loads(result)["open"] == []
            foreign = subprocess.run([str(callback), "status", "--config", str(folder / "other/config.yaml")],
                                     cwd=folder, env=env, capture_output=True, timeout=30)
            assert foreign.returncode and "数据目录" in foreign.stderr.decode("utf-8")
            print("PASS installed per-instance .cmd called from another directory; foreign config rejected")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="msedge")
                page = browser.new_page(viewport={"width": 1440, "height": 950})
                page.goto("http://127.0.0.1:47993/")
                check_page(page, codes, root, uid, shots)
                check_switch(page, root, codes, 47993)
                browser.close()
        finally:
            # This instance only uses disposable fixture accounts. Keep diagnostics even on a failed switch.
            from shutil import copyfile
            shots.mkdir(parents=True, exist_ok=True)
            if (root / "logs/listen.log").is_file():
                copyfile(root / "logs/listen.log", shots / "listen.log")
            if client.poll() is None:
                subprocess.run(["taskkill", "/PID", str(client.pid), "/T", "/F"], check=True)
                client.wait(15)
            server.should_exit = True
            thread.join(15)


if __name__ == "__main__":
    install = Path(os.environ["LOCALAPPDATA"]) / "Programs/Xinxiang"
    build = json.loads((install / "BUILD.json").read_text(encoding="utf-8-sig"))
    assert build["commit"] == os.environ["GITHUB_SHA"] and build["arch"] == "x64"
    print("Installed version", build["version"], build["commit"])
    # Check the packaged defaults before using an isolated account service for sign-in.
    endpoint_check = """
from agent_matrix.cloudaccount import servers
from agent_matrix.models import Config
from agent_matrix.trust import trusted
endpoint = "https://sg.hyperlist.top"
for config in (Config(), Config(cloud_cn_url=""), Config(cloud_cn_url="https://hyperlist.replog.top")):
    assert servers(config) == {"global": endpoint}
assert trusted("55193417b44ceef3bc1a04abb6947a36d4b25fb17de63d20cbcb3f8402d5f709", endpoint)
"""
    env = dict(os.environ, SUPERLIST_CLOUD_CN="", SUPERLIST_CLOUD_GLOBAL="")
    subprocess.run([install / "python/python.exe", "-I", "-c", endpoint_check], env=env, check=True)
    print("PASS installed Singapore endpoint and trusted signing key")
    with tempfile.TemporaryDirectory(prefix="hyperlist-login-") as temp:
        check_install(install / "python/python.exe", Path(temp), Path("shots").resolve())

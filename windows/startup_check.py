"""Exercise the real Windows launcher, WebView2, component archive and disposable data on a fresh CI VM."""

from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

from PIL import ImageGrab
from playwright.sync_api import sync_playwright
import psutil

APP = Path(os.environ["LOCALAPPDATA"]) / "Programs/Xinxiang"
PY = APP / "python"
HOST = PY / "window/XinxiangWindow.exe"
OUT = Path("startup-evidence").resolve()
OUT.mkdir(exist_ok=True)
BASE = sys.argv[1] != "candidate"


def wait(check, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.03)
    raise TimeoutError(getattr(check, "__name__", "startup check"))


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def launch(root, app_port):
    debug = port()
    env = dict(
        os.environ,
        XINXIANG_HOME=str(root),
        XINXIANG_PORT=str(app_port),
        WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={debug}",
    )
    command = (
        [str(PY / "pythonw.exe"), "-I", "-X", "utf8", "-m", "agent_matrix.winclient"] if BASE else [str(HOST)]
    )
    (root / "logs/startup-last.json").unlink(missing_ok=True)
    start = time.time() * 1000
    proc = subprocess.Popen(command, env=env, cwd=APP)
    try:
        yield start, debug
    except Exception:
        print("Launcher exit:",proc.poll(),"files:",[f.name for f in (root/"logs").glob("*")],flush=True)
        for f in (root/"logs").glob("*.log"):
            lines=f.read_bytes()[-2500:].decode("utf8","replace").splitlines()
            print(f.name, [line[:160] for line in lines[-5:]],flush=True)
        ImageGrab.grab().save(OUT/(sys.argv[1]+"-before-close.png"))
        raise
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        # A normally closed/reused window can detach its tray. Only touch this test installation.
        for p in psutil.process_iter(["exe"]):
            try:
                if p.info["exe"] and Path(p.info["exe"]).is_relative_to(PY):
                    p.kill()
            except (psutil.Error, OSError):
                pass
        time.sleep(0.3)


def browser(pw, debug):
    base = f"http://127.0.0.1:{debug}"

    def endpoint():
        try:
            with urlopen(base + "/json/version", timeout=0.4) as reply:
                return json.load(reply)["webSocketDebuggerUrl"]
        except (OSError, KeyError, ValueError):
            return None

    return pw.chromium.connect_over_cdp(wait(endpoint, 25 if sys.argv[1]=="public" else 50))


def active(b, selector):
    for context in b.contexts:
        for page in context.pages:
            try:
                if page.locator(selector).count():
                    return page
            except Exception:
                pass
    return None


def launch_metrics(root, pw):
    results = {}
    app_port = port()
    for mode in ("cold", "warm"):
        with launch(root, app_port) as (begin, debug):
            b = browser(pw, debug)
            page = wait(lambda: active(b, ".login-page"))
            page.locator(".login-page").wait_for()
            ends = page.evaluate(
                """() => {const r=performance.getEntriesByType('resource').find(e=>e.name.endsWith('/api/state'));return r&&[performance.timeOrigin+r.startTime,performance.timeOrigin+r.responseEnd]}"""
            )
            assert ends, "Login must come from a successful state read"
            info = {"click_to_state_ms": round(ends[1] - begin), "state_ms": round(ends[1] - ends[0])}
            if not BASE:
                file = root / "logs/startup-last.json"
                wait(lambda: read(file).get("step") == 4, 10)
                trace = read(file)
                info.update(trace)
                info["click_to_ready_ms"] = round(trace["marks"]["ready"] - begin)
                assert (
                    trace["marks"]["python"]
                    <= trace["marks"]["checked"]
                    <= trace["marks"]["service"]
                    <= trace["marks"]["data"]
                )
            results[mode] = info
            page.screenshot(path=OUT / (sys.argv[1] + "-" + mode + ".png"))
            print(mode, info, flush=True)
    return results


def faults(root, pw):
    app_port = port()
    (root / "config.yaml").write_text(f"app_port: {app_port}\nitem_store: device\n", encoding="utf8")
    for kind in ("exit", "port", "components"):
        blocker = None
        component = PY / "_ssl.pyd"
        saved = component.with_suffix(".test-missing")
        if kind == "port":
            blocker = socket.socket()
            blocker.bind(("127.0.0.1", app_port))
            blocker.listen()
        if kind == "components":
            component.rename(saved)
        try:
            with launch(root, app_port) as (_, debug):
                if kind == "exit":

                    def child():
                        for f in (root / "logs/startup").glob("*.json"):
                            d = read(f)
                            if d.get("pid") and not d.get("failure"):
                                return psutil.Process(d["pid"])

                    listener = wait(child)
                    listener.suspend()
                b = browser(pw, debug)
                panel = wait(lambda: active(b, "footer button[data-op=retry]"))
                if kind == "exit":
                    panel.locator("li.current").wait_for()
                    panel.screenshot(path=OUT / "startup.png")
                    listener.kill()
                panel.locator("footer").wait_for()
                info = read(root / "logs/startup-last.json")
                assert info.get("failure") == kind, info
                panel.screenshot(path=OUT / ("failure-" + kind + ".png"))
                if kind == "port":
                    panel.get_by_text("复制诊断信息", exact=True).click()
                    copied = subprocess.check_output(
                        [
                            "powershell",
                            "-NoProfile",
                            "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;Get-Clipboard",
                        ],
                        encoding="utf8",
                    )
                    assert "占用" in copied and str(root) not in copied
                    panel.get_by_text("打开日志文件夹", exact=True).click()
                    panel.get_by_text(
                        "发邮件反馈", exact=True
                    ).click()  # opens the Windows composer; never send
                    blocker.close()
                    blocker = None
                panel.locator('[data-op="repair"]' if kind == "components" else '[data-op="retry"]').click()
                wait(lambda: active(b, ".login-page"))
                assert wait(lambda: read(root / "logs/startup-last.json").get("step") == 4)
                if kind == "components":
                    assert component.read_bytes() == saved.read_bytes()
                print("Recovered in the same window:", kind, flush=True)
        finally:
            if blocker:
                blocker.close()
            if saved.exists():
                os.replace(saved, component)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, sync_playwright() as pw:
    root = Path(tmp)
    try:
        metrics = launch_metrics(root, pw)
        (OUT / (sys.argv[1] + ".json")).write_text(json.dumps(metrics, indent=2), encoding="utf8")
        if not BASE:
            faults(root, pw)
    except TimeoutError as e:
        if sys.argv[1]!="public":raise
        (OUT/"public.json").write_text(json.dumps({"not_measurable":str(e)}),encoding="utf8")
    finally:
        for name in ("startup-last.json", "startup-failure.txt"):
            file = root / "logs" / name
            if file.is_file() and not BASE:
                (OUT / name).write_bytes(file.read_bytes())
        if sys.exc_info()[0]:
            ImageGrab.grab().save(OUT / (sys.argv[1] + "-unexpected.png"))

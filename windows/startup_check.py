"""Exercise the real Windows launcher, WebView2, component archive and disposable data on a fresh CI VM."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

from PIL import ImageGrab
from pywinauto import Desktop
import psutil

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
    raise SystemExit("Only run on a disposable GitHub-hosted Windows runner")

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
        raw = path.read_text(encoding="utf-8-sig")
        if path.suffix == ".jsonl":
            return json.loads(raw.split("\n")[-2]) if "\n" in raw else {}
        return json.loads(raw)
    except (OSError, ValueError):
        return {}


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def launch(root, app_port):
    env = dict(
        os.environ,
        XINXIANG_HOME=str(root),
        XINXIANG_PORT=str(app_port),
        WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--force-renderer-accessibility",
    )
    command = (
        [str(PY / "pythonw.exe"), "-I", "-X", "utf8", "-m", "agent_matrix.winclient"] if BASE else [str(HOST)]
    )
    (root / "logs/startup-last.json").unlink(missing_ok=True)
    start = time.time() * 1000
    proc = subprocess.Popen(command, env=env, cwd=APP)
    try:
        yield start
    except Exception:
        print("Launcher exit:",proc.poll(),"files:",[f.name for f in (root/"logs").glob("*")],flush=True)
        for f in (root/"logs").glob("*.log"):
            lines=f.read_bytes()[-2500:].decode("utf8","replace").splitlines()
            print(f.name, [line[:160] for line in lines[-5:]],flush=True)
        for window in Desktop(backend="uia").windows(title="超级清单", visible_only=True):
            print("Visible controls:",[(e.element_info.control_type, e.window_text()[:80]) for e in window.descendants() if e.is_visible()][:60], flush=True)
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


def control(title, kind="Button"):
    # Windows UI Automation sees the actual hosted WebView2 accessibility tree.
    for window in Desktop(backend="uia").windows(title="超级清单", visible_only=True):
        try:
            for match in window.descendants(title=title, control_type=kind):
                if match.is_visible():
                    return match
        except (RuntimeError, OSError):
            continue


def login_button():
    return control("使用邮箱验证码登录") or control("使用专用账号登录")


def screenshot(path):
    window = Desktop(backend="uia").window(title="超级清单", visible_only=True)
    window.set_focus()
    ImageGrab.grab().save(path)


def launch_metrics(root):
    results = {}
    app_port = port()
    for mode in ("cold", "warm"):
        with launch(root, app_port) as begin:
            wait(login_button, 50)
            observed = round(time.time() * 1000 - begin)
            info = {"click_to_visible_login_ms": observed}
            if not BASE:
                file = root / "logs/startup-last.json"
                wait(lambda: read(file).get("step") == 4, 10)
                trace = read(file)
                info.update(trace)
                info["click_to_ready_ms"] = round(trace["marks"]["ready"] - begin)
                assert trace["marks"]["stateRequest"] <= trace["marks"]["stateResponse"] <= trace["marks"]["data"]
                assert (
                    trace["marks"]["python"]
                    <= trace["marks"]["checked"]
                    <= trace["marks"]["service"]
                    <= trace["marks"]["data"]
                )
            results[mode] = info
            screenshot(OUT / (sys.argv[1] + "-" + mode + ".png"))
            print(mode, info, flush=True)
    return results


def faults(root):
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
            with launch(root, app_port) as begin:
                if kind == "exit":

                    def child():
                        for f in (root / "logs/startup").glob("*.jsonl"):
                            d = read(f)
                            if d.get("pid") and not d.get("failure") and d["times"]["python"] >= begin - 20:
                                return psutil.Process(d["pid"])

                    listener = wait(child)
                    listener.suspend()
                if kind == "exit":
                    wait(lambda: "splash" in read(root / "logs/startup-last.json").get("marks", {}), 20)
                    screenshot(OUT / "startup.png")
                    listener.kill()
                wait(lambda: control("重试"))
                info = read(root / "logs/startup-last.json")
                assert info.get("failure") == kind, info
                screenshot(OUT / ("failure-" + kind + ".png"))
                if kind == "port":
                    control("复制诊断信息").invoke()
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
                    control("打开日志文件夹").invoke()
                    control("发邮件反馈").invoke()  # opens the Windows composer; never send
                    actions = root/"logs/startup-actions.log"
                    wait(lambda: actions.is_file() and {"logs","mail"} <= set(actions.read_text().splitlines()), 10)
                    blocker.close()
                    blocker = None
                control("自动修复" if kind == "components" else "重试").invoke()
                wait(login_button)
                assert wait(lambda: read(root / "logs/startup-last.json").get("step") == 4)
                if kind == "components":
                    assert component.read_bytes() == saved.read_bytes()
                print("Recovered in the same window:", kind, flush=True)
        finally:
            if blocker:
                blocker.close()
            if saved.exists():
                os.replace(saved, component)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    root = Path(tmp)
    try:
        metrics = launch_metrics(root)
        (OUT / (sys.argv[1] + ".json")).write_text(json.dumps(metrics, indent=2), encoding="utf8")
        if not BASE:
            faults(root)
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

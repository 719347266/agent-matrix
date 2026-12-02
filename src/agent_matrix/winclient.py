"""超级清单 for Windows: the one program the owner double-clicks.

Nothing to set up by hand. The first start makes a place for the data (%LOCALAPPDATA%\\Xinxiang) with a
config that needs no account at all (items live on this computer, nothing is read from anywhere), starts
the background program, opens 超级清单 in its own window and sits in the tray. Office tools and the AI are
connected later, in 小清 itself (设置 → 配置检查 says what is missing and what to do).

    pythonw -m agent_matrix.winclient            the normal start (Start menu, desktop, at sign-in)
    python  -m agent_matrix.winclient --headless no window and no tray: for checking a build
"""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit, urlunsplit

NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def data_root():
    """Where config, items and logs live. A plain path: tools the AI runs do not all cope with Chinese ones."""
    if os.environ.get("XINXIANG_HOME"):
        return Path(os.environ["XINXIANG_HOME"])
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
    return Path(base) / "Xinxiang"


def ensure_config(root):
    """A first config that works with no account: add items by hand, connect things later from the page."""
    from .config import load, save

    path = Path(root) / "config.yaml"
    if path.exists():
        return False
    config = load(path)  # the defaults
    config.item_store = "device"
    config.chat_watch_enabled = config.feishu_tasks_enabled = config.meeting_watch_enabled = False
    config.prework_enabled = True  # what is handed to the AI gets worked on (the default mode says so)
    config.brief_channel = "local"
    if os.environ.get("XINXIANG_PORT"):
        config.app_port = int(os.environ["XINXIANG_PORT"])
    save(path, config)
    return True


def url_of(root):
    from .config import load

    return f"http://127.0.0.1:{load(Path(root) / 'config.yaml').app_port}/"


def serving(url):
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return any(
                t in r.read(4000).decode("utf-8", "ignore")
                for t in ("<title>超级清单</title>", "<title>小波</title>", "<title>心响</title>")
            )
    except Exception:
        return False


def start_listener(root):
    logs = Path(root) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    out = open(logs / "listen.log", "a", buffering=1, encoding="utf-8")
    flags = ["-I"] if sys.flags.isolated else []
    with out:
        return subprocess.Popen(
            [sys.executable, *flags, "-X", "utf8", "-u", "-m", "agent_matrix.listen"],
            cwd=root,
            stdout=out,
            stderr=out,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )


def port_taken(url):
    """True when something that is not 超级清单 already answers on our port (then the background can never bind it)."""
    import socket

    u = urlsplit(url)
    try:
        with socket.create_connection((u.hostname, u.port), timeout=2):
            return not serving(url)
    except OSError:
        return False


def failure_text(root, proc, url=None):
    """Why the background program is not answering, in words the owner can send on: exit state plus the end of its log."""
    state = "还没有在等待时间内响应"
    if url and port_taken(url):
        state = (
            f"没能启动：端口 {urlsplit(url).port} 已被别的程序占用，请关闭它，或在 config.yaml 里改 app_port"
        )
    if proc is not None and proc.poll() is not None and "占用" not in state:
        state = f"启动后立即退出（退出码 {proc.returncode}）"
    from .winstartup import safe_tail
    tail = safe_tail(root)
    return state, "\n".join(tail)


def show_failure(root, state, details):
    # Headless setup/diagnostics use the file. Interactive errors belong in the startup window.
    try:
        (Path(root) / "logs/startup-failure.txt").write_text(f"{state}。\n\n{details}\n", encoding="utf-8-sig")
    except OSError:
        pass


def open_window(url):
    """Open the installed native window, or use Edge when running from a source checkout."""
    import webbrowser

    target = urlsplit(url)
    if target.path not in ("", "/"):
        webbrowser.open(url)  # a local deliverable opens separately from the workspace
        return "browser"
    query = "&".join(filter(None, (target.query, "window=windows")))
    window_url = urlunsplit(target._replace(query=query))
    host = Path(sys.executable).parent / "window" / "XinxiangWindow.exe"
    if host.is_file():
        try:
            subprocess.Popen([str(host), window_url], creationflags=NO_WINDOW)
            return "native"
        except OSError:
            pass
    for base in (
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramFiles"),
        os.environ.get("LOCALAPPDATA"),
    ):
        edge = Path(base or "") / "Microsoft/Edge/Application/msedge.exe"
        if base and edge.is_file():
            try:
                # no "translate this page?" bubble or other browser prompts: this is an app window, not a web page
                subprocess.Popen(
                    [
                        str(edge),
                        f"--app={window_url}",
                        "--window-size=1320,880",
                        "--disable-features=Translate,msEdgeTranslate",
                        "--no-first-run",
                        "--no-default-browser-check",
                    ],
                    creationflags=NO_WINDOW,
                )
                return "edge"
            except OSError:
                break
    webbrowser.open(url)
    return "browser"


class Keeper:
    """Keeps the background program running for as long as the client does."""

    def __init__(self, root, url):
        self.root, self.url, self.proc, self.stopping = Path(root), url, None, False

    def start(self, wait=90, receipt=None):
        from .winstartup import probe

        self.failure = ""
        self.reused = False
        # Serialize only startup, including the race between sign-in/autostart and a double-click.
        from .state import exclusive_lock

        with exclusive_lock(self.root / "state" / "startup-lock", wait=wait):
            status = probe(self.root, self.url)
            if status == "ready":
                self.reused = True
                return True
            if status in ("occupied", "unidentified"):
                self.failure = "port"
                return False
            self.proc = start_listener(self.root)
            if receipt:
                receipt.mark("spawn", pid=self.proc.pid)
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    self.failure = "exit"
                    return False
                if receipt and receipt.cancelled():
                    self.failure = "cancelled"
                    return False
                status = probe(self.root, self.url)
                if status == "ready":
                    return True
                if status == "occupied":
                    self.failure = "port"
                    return False
                time.sleep(0.09)
        self.failure = "timeout"
        return False

    def restart(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = start_listener(self.root)

    def watch(self):
        from .spaces import RESTART_CODE
        waited = 0
        while not self.stopping:
            time.sleep(1)
            waited += 1
            if not self.proc or self.proc.poll() is None or self.stopping:
                continue
            if self.proc.returncode == RESTART_CODE:   # another account signed in: start again, now in its space
                self.proc = start_listener(self.root)
                waited = 0
            elif waited >= 20 and not serving(self.url):
                self.proc = start_listener(self.root)  # it died and nobody else serves: bring it back
                waited = 0

    def stop(self):
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def main(argv=None):
    p = argparse.ArgumentParser(description="超级清单 Windows 客户端")
    p.add_argument("--headless", action="store_true", help="不开窗口、不进托盘（检查构建用）")
    p.add_argument("--no-window", action="store_true", help="开机自启时用：只进托盘，不弹窗口")
    p.add_argument("--check-runtime", action="store_true", help="检查安装文件后退出")
    p.add_argument("--startup-id", help=argparse.SUPPRESS)
    p.add_argument("--repair", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--open", help=argparse.SUPPRESS)   # hyperlist://open/item-12: a clicked system notification
    args = p.parse_args(argv)
    if not sys.flags.utf8_mode:  # every file here is UTF-8; say so once, for this program and all it starts
        env = dict(os.environ, PYTHONUTF8="1", XINXIANG_CLIENT="1")
        return subprocess.call(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "agent_matrix.winclient",
                *(argv if argv is not None else sys.argv[1:]),
            ],
            env=env,
            creationflags=NO_WINDOW,
        )
    os.environ["PYTHONUTF8"] = "1"
    os.environ["XINXIANG_CLIENT"] = "1"  # the page then says "reopen 超级清单", not "run the install script"
    root = data_root()
    if args.open:   # a clicked notification: open that item (or the list) in 超级清单's window
        from .wintoast import target_of
        target = target_of(args.open)
        open_window(url_of(root) + ("" if target == "list" else "#" + target))
        return 0
    (root / "logs").mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:  # pythonw: no console
        sys.stdout = sys.stderr = open(root / "logs/client.log", "a", buffering=1, encoding="utf-8")
    host = Path(sys.executable).parent / "window" / "XinxiangWindow.exe"
    visible = not (args.headless or args.check_runtime or args.no_window) or (
        args.no_window and not (root / "config.yaml").exists()
    )
    if os.name == "nt" and not args.startup_id and visible and host.is_file():
        subprocess.Popen([str(host)], creationflags=NO_WINDOW)
        return 0
    from .winstartup import Receipt

    receipt = Receipt(root, args.startup_id) if args.startup_id else None
    keeper = None
    try:
        if os.name == "nt" or args.check_runtime:
            from . import winruntime

            problems = winruntime.check() if args.repair or not receipt else winruntime.problems()
            if problems:
                if receipt:
                    receipt.fail(
                        "components", components=[k for k in ("ssl", "ctypes") if any(k in v for v in problems)]
                    )
                else:
                    show_failure(
                        root, "运行组件无法加载，请重新运行安装包覆盖安装，已有清单会保留", "\n".join(problems)
                    )
                return 1
            if args.check_runtime:
                return 0
        if receipt:
            receipt.mark("checked", 1)
        first = ensure_config(root)
        os.chdir(root)
        url = url_of(root)
        keeper = Keeper(root, url)
        if receipt:
            receipt.mark("imports", port=urlsplit(url).port)
        if not keeper.start(receipt=receipt):
            if receipt:
                receipt.fail(keeper.failure, exit_code=keeper.proc.poll() if keeper.proc else None)
            else:
                state, tail = failure_text(root, keeper.proc, url)
                show_failure(root, state, tail)
            keeper.stop()
            return 1
        if receipt:
            receipt.mark("service", 2, port=urlsplit(url).port, reused=keeper.reused)
    except Exception as exc:
        if keeper:
            keeper.stop()
        if receipt:
            receipt.fail(
                "components" if isinstance(exc, ImportError) else "start", error_type=type(exc).__name__
            )
            return 1
        raise
    if args.headless:
        from .spaces import RESTART_CODE
        try:
            while keeper.proc:
                if keeper.proc.poll() is None:
                    time.sleep(1)
                elif keeper.proc.returncode == RESTART_CODE:   # another account signed in: again, in its space
                    keeper.proc = start_listener(root)
                else:
                    break
        except KeyboardInterrupt:
            pass
        keeper.stop()
        return 0
    if not receipt and (not args.no_window or first):
        open_window(url)
    if keeper.reused:
        return 0
    threading.Thread(target=keeper.watch, daemon=True).start()
    try:
        from .tray import Tray

        class ClientTray(Tray):
            def restart_listener(self):
                keeper.restart()

            def open(self, target):
                open_window(target) if target and target.startswith(url) else super().open(target)

        ClientTray(root).run()  # returns when the owner picks 退出
    except Exception as exc:  # no tray on this desktop: 超级清单 still has to keep running
        print(f"tray unavailable ({type(exc).__name__}: {exc}); running without it", flush=True)
        threading.Event().wait()  # until this program is closed; the keeper thread looks after the background program
    finally:
        keeper.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

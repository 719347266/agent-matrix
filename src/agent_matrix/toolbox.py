"""接来源要用的命令行工具（lark-cli、wechat-cli、wecom-cli、dws）：找得到就用，找不到超级清单自己装。

装在超级清单自己的工具目录里（Mac ~/Library/Application Support/Superlist/tools，Windows %LOCALAPPDATA%\\Xinxiang\\tools），
不改本人电脑上已经装好的东西：全局有就用全局的；全局的 npm 也不用（不会碰到 sudo、权限、全局配置）；
连 Node 都没有时，自己下载一份放进工具目录（官方源和国内镜像各试一次，带下载进度）。

    find(command, configured)          找得到的可执行文件（先本人自己的，再工具目录），或 None
    ensure(command, package, ...)      找不到就装（必要时先下载 Node），返回路径；装不成时 MatrixError 说清原因
    activate()                         把工具目录放进本进程的 PATH：装好的命令和它们要用的 node 子进程都找得到
"""
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile

from .models import MatrixError

NODE_MIRRORS = ("https://nodejs.org/dist", "https://npmmirror.com/mirrors/node")
NODE_FALLBACK = "v22.12.0"                 # an LTS that both mirrors keep, when neither index can be read
NPM_REGISTRIES = (None, "https://registry.npmmirror.com")   # the default registry first, then the mirror in China
INSTALL_SECONDS = 600
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def windows():
    return os.name == "nt"


def tools_dir():
    """Where 超级清单 keeps the tools it installed itself (SUPERLIST_TOOLS_DIR: tests and a fresh-user run)."""
    if os.environ.get("SUPERLIST_TOOLS_DIR"):
        return Path(os.environ["SUPERLIST_TOOLS_DIR"])
    if windows():
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Xinxiang" / "tools"
    return Path.home() / "Library" / "Application Support" / "Superlist" / "tools"


def node_dir():
    return tools_dir() / "node"


def npm_prefix():
    return tools_dir() / "npm"


def bin_dirs():
    """The folders with the programs 超级清单 installed: Node's and the command-line tools'."""
    if windows():
        return [node_dir(), npm_prefix()]
    return [node_dir() / "bin", npm_prefix() / "bin"]


def modules_dir():
    return npm_prefix() / "node_modules" if windows() else npm_prefix() / "lib" / "node_modules"


def path_env(base=None):
    base = os.environ.get("PATH", "") if base is None else base
    mine = [str(d) for d in bin_dirs()]
    rest = [p for p in base.split(os.pathsep) if p and p not in mine]
    return os.pathsep.join(rest + mine)   # the owner's own tools first; ours only fill in what is missing


def activate():
    os.environ["PATH"] = path_env()


def _private(command):
    for folder in bin_dirs():
        for name in ([command + ext for ext in (".cmd", ".exe", ".bat", "")] if windows() else [command]):
            path = folder / name
            if path.is_file() and (windows() or os.access(path, os.X_OK)):
                return str(path)
    return None


def find(command, configured=""):
    """The program to run: the one set in config.yaml, the owner's own on PATH, else the one 超级清单 installed."""
    configured = str(configured or "")
    if configured and os.path.isabs(configured) and os.path.isfile(configured):
        return configured
    for name in dict.fromkeys(x for x in (configured, command) if x):
        found = shutil.which(name)
        if found:
            return found
    return _private(command)


def npm():
    return shutil.which("npm") or _private("npm")


def node():
    return shutil.which("node") or _private("node")


# ---- Node itself, when the computer has none ---------------------------------------------------------------------------

def _arch():
    machine = platform.machine().lower()
    return "arm64" if machine in ("arm64", "aarch64") else "x64"


def _lts(mirror, fetch):
    try:
        data = json.loads(fetch(f"{mirror}/index.json", 20))
        return next(x["version"] for x in data if x.get("lts"))
    except Exception:
        return None


def _fetch(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read()


def _download(url, dest, progress, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if progress:
                progress(f"正在下载 Node.js（{done // 1048576} / {total // 1048576 or '?'} MB）", round(done * 100 / total) if total else None)


def install_node(progress=None, *, fetch=_fetch, download=_download):
    """Download an LTS Node.js into the tools folder. Returns the npm to use."""
    system = "win" if windows() else "darwin" if sys.platform == "darwin" else "linux"
    errors = []
    for mirror in NODE_MIRRORS:
        version = _lts(mirror, fetch) or NODE_FALLBACK
        name = f"node-{version}-{system}-{_arch()}"
        archive = name + (".zip" if windows() else ".tar.gz")
        work = Path(tempfile.mkdtemp(prefix="superlist-node-"))
        try:
            if progress:
                progress(f"正在下载 Node.js {version}", 0)
            download(f"{mirror}/{version}/{archive}", work / archive, progress)
            if progress:
                progress("正在解压 Node.js", None)
            if windows():
                with zipfile.ZipFile(work / archive) as z:
                    z.extractall(work)
            else:
                with tarfile.open(work / archive) as t:
                    t.extractall(work, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(work)
            target = node_dir()
            if target.exists():
                shutil.rmtree(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(work / name), str(target))
            found = npm()
            if found:
                return found
            errors.append("解压后找不到 npm")
        except Exception as exc:   # one mirror down: the other one
            errors.append(f"{mirror.split('/')[2]}：{type(exc).__name__}")
        finally:
            shutil.rmtree(work, ignore_errors=True)
    raise MatrixError("下载 Node.js 没成功（" + "；".join(errors)[:160] + "）。检查网络后点「重试」。")


# ---- the command-line tools ---------------------------------------------------------------------------------------------

def _ticker(progress, text, seconds):
    """npm says nothing useful while it works: show how long it has been, and a bar that moves (never reaching the end)."""
    stop = threading.Event()

    def tick():
        start = time.monotonic()
        while not stop.wait(2):
            gone = time.monotonic() - start
            progress(f"{text}（已用 {int(gone)} 秒）", min(95, round(gone * 100 / seconds)))
    if progress:
        threading.Thread(target=tick, daemon=True).start()
    return stop


def npm_install(package, progress=None, *, run=subprocess.run, label=""):
    """npm install -g into the tools folder (never the owner's global one). MatrixError when it fails."""
    tool = npm()
    if not tool:
        raise MatrixError("没有 npm，装不了命令行工具。")
    npm_prefix().mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PATH": path_env(), "npm_config_update_notifier": "false", "npm_config_fund": "false", "npm_config_audit": "false"}
    last = ""
    for registry in NPM_REGISTRIES:
        args = [tool, "install", "-g", "--prefix", str(npm_prefix()), package, *(["--registry", registry] if registry else [])]
        stop = _ticker(progress, f"正在安装{label or package}", 90)
        try:
            done = run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=INSTALL_SECONDS,
                       env=env, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            last = type(exc).__name__
            continue
        finally:
            stop.set()
        if done.returncode == 0:
            return
        lines = [ln for ln in (done.stderr or done.stdout or "").splitlines() if ln.strip()]
        last = (lines[-1] if lines else "")[:120]
    raise MatrixError(f"安装{label or package}没成功：{last or '原因不明'}。检查网络后点「重试」。")


def native(package_path):
    """A program inside an installed package (e.g. lark-cli's own binary): runs without node in between."""
    path = modules_dir().joinpath(*package_path.split("/"))
    if windows() and not path.suffix:
        path = path.with_suffix(".exe")
    return str(path) if path.is_file() else None


def ensure(command, package, *, configured="", progress=None, native_path="", label="", run=subprocess.run):
    """The program, installing it (and Node first, if need be) when it is not on this computer."""
    found = find(command, configured)
    if found:
        return found
    if not npm():
        install_node(progress)
    npm_install(package, progress, run=run, label=label)
    activate()
    found = (native(native_path) if native_path else None) or _private(command)
    if not found:
        raise MatrixError(f"{label or command}装好了，但找不到它。点「重试」再装一次。")
    return found

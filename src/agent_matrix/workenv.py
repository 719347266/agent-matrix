"""Where the built-in AI employee runs: its status file, the local AI programs (codex, claude), their
environment and work folders, and starting the worker process. Nothing here knows what an item is."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from glob import glob
from hashlib import sha256
import json
import os
from pathlib import Path
import queue as queue_mod
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

from .models import MatrixBusy, MatrixError
from .state import State, exclusive_lock
from .timeutil import TZ


def now():
    return datetime.now(TZ)


def status_path(root):
    return Path(root) / "state/worker.json"


def read_status(root):
    try:
        return json.loads(status_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_STATUS_LOCK = threading.Lock()


def write_status(root, **fields):
    """The panel reads this file; written atomically, never under the project lock (lanes share it)."""
    with _STATUS_LOCK:
        data = {**read_status(root), **fields, "updated_at": now().isoformat(timespec="seconds")}
        path = status_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return data


def _alive(pid):
    from .procs import alive
    return alive(pid)   # not a signal-0 probe: on Windows that ends the process


def is_running(root):
    s = read_status(root)
    return bool(s.get("running") and _alive(s.get("pid")))


def _version_key(path):
    m = re.search(r"/(\d+(?:\.\d+)*)/", path)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def codex_binary(config):
    if getattr(config, "worker_codex", ""):
        return config.worker_codex
    found = shutil.which("codex")
    if found:
        return found
    bundled = glob(os.path.expanduser("~/Library/Application Support/Cindy/codex-package/*/bin/codex"))
    return max(bundled, key=_version_key) if bundled else None


def owner_codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def worker_codex_home():
    """The AI employee's own GPT folder: its conversations stay out of the owner's GPT app, and the
    owner's global instructions and skills are not loaded. Sign-in is shared through a link to the
    owner's auth.json (never copied). None when that is not possible; then the owner's folder is used."""
    home = Path.home() / ".agent-matrix" / "codex-home"
    if not str(home).isascii():
        return None
    auth = owner_codex_home() / "auth.json"
    if not auth.is_file():
        return None
    try:
        home.mkdir(parents=True, exist_ok=True)
        link = home / "auth.json"
        if not link.is_symlink() or os.readlink(link) != str(auth):
            link.unlink(missing_ok=True)
            link.symlink_to(auth)
        return home
    except OSError:
        return None


def _env(config):
    """GPT's command tool crashes on non-ASCII paths (codex 0.167), so its environment keeps none:
    PATH entries and variables with non-ASCII values (PWD, VIRTUAL_ENV, ...) are left out."""
    env = {k: v for k, v in os.environ.items() if str(v).isascii()}
    env.pop("CODEX_HOME", None)  # a host app (e.g. Cindy) may point this at its own GPT setup
    own = worker_codex_home()
    if own is not None:
        env["CODEX_HOME"] = str(own)
    from .accounts import env as account_env
    for name in ("codex", "claude"):   # 驱动小清 → 换了个订阅账号: that account's own folder
        if getattr(config, "task_account_engine", None) == name:
            aid = config.task_account
            if aid:
                env.update(account_env(name, aid))
            elif name == "claude":
                env.pop("CLAUDE_CONFIG_DIR", None)
        else:
            env.update(account_env(name))
    env.pop("VIRTUAL_ENV", None)
    node = working_node_dir()
    extra = [node] if node else []   # first, so a broken Homebrew node (a library upgraded under it) is not the one picked up
    lark = shutil.which(config.lark_binary) or (config.lark_binary if os.path.isabs(config.lark_binary) else None)
    if lark:
        extra.append(os.path.dirname(lark))
    for d in ("/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.npm-global/bin")):
        if os.path.isdir(d):
            extra.append(d)
    paths = [*extra, *os.environ.get("PATH", "").split(os.pathsep)]
    env["PATH"] = os.pathsep.join(dict.fromkeys(x for x in paths if x and x.isascii()))
    if config._instance_root is not None:
        from .instance_command import install
        shim = install(config._instance_root)
        env["XINXIANG_CMD"] = str(shim)
        env["PATH"] = str(shim.parent) + os.pathsep + env["PATH"]
    return env


PROXY_KEYS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")
_PROXY = {}


def parse_scutil_proxy(text):
    """`scutil --proxy` → {"HTTPS_PROXY": …, "HTTP_PROXY": …, "NO_PROXY": …}, or {} when no web proxy is switched on."""
    def value(key):
        m = re.search(rf"^\s*{key}\s*:\s*(\S+)", text, re.M)
        return m.group(1) if m else ""
    out = {}
    for kind in ("HTTPS", "HTTP"):
        if value(f"{kind}Enable") == "1" and value(f"{kind}Proxy") and value(f"{kind}Port"):
            out[f"{kind}_PROXY"] = f"http://{value(f'{kind}Proxy')}:{value(f'{kind}Port')}"
    if not out:
        return {}
    out.setdefault("HTTPS_PROXY", out.get("HTTP_PROXY"))
    out.setdefault("HTTP_PROXY", out["HTTPS_PROXY"])
    skip = re.findall(r"^\s*\d+\s*:\s*(\S+)", text.split("ExceptionsList", 1)[1].split("}", 1)[0], re.M) if "ExceptionsList" in text else []
    out["NO_PROXY"] = ",".join(dict.fromkeys(["localhost", "127.0.0.1", *(x.lstrip("*") for x in skip if "/" not in x)]))
    return out


def system_proxy():
    """The Mac's own web proxy (System Settings → Network → Proxies, which Clash and the like switch on), as
    environment variables, when it is on and answering. Some command-line AIs (Claude Code) only follow these
    variables, not the system setting, so started from 小清 instead of a terminal they would not get online.
    Asked again at most once a minute."""
    if sys.platform != "darwin":
        return {}
    if _PROXY.get("at", 0) > time.monotonic() - 60:
        return dict(_PROXY["env"])
    import socket
    from urllib.parse import urlparse
    try:
        env = parse_scutil_proxy(subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=5).stdout)
    except (OSError, subprocess.SubprocessError):
        env = {}
    if env:
        url = urlparse(env["HTTPS_PROXY"])
        try:
            socket.create_connection((url.hostname, url.port), timeout=0.5).close()
        except (OSError, TypeError, ValueError):
            env = {}   # switched on but nobody is listening: going through it would only fail
    _PROXY.update(at=time.monotonic(), env=env)
    return dict(env)


_NODE = {}
_NODE_EXE = "node.exe" if os.name == "nt" else "node"


def node_candidates():
    """Where a Node.js may be: the owner's PATH first, then the usual installers (n, nvm, volta, Homebrew)."""
    home = os.path.expanduser("~")
    dirs = [*os.environ.get("PATH", "").split(os.pathsep), f"{home}/.local/bin", f"{home}/.n/bin", f"{home}/.volta/bin",
            *sorted(glob(f"{home}/.nvm/versions/node/*/bin"), key=_version_key, reverse=True),
            "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
    return [d for d in dict.fromkeys(dirs) if d and os.path.isfile(os.path.join(d, _NODE_EXE))]


def working_node_dir():
    """The folder of a node that really starts. Command-line AIs (Gemini, Claude, Cursor …) run on Node, and a node
    can be installed but broken (e.g. Homebrew upgraded a library under it): then the AI fails before saying a word."""
    if "dir" in _NODE:
        return _NODE["dir"]
    found = None
    for d in node_candidates():
        try:
            ok = subprocess.run([os.path.join(d, _NODE_EXE), "-v"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if ok.returncode == 0 and ok.stdout.startswith("v"):
            found = d
            break
    _NODE["dir"] = found
    return found


def work_base(root):
    """Where GPT works. Inside the project when its path is plain ASCII; otherwise a mirror under
    ~/.agent-matrix (the command tool cannot run in a folder like 「01 项目」)."""
    root = Path(root).resolve()
    if str(root).isascii():
        return root / "state/work"
    home = Path.home()
    if not str(home).isascii():
        return root / "state/work"
    return home / ".agent-matrix" / ("w" + sha256(str(root).encode()).hexdigest()[:8])


def scratch(root, *parts):
    path = work_base(root).joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    import json
    (path/".usage-context.json").write_text(json.dumps({"root":str(Path(root).resolve()),"feature":str(parts[0]) if parts else "模型调用"},ensure_ascii=False))
    return path


def provider_overrides(account=None):
    """Run GPT without the owner's plugins, MCP servers and hooks (they distract the model and cost
    tokens), but with the same model provider: copy only `model_provider` and its
    `[model_providers.<name>]` table from the owner's codex config into -c flags."""
    import tomllib
    try:
        from . import accounts
        account = accounts.chosen("codex") if account is None else account
        home = accounts.folder("codex", account) if account else owner_codex_home()
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    name = data.get("model_provider")
    table = (data.get("model_providers") or {}).get(name) if name else None
    if not name or not isinstance(table, dict):
        return []
    flags = ["-c", f"model_provider={json.dumps(name)}"]
    for key, value in table.items():
        if isinstance(value, (str, bool, int, float)):
            flags += ["-c", f"model_providers.{name}.{key}={json.dumps(value)}"]
    return flags


@contextmanager
def project(root, config, *, wait=120, client=True):
    """Short locked section: state (and a verified Feishu client) for a few reads/writes."""
    from .feishu import Feishu
    with exclusive_lock(Path(root) / "state", wait=wait):
        state = State(Path(root) / "state/state.db")
        try:
            feishu = None
            if client:
                feishu = Feishu(config, Path(root))
                feishu.verify_owner(feishu.auth())
            yield feishu, state
        finally:
            state.close()


def _cli(root, module, *args, timeout=300):
    """Run one of our own commands (they take the project lock themselves) and parse its JSON line."""
    run = subprocess.run([sys.executable, "-m", module, *args], cwd=root, capture_output=True, text=True,
                         encoding="utf-8", timeout=timeout)
    lines = [x for x in (run.stdout or "").strip().splitlines() + (run.stderr or "").strip().splitlines() if x.startswith("{")]
    try:
        return run.returncode, json.loads(lines[-1]) if lines else {}
    except ValueError:
        return run.returncode, {}


def _check(root, module, tries=6):
    """`check` commands skip when the project is busy; wait a little instead of concluding "nothing to do"."""
    for _ in range(tries):
        code, out = _cli(root, module, "check")
        if out.get("reason") != "busy":
            return code, out
        time.sleep(5)
    return code, out


def claude_binary(config):
    return getattr(config, "worker_claude", "") or shutil.which("claude")


def owner_claude_memory():
    """The memory the owner's own `claude` uses when opened in a fresh terminal (the home folder): every Claude 小清
    starts points here (setting autoMemoryDirectory), instead of an empty one per item folder."""
    home = Path.home()
    return str(home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(home)) / "memory")


def gemini_binary(config):
    return getattr(config, "worker_gemini", "") or shutil.which("gemini")


def kick(root, config=None, force=False):
    from .account_gate import allowed
    if not allowed(root):return "login-required"
    """Start `run` in the background unless it is already running. Cheap; safe to call every minute.

    Timers call it plainly (a run that just finished is not repeated within 90 s); events that bring
    new work (a reply, a meeting that ended) pass force=True and start it at once."""
    root = Path(root)
    if config is not None and not getattr(config, "worker_enabled", True):
        return "off"
    from . import thread as conversation
    from .config import external_drivers_enabled as external_enabled
    if external_enabled() and not conversation.setting(root, "builtin_driver", True):
        return "off"  # the owner lets other AIs drive; they call `xinxiang next` themselves
    if is_running(root):
        return "running"
    if not force:
        try:
            last = datetime.fromisoformat(read_status(root).get("updated_at", ""))
            if now() - last < timedelta(seconds=90):
                return "recent"
        except ValueError:
            pass
    kwargs = {"cwd": root, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x08000000  # DETACHED_PROCESS | CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    kwargs["env"] = dict(os.environ, XINXIANG_BOUND_ROOT=str(root.resolve()))
    log = root / "logs/worker.log"
    log.parent.mkdir(exist_ok=True)
    with log.open("a", encoding="utf-8") as output:
        kwargs["stdout"] = kwargs["stderr"] = output
        subprocess.Popen([sys.executable, "-m", "agent_matrix.worker", "run"], **kwargs)
    return "started"

"""连接企业微信 / 钉钉：一个按钮走完——没装命令行就装，没登录就打开登录页等扫码，登录好了就打开读取。

No AI is needed for this: the commands do their own sign-in in the browser. One connection runs at a time per
tool, in the background; the page asks view() how far it got.

    start(root, tool)   begin (or begin again)
    view(tool)          {"step", "state": doing / ok / bad, "url", "error"}
"""
from datetime import datetime
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

from ..models import MatrixError
from . import outside

TOOLS = {
    "wecom": {"name": "企业微信", "package": "@wecom/cli", "command": "wecom-cli", "field": "wecom_enabled",
              "login": ["auth", "init", "--noninteractive"]},
    "dingtalk": {"name": "钉钉", "package": "dingtalk-workspace-cli", "command": "dws", "field": "dingtalk_enabled",
                 "login": ["auth", "login", "--recommend"]},
}
LOGIN_MINUTES = 30   # an admin may have to say yes first (钉钉「CLI 数据访问」)
URL = re.compile(r"https://\S+")
_JOBS = {}
_LOCK = threading.Lock()


def _module(tool):
    from . import dingtalk, wecom
    return {"wecom": wecom, "dingtalk": dingtalk}[tool]


def view(tool):
    with _LOCK:
        job = dict(_JOBS.get(tool) or {})
    job.pop("proc", None)
    return job


def _set(tool, **values):
    with _LOCK:
        _JOBS.setdefault(tool, {}).update(values)


def signed_in(config, tool):
    cli = _module(tool).binary(config)
    if not cli:
        return None
    if tool == "wecom":
        return _module(tool).signed_in(cli)
    return _module(tool).status(cli)["signed_in"]


def install(tool):
    """npm install -g the command. MatrixError when there is no npm or it fails."""
    npm = shutil.which("npm")
    if not npm:
        raise MatrixError(f"这台电脑上没有 npm，装不了{TOOLS[tool]['name']}命令行。先装 Node.js（nodejs.org），再点一次。")
    args = [npm, "install", "-g", TOOLS[tool]["package"]]
    if tool == "dingtalk":
        args.append("--registry=https://registry.npmmirror.com")
    try:
        done = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                              creationflags=outside.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MatrixError(f"安装{TOOLS[tool]['name']}命令行没完成（{type(exc).__name__}）。") from None
    if done.returncode != 0:
        lines = [ln for ln in (done.stderr or done.stdout or "").splitlines() if ln.strip()]
        raise MatrixError(f"安装{TOOLS[tool]['name']}命令行失败：{(lines[-1] if lines else '')[:120]}")


def turn_on(root, tool):
    """Read it from now on: the switch on, and meeting words may go to the owner's AI (that is what it is for)."""
    from ..config import load, save
    path = Path(root) / "config.yaml"
    config = load(path)
    setattr(config, TOOLS[tool]["field"], True)
    config.transcripts_to_llm_allowed = True
    config.llm_backend = "cindy_current"
    save(path, config)
    outside.NOW.set()


def start(root, tool):
    if tool not in TOOLS:
        raise ValueError("不认识要接的是什么。")
    with _LOCK:
        job = _JOBS.get(tool) or {}
        if job.get("state") == "doing":
            return view(tool)
        old = job.get("proc")
        if old and old.poll() is None:
            old.kill()
        _JOBS[tool] = {"state": "doing", "step": "准备中", "at": datetime.now().isoformat(timespec="seconds")}
    threading.Thread(target=_run, args=(Path(root), tool), daemon=True, name=f"connect-{tool}").start()
    return view(tool)


def _run(root, tool, *, wait=3):
    from ..config import load
    name = TOOLS[tool]["name"]
    try:
        config = load(root / "config.yaml")
        if not _module(tool).binary(config):
            _set(tool, step=f"正在安装{name}命令行工具，约 1 分钟")
            install(tool)
        cli = _module(tool).binary(config)
        if not cli:
            raise MatrixError(f"{name}命令行装好了但找不到，重新打开超级清单再试。")
        if not signed_in(config, tool):
            _set(tool, step=f"请在打开的网页中使用{name} App 扫码登录")
            proc = subprocess.Popen([cli, *TOOLS[tool]["login"]], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace", creationflags=outside.NO_WINDOW)
            _set(tool, proc=proc)
            threading.Thread(target=_watch_output, args=(tool, proc), daemon=True).start()
            deadline = time.time() + LOGIN_MINUTES * 60
            while time.time() < deadline and not signed_in(config, tool):
                if proc.poll() is not None and not signed_in(config, tool):
                    time.sleep(wait)
                    if not signed_in(config, tool):
                        raise MatrixError(_why_not(tool))
                time.sleep(wait)
            if not signed_in(config, tool):
                if proc.poll() is None:
                    proc.kill()
                raise MatrixError(BLOCKED["org"] if view(tool).get("blocked") == "org" else f"等待 {LOGIN_MINUTES} 分钟仍未完成扫码，请点击「重试」。")
        _set(tool, step="登录成功，正在检测读取")
        turn_on(root, tool)
        got = _module(tool).check(config)
        if not got.get("ok"):
            raise MatrixError(got.get("error") or f"{name}登录了，但读不到。")
        can = "、".join(k for k, v in (got.get("can") or {}).items() if v is True)
        _set(tool, state="ok", step="已接入" + (f"：可读取{can}" if can else ""), me=got.get("me") or "", can=got.get("can") or {})
    except MatrixError as exc:
        _set(tool, state="bad", step="接入失败", error=str(exc))
    except Exception as exc:   # never leave the page waiting
        _set(tool, state="bad", step="接入失败", error=f"{type(exc).__name__}：{str(exc)[:100]}")


BLOCKED = {
    "org": "你们组织还没开通钉钉的 CLI 数据访问，所以读不到。在登录网页上提交申请，或请管理员在钉钉开发者后台「CLI 访问管理」里打开，同意后再点一次「连接」。",
    "rejected": "管理员没有同意钉钉的 CLI 数据访问申请，所以读不到。要接的话请管理员在钉钉开发者后台「CLI 访问管理」里打开。",
}


def _why_not(tool):
    """Why the sign-in ended without being signed in: what the command said, else the plain case."""
    blocked = view(tool).get("blocked")
    if blocked in BLOCKED:
        return BLOCKED[blocked]
    return f"{TOOLS[tool]['name']}登录未完成，请点击「重试」重新扫码。"


def _watch_output(tool, proc):
    """The login link the command prints: shown on the page in case the browser did not open."""
    try:
        for line in proc.stdout:
            found = URL.search(line or "")
            if found:
                _set(tool, url=found.group(0).rstrip("。，,)"))
            if tool == "dingtalk" and re.search(r"尚未开启\s*CLI|未开通|提交授权申请", line or ""):
                _set(tool, blocked="org", step="你所在的组织尚未开通钉钉 CLI 数据访问：请在登录页提交申请，管理员审批通过后将自动完成接入")
            if tool == "dingtalk" and re.search(r"拒绝|驳回|rejected|denied", line or "", re.I):
                _set(tool, blocked="rejected")
    except (OSError, ValueError):
        pass

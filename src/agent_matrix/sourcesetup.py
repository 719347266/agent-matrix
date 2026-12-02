"""来源接入自动执行：开着的来源，超级清单自己检测、安装、授权、试读，每一步都显示在页面上。

以前接来源靠一个 AI 去做（复制一段话给你的 AI，后来是订阅的 AI 在终端里接）；去掉「AI 提示词驱动」以后就没人做了。
现在由产品自己做，不需要 AI：

    什么时候做   新手引导选完来源、任何时候打开一个来源（want_* / *_enabled），以及后台每 10 分钟查一遍开着的来源
    做什么       检测：命令行工具装没装、应用配没配、登没登录、权限够不够，最后真读一次
                 缺什么补什么：工具没装就装（toolbox：必要时先下 Node）；没授权就打开浏览器等你点同意，点完自动接着走
    进度         每个来源一条：检测中 · 安装中（带进度）· 等你在浏览器里授权 · 要你填写 · 已接入 · 失败（一句话原因 + 重试）
    后台         不弹浏览器：要你操作的那一步停在「要你处理」，顶部卡片说缺什么、点哪里补

    start(root, key, interactive)    接一个来源（已经在接就不重复）
    auto(root, interactive)          开着的来源里没接好的，都接一遍
    view(root)                       页面要的：开着哪些、各自进行到哪
"""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from . import toolbox
from .models import MatrixError

ORDER = ["feishu", "wechat", "wecom", "dingtalk", "slack", "telegram", "jira", "mail", "context", "ai"]
NAMES = {"feishu": "飞书", "wechat": "微信", "wecom": "企业微信", "dingtalk": "钉钉", "slack": "Slack", "telegram": "电报",
         "jira": "Jira", "mail": "邮箱", "context": "Google / Microsoft 等资料", "ai": "本机各 AI 的资料"}
KEY = "sourcesetup:"
WAIT_MINUTES = 20            # how long a browser sign-in is waited for before it says so
RECHECK_OK_HOURS = 12        # a connected source is looked at again this often in the background
RETRY_MINUTES = 30           # a failed one is tried again by the background after this
URL = re.compile(r"https://[^\s\"'<>]+")
POLL = 2                     # seconds between looks while waiting for the owner
_RUNNING = {}
_LOCK = threading.Lock()


class Needs(Exception):
    """A step only the owner can do (fill in a token, sign in when nobody is watching): the job stops there."""

    def __init__(self, text, action="retry", url=""):
        super().__init__(text)
        self.text, self.action, self.url = text, action, url


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _setting(root, key, default=None):
    from .thread import setting
    return setting(Path(root), key, default)


def _set(root, key, value):
    from .thread import set_setting
    set_setting(Path(root), key, value)


def record(root, key):
    return _setting(root, KEY + key, None) or {}


def open_url(url):
    """The owner's browser (SUPERLIST_BROWSER: a program to hand the address to instead — a fresh-user test run)."""
    hook = os.environ.get("SUPERLIST_BROWSER")
    if hook:
        subprocess.Popen([hook, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    if os.name == "nt":
        os.startfile(url)   # noqa: S606 - an https address the owner is asked to open
    elif sys.platform == "darwin":
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        import webbrowser
        webbrowser.open(url)


class Job:
    """One source being connected: every step is written where the page reads it."""

    def __init__(self, root, key, interactive):
        self.root, self.key, self.interactive = Path(root), key, interactive
        self._last = 0.0
        self.data = {"key": key, "state": "checking", "step": "正在检测", "progress": None, "error": "", "url": "", "action": "",
                     "at": _now(), "updated": _now(), "interactive": interactive}
        self._write(force=True)

    def _write(self, force=False):
        now = time.monotonic()
        if not force and now - self._last < 0.5:   # progress ticks: not every one goes to the database
            return
        self._last = now
        self.data["updated"] = _now()
        _set(self.root, KEY + self.key, dict(self.data))

    def update(self, force=True, **values):
        changed = values.get("state", self.data.get("state")) != self.data.get("state")
        self.data.update(values)
        self._write(force or changed)   # a new state always shows; only repeated progress ticks are thinned out

    def step(self, text, progress=None):
        self.update(state="checking", step=text, progress=progress, error="", action="")

    def installing(self, text, progress=None):
        self.update(force=False, state="installing", step=text, progress=progress, error="", action="")

    def waiting(self, text, url="", action="url"):
        self.update(state="waiting", step=text, url=url, action=action, progress=None)

    def user_step(self, text, action="retry"):
        """A step that needs the owner: when nobody started this, stop and say what is missing."""
        if not self.interactive:
            raise Needs(text, action)

    def config(self):
        from .config import load
        return load(self.root / "config.yaml")

    def save_config(self, **fields):
        from .config import load, save
        path = self.root / "config.yaml"
        config = load(path)
        for k, v in fields.items():
            setattr(config, k, v)
        save(path, config)
        return config

    def tool(self, command, package, label, *, configured="", native_path="", field=""):
        """The command-line tool this source needs, installed (privately) when it is missing."""
        found = toolbox.find(command, configured)
        if found:
            return found
        self.installing(f"正在安装{label}", 0)
        path = toolbox.ensure(command, package, configured=configured, native_path=native_path, label=label,
                              progress=lambda text, pct: self.installing(text, pct))
        if field:
            self.save_config(**{field: path})   # the tools folder is not on the owner's PATH: remember where it is
        self.step(f"{label}已装好")
        return path


def _run(args, timeout=60, **kw):
    try:
        done = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              env={**os.environ, "PATH": toolbox.path_env()}, creationflags=toolbox.NO_WINDOW, **kw)
    except subprocess.TimeoutExpired:
        raise MatrixError(f"{Path(args[0]).name} 没有回应（{timeout} 秒）。") from None
    except OSError as exc:
        raise MatrixError(f"运行 {Path(args[0]).name} 失败：{exc}") from None
    return done


def _json(text):
    try:
        return json.loads(text or "{}")
    except ValueError:
        start = (text or "").find("{")
        try:
            return json.loads(text[start:]) if start >= 0 else {}
        except ValueError:
            return {}


def _find(data, *names):
    """The first value under any of these keys, anywhere in a JSON answer."""
    if isinstance(data, dict):
        for k, v in data.items():
            if k in names and v:
                return v
        for v in data.values():
            got = _find(v, *names)
            if got:
                return got
    if isinstance(data, list):
        for v in data:
            got = _find(v, *names)
            if got:
                return got
    return None


def _background_url(job, args, text, minutes=WAIT_MINUTES, done=None):
    """Start a command that prints a sign-in address and then waits for the owner: open the address, wait for it to end."""
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, "PATH": toolbox.path_env()}, creationflags=toolbox.NO_WINDOW)
    found = {}

    def read():
        for line in proc.stdout:
            hit = URL.search(line or "")
            if hit and "url" not in found:
                found["url"] = hit.group(0).rstrip("。，,)")
    threading.Thread(target=read, daemon=True).start()
    deadline = time.time() + 60
    while "url" not in found and proc.poll() is None and time.time() < deadline:
        time.sleep(min(0.3, POLL))
    if "url" not in found:
        proc.kill()
        raise MatrixError("没拿到授权网址：" + (f"程序已退出（{proc.returncode}）" if proc.poll() is not None else "60 秒没有回应") + "。点「重试」。")
    open_url(found["url"])
    job.waiting(text, found["url"])
    end = time.time() + minutes * 60
    while time.time() < end:
        if proc.poll() is not None:
            break
        if done and done():
            break
        time.sleep(POLL)
    if proc.poll() is None:
        proc.kill()
        if not (done and done()):
            raise MatrixError(f"等了 {minutes} 分钟还没在浏览器里完成。点「重试」再来一次。")
    return found["url"]


# ---- 飞书 ---------------------------------------------------------------------------------------------------------------

def _answer(done):
    """lark-cli answers in JSON on stdout, or on stderr when it says something is wrong (not configured, …)."""
    return _json(done.stdout) or _json(done.stderr)


def _lark_status(cli):
    return _answer(_run([cli, "auth", "status", "--json", "--verify"], timeout=60))


def _lark_state(data):
    """not_configured | needs_login | ready"""
    if (data.get("error") or {}).get("subtype") == "not_configured" or (data.get("error") or {}).get("type") == "config":
        return "not_configured"
    ids = (data.get("data") or data).get("identities") or {}
    user = ids.get("user") or {}
    return "ready" if user.get("verified") and user.get("status") == "ready" else "needs_login"


def feishu(job):
    config = job.config()
    cli = job.tool("lark-cli", "@larksuite/cli", "飞书命令行", configured=config.lark_binary,
                   native_path="@larksuite/cli/bin/lark-cli", field="lark_binary")
    job.step("正在检查飞书应用和登录")
    state = _lark_state(_lark_status(cli))
    if state == "not_configured":
        job.user_step("要在浏览器里创建飞书应用（按提示点几下）")
        _background_url(job, [cli, "config", "init", "--new", "--brand", config.lark_brand or "feishu"],
                        "已打开浏览器：在网页里创建飞书应用，按提示点几下，完成后这里自动继续")
        state = _lark_state(_lark_status(cli))
        if state == "not_configured":
            raise MatrixError("飞书应用还没建好。点「重试」重新打开网页。")
    if state != "ready":
        job.user_step("要在浏览器里授权飞书")
        job.step("正在准备飞书授权")
        start = _answer(_run([cli, "auth", "login", "--no-wait", "--json", "--recommend"], timeout=90))
        url = _find(start, "verification_uri_complete", "verification_url", "verification_uri", "url")
        code = _find(start, "device_code", "deviceCode")
        if not url or not code:
            raise MatrixError("飞书没有给出授权网址。点「重试」。")
        open_url(url)
        job.waiting("已打开浏览器：在网页里点「授权」，完成后这里自动继续", url)
        done = _run([cli, "auth", "login", "--device-code", str(code), "--json"], timeout=WAIT_MINUTES * 60)
        if done.returncode != 0 or _lark_state(_lark_status(cli)) != "ready":
            raise MatrixError("飞书授权没完成。点「重试」重新打开授权网页。")
    job.step("正在试读飞书日程")
    now = datetime.now().astimezone()
    got = _run([cli, "calendar", "+agenda", "--start", now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
                "--end", (now + timedelta(days=1)).isoformat(), "--as", "user", "--format", "json"], timeout=90)
    if got.returncode != 0:
        why = (_find(_answer(got), "message", "msg") or (got.stderr or got.stdout or "").strip()[-120:])
        raise MatrixError(f"登录了，但读不到飞书：{why}")
    config = job.config()
    if config.item_store in ("notion", "device") and not config.feishu_as_source:   # items elsewhere: Feishu read as a source
        job.save_config(feishu_as_source=True)
    if config.item_store == "feishu" and not config.base_token:   # items kept in Feishu: the table they go in, once
        here = {"cwd": str(job.root), "timeout": 900}
        for text, args in (("正在建存事项的飞书表格（约 1 分钟）", ["agent_matrix", "setup"]),
                           ("正在补齐表格里的栏目", ["agent_matrix.brief_migration", "setup-fields"]),
                           ("正在补齐表格里的栏目", ["agent_matrix.brief_migration", "apply"])):
            job.step(text)
            done = _run([sys.executable, "-m", *args, "--config", str(job.root / "config.yaml")] if args[0] == "agent_matrix"
                        else [sys.executable, "-m", *args], **here)
            if done.returncode != 0:
                lines = [ln for ln in (done.stderr or done.stdout or "").splitlines() if ln.strip()]
                raise MatrixError(f"建飞书表格没成功：{(lines[-1] if lines else '原因不明')[:120]}")
    _set(job.root, "want_feishu", True)
    return "已接入：读得到日程、消息和任务"


# ---- 微信 ---------------------------------------------------------------------------------------------------------------

def _wechat_native(cli):
    """The program inside the npm package (sudo cannot run the node wrapper)."""
    arch = "darwin-arm64" if toolbox._arch() == "arm64" else "darwin-x64"
    inner = f"@canghe_ai/wechat-cli/node_modules/@canghe_ai/wechat-cli-{arch}/bin/wechat-cli"
    for base in (toolbox.modules_dir(), Path(cli).resolve().parent.parent / "lib" / "node_modules"):
        path = base.joinpath(*inner.split("/"))
        if path.is_file():
            return str(path)
    return cli


def wechat(job):
    from .sources import wechat as source
    if sys.platform == "darwin" and not any(Path(p).exists() for p in ("/Applications/WeChat.app", str(Path.home() / "Applications/WeChat.app"))):
        raise Needs("这台电脑上没有装微信。装好、登录后点「重试」。", "retry")
    config = job.config()
    job.tool("wechat-cli", "@canghe_ai/wechat-cli", "微信命令行", configured=config.wechat_binary, field="wechat_binary")
    job.step("正在试读微信")
    got = source.check(job.config())
    if got.get("fda"):
        raise Needs("超级清单后台读不到微信的聊天文件：要在系统设置里打开「完全磁盘访问」", "perm:fda")
    if not got.get("ok"):
        job.user_step("要提取一次微信的读取钥匙（需要你输入一次开机密码）")
        cli = source.binary(job.config())
        if os.name == "nt":
            line = f"Start-Process powershell -Verb RunAs -ArgumentList '-NoExit','-Command','& \"{cli}\" init --force'"
            subprocess.Popen(["powershell", "-NoProfile", "-Command", line], creationflags=toolbox.NO_WINDOW)
            job.waiting("在弹出的窗口里点「是」，等它提取完", action="")
        else:
            from .sessions import open_terminal
            import shlex
            open_terminal(f"sudo env HOME={shlex.quote(str(Path.home()))} {shlex.quote(_wechat_native(cli))} init --force")
            job.waiting("已打开终端：输入开机密码（输入时不显示），回车，等它提取完", action="")
        end = time.time() + WAIT_MINUTES * 60
        while time.time() < end:
            time.sleep(POLL * 5)
            got = source.check(job.config())
            if got.get("ok"):
                break
        else:
            raise MatrixError("还读不到微信：" + str(got.get("error") or "钥匙没提取成功") + "。点「重试」。")
    job.save_config(wechat_enabled=True)
    _set(job.root, "want_wechat", True)
    return f"已接入：读得到 {got.get('chats', 0)} 个最近的聊天"


# ---- 企业微信 / 钉钉：本来就有自己一键接入的流程（sources/connect.py），这里接上进度 -------------------------------------------

def outside(job):
    from .sources import connect
    tool = job.key
    config = job.config()
    if not job.interactive:   # background: only look; signing in by QR code waits for the owner
        got = connect._module(tool).check(config) if connect._module(tool).binary(config) else {"ok": False}
        if got.get("ok"):
            return "已接入"
        raise Needs(f"{NAMES[tool]}要扫码登录：点「去接入」", "retry")
    connect.start(job.root, tool)
    while True:
        v = connect.view(tool)
        if v.get("state") == "ok":
            return v.get("step") or "已接入"
        if v.get("state") == "bad":
            raise MatrixError(v.get("error") or "接入失败")
        if not v:
            raise MatrixError("接入没有开始。点「重试」。")
        text = v.get("step") or "正在接入"
        if v.get("url") or "扫码" in text or "登录" in text:
            job.waiting(text, v.get("url") or "")
        elif "安装" in text:
            job.installing(text, None)
        else:
            job.step(text)
        time.sleep(min(1, POLL))


# ---- 要本人填一下的：Slack、电报、Jira、邮箱 ------------------------------------------------------------------------------------

def slack(job):
    from .sources import slack as source
    tok = source.token(job.config())
    if not tok:
        raise Needs("要你粘贴 Slack 的 User Token（xoxp- 开头）", "open:slack")
    job.step("正在试读 Slack")
    try:
        source.call(tok, "auth.test")
    except Exception as exc:
        raise MatrixError(f"Slack 读不到：{str(exc)[:100]}") from None
    return "已接入"


def telegram(job):
    from .sources import telegram as source
    config = job.config()
    if not source.token(config):
        raise Needs("要你填电报机器人的 token", "open:telegram")
    job.step("正在试读电报")
    got = source.check(config)
    if not got.get("ok"):
        raise MatrixError(got.get("error") or "电报读不到")
    return "已接入" + (f"：@{got['bot']}" if got.get("bot") else "")


def jira(job):
    from .sources import jira as source
    config = job.config()
    if not source.connected(config):
        raise Needs("要你填 Jira 地址、邮箱和 API token", "open:jira")
    job.step("正在试读 Jira")
    try:
        source.call(config, "GET", "/rest/api/3/myself")
    except Exception as exc:
        raise MatrixError(f"Jira 读不到：{str(exc)[:100]}") from None
    return "已接入"


def mail(job):
    from .sources import mail as source
    accounts = source.accounts(job.config())
    if not accounts:
        raise Needs("要你添加一个邮箱（填地址和授权码，或用 Google / Microsoft 登录）", "open:mail")
    bad = []
    for i, account in enumerate(accounts, 1):
        job.step(f"正在试读邮箱 {account.get('address')}（{i}/{len(accounts)}）")
        got = source.check(account)
        if not got.get("ok"):
            bad.append(f"{account.get('address')}：{got.get('error') or '读不到'}")
    if bad:
        raise MatrixError("；".join(bad)[:160])
    return f"已接入 {len(accounts)} 个邮箱"


# ---- Google / Microsoft 等资料、本机各 AI 的资料 ---------------------------------------------------------------------------

def _context_owner(root):
    from . import account_gate
    return account_gate.require(root)["user"]


def context(job):
    """Google / Microsoft / Notion … that were connected: each read once more; one that stopped working is re-authorized."""
    from . import context_sources
    from .config import load
    cfg = load(job.root / "config.yaml")
    owner = _context_owner(job.root)
    names = []
    for kind in context_sources.auth.enabled(job.root):
        job.step(f"正在试读 {kind}")
        try:
            context_sources.sync(job.root, cfg, owner, kind, force=True)
        except Exception as exc:
            raise Needs(f"{kind} 读不到了（{str(exc)[:60]}）：要重新授权", f"open:{kind}") from None
        names.append(kind)
    return "已接入" + (f"：{'、'.join(names)}" if names else "")


def ai(job):
    """The owner's other AIs on this computer: their folders are there and can be read (完全磁盘访问 when they cannot)."""
    from . import aisources
    chosen = [k for k in (_setting(job.root, "profile_checked_sources", {}) or {}) if str(k).startswith("ai:")]
    known = {t["key"]: t for t in aisources.tools()}
    job.step("正在试读本机各 AI 的资料")
    ok, missing, blocked, cloud = [], [], [], []
    for key in chosen:
        tool = known.get(key)
        if not tool or not tool.get("found"):
            missing.append((tool or {}).get("name") or key[3:])
            continue
        if tool.get("cloud"):
            cloud.append(tool["name"])
            continue
        bases = list(dict.fromkeys(Path(base) for _, base, _ in tool.get("places") or []))
        try:
            for base in bases:
                if base.is_dir():
                    with os.scandir(base) as it:
                        next(it, None)
        except PermissionError:
            blocked.append(tool["name"])
            continue
        ok.append(tool["name"])
    if blocked:
        raise Needs(f"读不到 {'、'.join(blocked)} 的资料：要在系统设置里打开「完全磁盘访问」", "perm:fda")
    extra = (f"；没找到 {'、'.join(missing)}" if missing else "") + (f"；{'、'.join(cloud)} 的资料在云端，读不到" if cloud else "")
    return ("已接入：" + "、".join(ok) if ok else "没有可读的本机 AI 资料") + extra


CONNECT = {"feishu": feishu, "wechat": wechat, "wecom": outside, "dingtalk": outside, "slack": slack, "telegram": telegram,
           "jira": jira, "mail": mail, "context": context, "ai": ai}


# ---- which sources are on, running them, what the page sees ---------------------------------------------------------------

def enabled(root, config=None):
    """The sources the owner switched on (chose in the guide, turned on in settings, or already reading)."""
    if config is None:
        from .config import load
        try:
            config = load(Path(root) / "config.yaml")
        except Exception:
            config = None
    want = lambda k: bool(_setting(root, "want_" + k, False))
    get = lambda name, default=None: getattr(config, name, default) if config is not None else default
    on = {
        "feishu": want("feishu") or bool(get("feishu_as_source")) or bool(get("base_token")),
        "wechat": want("wechat") or bool(get("wechat_enabled")),
        "wecom": want("wecom") or bool(get("wecom_enabled")),
        "dingtalk": want("dingtalk") or bool(get("dingtalk_enabled")),
        "slack": want("slack") or bool(get("slack_token")),
        "telegram": want("telegram") or bool(get("telegram_enabled")),
        "jira": want("jira") or bool(get("jira_site")),
        "mail": want("mail") or bool(get("mail_enabled")),
        "context": False,
        "ai": any(str(k).startswith("ai:") for k in (_setting(root, "profile_checked_sources", {}) or {})),
    }
    try:
        from . import context_sources
        on["context"] = bool(context_sources.auth.enabled(Path(root)))
    except Exception:
        pass
    off = set(_setting(root, OFF, []) or [])   # 「不接了」: left alone until the owner chooses it again
    return [k for k in ORDER if on.get(k) and (k not in off or want(k))]


OFF = "sourcesetup_off"
SWITCHES = {"wechat": "wechat_enabled", "wecom": "wecom_enabled", "dingtalk": "dingtalk_enabled",
            "telegram": "telegram_enabled", "mail": "mail_enabled"}


def turn_off(root, key):
    """「不接了」: the owner does not want this source now. Its switch goes off (what it already read stays, a saved
    token or account is kept), it is no longer connected in the background and no longer asked about. Choosing it
    again (「接入」, its switch) brings it back."""
    if key not in CONNECT:
        raise ValueError("不认识要停的是什么。")
    if key not in ("context", "ai"):
        _set(root, "want_" + key, False)
    if key in SWITCHES:
        from .config import load, save
        path = Path(root) / "config.yaml"
        config = load(path)
        if getattr(config, SWITCHES[key], False):
            setattr(config, SWITCHES[key], False)
            save(path, config)
    off = set(_setting(root, OFF, []) or [])
    if key not in off:
        _set(root, OFF, sorted(off | {key}))


def turn_on(root, key):
    """Chosen again: it is connected and asked about as before."""
    off = set(_setting(root, OFF, []) or [])
    if key in off:
        _set(root, OFF, sorted(off - {key}))


def running(key):
    with _LOCK:
        t = _RUNNING.get(key)
        return bool(t and t.is_alive())


def start(root, key, *, interactive=True):
    """Connect this source (in its own thread); a second call while it runs just returns how far it is."""
    if key not in CONNECT:
        raise ValueError("不认识要接的是什么。")
    with _LOCK:
        t = _RUNNING.get(key)
        if t and t.is_alive():
            return record(root, key)
        t = threading.Thread(target=_work, args=(Path(root), key, interactive), daemon=True, name=f"sourcesetup-{key}")
        _RUNNING[key] = t
    job = Job(root, key, interactive)   # written before the thread starts: the page sees 检测中 at once
    t.start()
    return job.data


def _work(root, key, interactive):
    job = Job(root, key, interactive)
    try:
        said = CONNECT[key](job)
        job.update(state="ok", step=said or "已接入", progress=None, error="", action="", url="")
    except Needs as need:
        job.update(state="needs", step=need.text, error="", action=need.action, url=need.url or job.data.get("url", ""), progress=None)
    except MatrixError as exc:
        job.update(state="failed", step="接入失败", error=str(exc)[:200], action="retry", progress=None)
    except Exception as exc:   # never leave the page waiting
        job.update(state="failed", step="接入失败", error=f"{type(exc).__name__}：{str(exc)[:120]}", action="retry", progress=None)
    finally:
        with _LOCK:
            if _RUNNING.get(key) is threading.current_thread():
                _RUNNING.pop(key, None)


def _due(rec, now):
    """In the background: is this source worth looking at again?"""
    if not rec:
        return True
    try:
        updated = datetime.fromisoformat(rec.get("updated") or rec.get("at"))
    except (TypeError, ValueError):
        return True
    if rec.get("state") == "ok":
        return now - updated > timedelta(hours=RECHECK_OK_HOURS)
    if rec.get("state") in ("checking", "installing", "waiting"):   # left over from a run that stopped (a restart)
        return now - updated > timedelta(minutes=WAIT_MINUTES + 5)
    return now - updated > timedelta(minutes=RETRY_MINUTES if rec.get("state") == "failed" else 10)


def auto(root, *, interactive=False, now=None):
    """Every source that is on but not connected: connect it (the guide and switches: interactively; the background: not)."""
    now = now or datetime.now()
    started = []
    for key in enabled(root):
        if running(key):
            continue
        rec = record(root, key)
        if interactive and rec.get("state") != "ok" or not interactive and _due(rec, now):
            start(root, key, interactive=interactive)
            started.append(key)
    return started


def view(root):
    keys = enabled(root)
    jobs = {}
    for key in keys:
        rec = dict(record(root, key))
        if rec and rec.get("state") in ("checking", "installing", "waiting") and not running(key):
            rec.update(state="failed", step="接入中断了", error="超级清单重启过，这一步没做完。点「重试」接着做。", action="retry")
        jobs[key] = rec
    return {"order": keys, "names": {k: NAMES[k] for k in keys}, "jobs": jobs,
            "busy": any(running(k) for k in keys)}


def problems(root):
    """For the card at the top: sources that are on but not connected, each with what to do."""
    v = view(root)
    return [{"key": k, "name": NAMES[k], **v["jobs"][k]} for k in v["order"] if (v["jobs"].get(k) or {}).get("state") in ("needs", "failed")]

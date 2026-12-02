"""系统权限：超级清单要用到哪些、现在开着没有、掉了影响什么、去哪里打开。

按本人选了的功能列（不需要的不列）：
    Mac      完全磁盘访问   读微信、读本机各 AI 的资料、在「桌面」「文稿」这类受保护位置的项目文件夹里干活、数据本身放在那里
             通知           有事要本人处理时提醒（待验收、待答复、AI 来问）
             后台运行       关掉窗口后照样收消息、整理事项、让 AI 干活（登录项 / launchd 的后台任务）
    Windows  通知、开机自启、安装目录和数据目录能读写

谁来查：
    后台自己（还在运行时）  它就是后台的进程，用很小的探针（独立线程、有超时）读数据目录和项目文件夹，读得到就是有权限
    Mac 外壳（Swift）       后台起不来、或被挂起时也能查：在后台同样的进程上下文里跑探针（经「超级清单后台」启动器），
                           再查通知授权和后台登录项，结果写进 ~/Library/Application Support/Superlist/shell-permissions.json，
                           也直接交给页面；外壳要探的路径从这里写的 permissions.json 读（那个位置不受保护）

    needs(root, config)      要哪些权限、各为了什么
    probe(paths, timeout)    读一遍，{路径: ok | denied | hang | missing}；hang 就是今晚那种：被挂起，等不到结果
    view(root, config)       给页面：每项 {key, title, why, state, problem, affects, fix}，off 的列在 off
    write_manifest(root, …)  写给外壳的 permissions.json
    open_settings(key)       打开对应的系统设置页
"""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from .timeutil import TZ

PROBE_TIMEOUT = 3.0     # seconds a read may take before it counts as hung (tonight it never returned)
STALE_MINUTES = 20      # a shell report older than this is not trusted
LABEL = "com.agent-matrix.listen"
MAC_SETTINGS = {
    "fda": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
    "notify": "x-apple.systempreferences:com.apple.Notifications-Settings.extension",
    "background": "x-apple.systempreferences:com.apple.LoginItems-Settings.extension",
}
WIN_SETTINGS = {"notify": "ms-settings:notifications", "background": "ms-settings:startupapps"}
TITLES = {"fda": "完全磁盘访问", "notify": "通知", "background": "后台运行", "storage": "文件夹读写"}
AFFECTS = {   # one short line; the page builds 完全磁盘访问's from what it is used for (uses)
    "fda": "后台读不到这些文件夹",
    "notify": "有事找你时不会弹提醒",
    "background": "关掉窗口后不收消息，AI 不干活",
    "storage": "存不了数据，也没法更新",
}
FIX = {
    "fda": "在「完全磁盘访问」里把「超级清单后台」关掉再打开（不在列表里就点「＋」加上），回来点「已开启，检测」",
    "notify": "在「通知」里找到「超级清单」，打开「允许通知」",
    "background": "在「登录项与扩展」的「允许在后台」里打开「超级清单后台」",
    "storage": "确认这个文件夹没有被设成只读，杀毒软件没有拦它；或者换一个数据目录",
}


def _home(home=None):
    return Path(home or Path.home())


def mac(platform=None):
    return (platform or sys.platform) == "darwin"


def protected(path, home=None):
    """A place macOS keeps from programs without permission (桌面、文稿、下载、iCloud / 网盘、外接磁盘)."""
    p, h = Path(str(path)).expanduser(), _home(home)
    places = [h / "Desktop", h / "Documents", h / "Downloads", h / "Library" / "Mobile Documents", h / "Library" / "CloudStorage",
              h / "Library" / "Containers", h / "Pictures", Path("/Volumes")]
    try:
        p = p.absolute()
    except OSError:
        return False
    return any(p == base or base in p.parents for base in places)


def _place(path, home=None):
    h = _home(home)
    for name, label in (("Desktop", "桌面"), ("Documents", "文稿"), ("Downloads", "下载")):
        base = h / name
        if Path(path) == base or base in Path(path).parents:
            return label
    return "受保护的位置"


def project_folders(root):
    """The folders AI works in: the projects' own, and the folder projects without one get (默认 ~/Documents/超级清单)
    once it exists."""
    out = []
    try:
        from . import projects
        out += list(projects.folders_map(root).values())
    except Exception:
        pass
    try:   # the shared one only once AI has worked there: an unused default asks for nothing
        from . import ownerdir
        shared = ownerdir.work_root(root)
        if shared.exists():
            out.append(str(shared))
    except Exception:
        pass
    return list(dict.fromkeys(x for x in out if x))


def _wechat_on(config):
    return bool(getattr(config, "wechat_enabled", False))


def _ai_sources(root):
    try:
        from .thread import setting
        return [k for k in (setting(Path(root), "profile_checked_sources", {}) or {}) if str(k).startswith("ai:")]
    except Exception:
        return []


NOTIFY_WHY = "新事项、事项变化、待验收、AI 提问等，第一时间用系统通知告诉你"


def _fda_line(uses, places, data_place):
    """完全磁盘访问 in one line: what it reads, where AI works, and that the background needs it to start."""
    reads = [w for k, w in (("wechat", "微信聊天"), ("ai", "各 AI 的记忆、对话")) if k in uses]
    parts = (["读" + "和".join(reads)] if reads else []) + ([f"在{'、'.join(places)}里的项目中干活"] if "folders" in uses else [])
    line = "，".join(parts)
    if "data" in uses:
        line = (line + "；没有它后台起不来") if line else f"超级清单的数据在{data_place}里，没有它后台起不来"
    return line


def needs(root, config=None, *, home=None, platform=None):
    """[{key, title, why: [一行], uses, paths}]: what the features the owner chose need, nothing else."""
    out = []
    if mac(platform):
        uses, paths, places = [], [], []
        if protected(root, home):
            uses.append("data")
            paths.append(str(Path(root) / "config.yaml"))
        if config is not None and _wechat_on(config):
            uses.append("wechat")
        folders = [f for f in project_folders(root) if protected(f, home)]
        if folders:
            uses.append("folders")
            places = list(dict.fromkeys(_place(f, home) for f in folders))
            paths += folders
        if _ai_sources(root):
            uses.append("ai")
        if uses:
            out.append({"key": "fda", "title": TITLES["fda"], "why": [_fda_line(uses, places, _place(root, home))], "uses": uses, "paths": paths})
        out.append({"key": "notify", "title": TITLES["notify"], "why": [NOTIFY_WHY], "paths": []})
        out.append({"key": "background", "title": TITLES["background"], "why": ["开机后自己在后台运行：照常收消息、让 AI 干活"], "paths": []})
    else:
        out.append({"key": "notify", "title": TITLES["notify"], "why": [NOTIFY_WHY], "paths": []})
        out.append({"key": "background", "title": "开机自启", "why": ["开机后自己在后台运行：照常收消息、让 AI 干活"], "paths": []})
        out.append({"key": "storage", "title": TITLES["storage"], "why": ["存数据、自己更新"], "paths": [str(root)]})
    return out


# ---- looking -----------------------------------------------------------------------------------------------------------

def _read_one(path):
    p = Path(path)
    if not p.exists():
        return "missing"
    try:
        if p.is_dir():
            with os.scandir(p) as it:
                next(it, None)
        else:
            with open(p, "rb") as f:
                f.read(1)
        return "ok"
    except PermissionError:
        return "denied"
    except InterruptedError:
        return "hang"   # what a blocked read ends in when it is finally interrupted
    except OSError as exc:
        return "denied" if getattr(exc, "errno", 0) in (1, 13) else "error"


def probe(paths, timeout=PROBE_TIMEOUT):
    """{path: ok | denied | hang | missing | error}: each read in its own thread; one that does not come back within the
    timeout is hung (macOS sometimes holds a read of a protected folder instead of refusing it)."""
    out = {}
    for path in dict.fromkeys(str(p) for p in paths or []):
        box = {}
        t = threading.Thread(target=lambda p=path: box.setdefault("r", _read_one(p)), daemon=True)
        t.start()
        t.join(timeout)
        out[path] = box.get("r", "hang")
    return out


def _writable(folder):
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe_file = folder / f".write-check-{os.getpid()}"
        probe_file.write_text("ok", encoding="utf-8")
        ok = probe_file.read_text(encoding="utf-8") == "ok"
        probe_file.unlink(missing_ok=True)
        return ok
    except OSError:
        return False


HUNG_AT_START = ("Interrupted system call", "error evaluating path")   # Python could not even read its own files


def _log_says_hung(log, size=32768):
    try:
        with open(log, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - size))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return False
    return all(mark in tail for mark in HUNG_AT_START)


def launchd_job(uid=None, run=subprocess.run):
    """The launch agent that runs the background: {state: on | off | unknown, why: disabled | missing | crashing,
    last_exit, hung_at_start}. Switched off in 登录项 (launchd marks it disabled), not installed, or starting and exiting
    over and over (then a stand-in may be serving, and after a restart of the Mac nothing comes back by itself)."""
    import re
    uid = os.getuid() if uid is None else uid
    try:
        disabled = run(["launchctl", "print-disabled", f"gui/{uid}"], capture_output=True, text=True, timeout=5).stdout
        if f'"{LABEL}" => disabled' in disabled or f'"{LABEL}" => true' in disabled:
            return {"state": "off", "why": "disabled"}
        loaded = run(["launchctl", "print", f"gui/{uid}/{LABEL}"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {"state": "unknown"}
    if loaded.returncode != 0:
        return {"state": "off", "why": "missing"}
    text = loaded.stdout or ""
    state = re.search(r"^\s*state = (.+)$", text, re.M)
    last = re.search(r"^\s*last exit code = (-?\d+)", text, re.M)
    log = re.search(r"^\s*stderr path = (.+)$", text, re.M)
    last = int(last.group(1)) if last else None
    if (state.group(1).strip() if state else "") != "running" and last not in (None, 0):
        return {"state": "off", "why": "crashing", "last_exit": last, "hung_at_start": bool(log) and _log_says_hung(log.group(1).strip())}
    return {"state": "on", "last_exit": last}


def background_mac(uid=None, run=subprocess.run):
    """on | off | unknown (see launchd_job)."""
    return launchd_job(uid, run)["state"]


def _job_problem(job):
    if job.get("why") == "disabled":
        return "登录项里「超级清单后台」被关掉了"
    if job.get("why") == "missing":
        return "后台任务没有装上（launchd 里找不到它）"
    if job.get("why") == "crashing":
        return (f"后台任务自己起不来：每次启动都马上退出（最近一次退出码 {job.get('last_exit')}）。"
                "现在在跑的是临时启动的后台，重启电脑后不会自己起来")
    return ""


def install_dir_windows(exe=None):
    """The installed program's folder ({localappdata}\\Programs\\Xinxiang: python\\pythonw.exe inside), None from a source checkout."""
    exe = Path(exe or sys.executable)
    top = exe.parent.parent
    return top if exe.parent.name.lower() == "python" and (top / "xinxiang.ico").exists() else None


STARTUP_LINK = "Microsoft/Windows/Start Menu/Programs/Startup/超级清单.lnk"


def windows_checks(root, *, install_dir=None, registry=None):
    """{notify, background, storage: on | off | unknown, detail}: Windows asks no permission, but each can be switched off.
    registry(path, name) → value or None (winreg on Windows; a stand-in in tests)."""
    if registry is None:
        def registry(path, name):
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                    return winreg.QueryValueEx(k, name)[0]
            except (ImportError, OSError):
                return None
    out = {}
    toast = registry(r"Software\Microsoft\Windows\CurrentVersion\PushNotifications", "ToastEnabled")
    from .wintoast import APP_ID
    mine = registry("Software\\Microsoft\\Windows\\CurrentVersion\\Notifications\\Settings\\" + APP_ID, "Enabled")
    out["notify"] = "off" if toast == 0 or mine == 0 else "on" if toast == 1 else "unknown"
    # the installer's 「开机自动启动」 is a shortcut in the Startup folder; 任务管理器 / 设置 switch it off in StartupApproved
    startup_link = Path(os.environ.get("APPDATA") or "") / STARTUP_LINK
    approved = registry(r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder", "超级清单.lnk")
    disabled = isinstance(approved, (bytes, bytearray)) and len(approved) > 0 and approved[0] in (1, 3)   # 02 on, 03 off
    out["background"] = "off" if disabled or not startup_link.exists() else "on"
    out["startup_link"] = "disabled" if disabled else ("ok" if startup_link.exists() else "missing")
    dirs = [str(root)] + ([str(install_dir)] if install_dir else [])
    bad = [d for d in dirs if not _writable(Path(d) / "state" if d == str(root) else Path(d))]
    out["storage"] = "off" if bad else "on"
    out["detail"] = {"storage": bad}
    return out


# ---- what the shell said, and what the page is told -------------------------------------------------------------------

def shared_dir(home=None):
    """Not a protected place: the shell (which may hold no permission itself) and the background both reach it."""
    return _home(home) / "Library" / "Application Support" / "Superlist"


def write_manifest(root, config=None, *, home=None, platform=None):
    """permissions.json for the shell: what to probe and what is needed. Written whenever the background is up."""
    items = needs(root, config, home=home, platform=platform)
    data = {"at": datetime.now(TZ).isoformat(timespec="seconds"), "root": str(root),
            "paths": [p for x in items for p in x["paths"]] or [str(Path(root) / "config.yaml")],
            "needs": [x["key"] for x in items], "label": LABEL}
    folder = shared_dir(home)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / "permissions.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(folder / "permissions.json")
    except OSError:
        pass
    return data


def shell_report(home=None, now=None):
    """The shell's last look ({at, probe: {path: state}, notify, background}), or {} when there is none or it is old."""
    try:
        data = json.loads((shared_dir(home) / "shell-permissions.json").read_text(encoding="utf-8"))
        at = datetime.fromisoformat(str(data.get("at")))
        if ((now or datetime.now(TZ)) - at).total_seconds() > STALE_MINUTES * 60:
            return {}
        return data
    except (OSError, ValueError, TypeError):
        return {}


def _folder_problem(states, home=None):
    bad = {p: s for p, s in (states or {}).items() if s in ("hang", "denied")}
    if not bad:
        return ""
    names = "、".join(dict.fromkeys(Path(p).parent.name if Path(p).suffix else Path(p).name for p in bad))
    how = "读的时候被系统挂起，等不到结果" if "hang" in bad.values() else "被系统拒绝读取"
    return f"后台读不到「{names}」：{how}，多半是完全磁盘访问失效"


def view(root, config=None, *, home=None, platform=None, self_check=True, shell=None, background=None, windows=None):
    """For the page (设置、新手引导、顶部的卡片)：[{key, title, why, state, problem, affects, fix, settings}], and off."""
    items = needs(root, config, home=home, platform=platform)
    shell = shell_report(home) if shell is None else shell
    out = []
    if mac(platform):
        mine = probe([p for x in items if x["key"] == "fda" for p in x["paths"]]) if self_check else {}
        job = launchd_job() if self_check and not background and not shell.get("background") else {}
        for x in items:
            state, problem = "unknown", ""
            if x["key"] == "fda":
                seen = {**(shell.get("probe") or {}), **mine}
                problem = _folder_problem(seen, home)
                if not problem and job.get("hung_at_start"):   # this process reads fine, but the background task cannot
                    problem = "后台任务启动时读不到你的文件夹：读的时候被系统挂起，多半是完全磁盘访问失效"
                state = "off" if problem else ("on" if seen else "unknown")
            elif x["key"] == "notify":
                said = shell.get("notify")
                state = {"authorized": "on", "provisional": "on", "denied": "off"}.get(said, "unknown")
                if said == "notDetermined":
                    state, problem = "off", "还没有允许超级清单发通知"
                elif state == "off":
                    problem = "超级清单的通知被关掉了"
            elif x["key"] == "background":
                said = background or shell.get("background") or job.get("state") or "unknown"
                state = said if said in ("on", "off") else "unknown"
                problem = (shell.get("background_detail") or _job_problem(job)
                           or "「超级清单后台」不在后台运行（登录项里被关掉，或后台任务没装上）") if state == "off" else ""
            fix, go = FIX[x["key"]], x["key"]
            crashing = job.get("why") == "crashing" or (shell.get("background") == "off" and shell.get("last_exit") not in (None, 0))
            if x["key"] == "background" and state == "off" and crashing and "fda" in [y["key"] for y in out if y["state"] == "off"]:
                fix, go = "先处理上面的「完全磁盘访问」：把「超级清单后台」关掉再打开。它好了，后台任务就能自己起来", "fda"
            elif x["key"] == "background" and state == "off" and crashing:
                fix = "打开日志文件夹看 listen.log 最后的报错，或在菜单栏点「重启监听」；还不行就把诊断信息发给我们"
            out.append({**x, "state": state, "problem": problem, "affects": AFFECTS[x["key"]], "fix": fix,
                        "settings": MAC_SETTINGS[go], "open": go})
    else:
        seen = windows if windows is not None else (windows_checks(root, install_dir=install_dir_windows()) if self_check else {})
        for x in items:
            state = seen.get(x["key"], "unknown")
            problem = ""
            if state == "off":
                problem = {"notify": "Windows 的通知被关掉了",
                           "background": "开机自启的快捷方式不见了" if seen.get("startup_link") == "missing" else "超级清单的开机自启被关掉了",
                           "storage": "这些文件夹写不进去：" + "、".join((seen.get("detail") or {}).get("storage") or [])}[x["key"]]
            out.append({**x, "state": state, "problem": problem, "affects": AFFECTS[x["key"]],
                        "fix": {"notify": "在「设置 → 系统 → 通知」里打开通知，并允许超级清单",
                                "background": "在「设置 → 应用 → 启动」里打开「超级清单」", "storage": FIX["storage"]}[x["key"]],
                        "settings": WIN_SETTINGS.get(x["key"], str(root))})
    out = [_owner_switch(root, x) for x in out]
    return {"platform": "mac" if mac(platform) else "windows", "items": out, "off": [x["key"] for x in out if x["state"] == "off"],
            "checked_at": shell.get("at") or datetime.now(TZ).isoformat(timespec="seconds")}


# ---- the owner's own switches: notifications and the background can be turned off here, and on again -----------------

OWNER_OFF = "background_off"


def _owner_switch(root, x):
    """closed = the owner turned it off in 超级清单 (not a problem to nag about); notify also carries the quiet hours.
    What was detected is kept (detected, detected_problem), so a switch flipped later is applied to the same look."""
    from .thread import setting
    x = {**x, "detected": x.get("detected", x["state"]), "detected_problem": x.get("detected_problem", x.get("problem", ""))}
    x.update(state=x["detected"], problem=x["detected_problem"])
    if x["key"] == "notify":
        from . import notices
        s = notices.settings(root)
        x = {**x, "enabled": s["enabled"], "quiet_hours": s["quiet"]}
        if not s["enabled"]:
            x.update(state="closed", problem="")
    elif x["key"] == "background" and setting(Path(root), OWNER_OFF, False):
        x = {**x, "owner_off": True}
        if x["state"] != "on":
            x.update(state="closed", problem="")
    return x


def packaged():
    """The app that carries its own Python (its background is the app's child; the app is the login item)."""
    return "/Contents/Resources/runtime/" in str(Path(sys.executable).resolve())


def set_background(root, on, *, platform=None, uid=None, run=subprocess.run, home=None):
    """Turn running in the background (at login / with Windows) off or on again. Returns {ok, shell}: shell = the Mac app
    has to do it itself (the packaged app's login item belongs to it)."""
    from .thread import set_setting
    set_setting(Path(root), OWNER_OFF, not on)
    if mac(platform):
        if packaged():
            return {"ok": True, "shell": True}
        uid = os.getuid() if uid is None else uid
        target = f"gui/{uid}/{LABEL}"
        try:
            if not on:
                run(["launchctl", "disable", target], capture_output=True, timeout=10)
                return {"ok": True, "shell": False}
            run(["launchctl", "enable", target], capture_output=True, timeout=10)
            if run(["launchctl", "print", target], capture_output=True, timeout=10).returncode != 0:
                plist = _home(home) / "Library" / "LaunchAgents" / f"{LABEL}.plist"
                run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)], capture_output=True, timeout=20)
            run(["launchctl", "kickstart", target], capture_output=True, timeout=10)   # no -k: a running one goes on
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "shell": False}
        return {"ok": True, "shell": False}
    link = Path(os.environ.get("APPDATA") or "") / STARTUP_LINK
    if not on:
        try:
            link.unlink(missing_ok=True)
        except OSError:
            return {"ok": False, "shell": False}
        return {"ok": True, "shell": False}
    return {"ok": link.exists() or restore_startup_windows(run=run), "shell": False}


CACHE = "permissions:last"


def refresh(root, config=None):
    """The background's own look (it is the background's process: what it can read, the background can), kept for the
    page, and the list for the shell. The listener calls it at start and every few minutes."""
    from .thread import set_setting
    write_manifest(root, config)
    seen = view(root, config)
    set_setting(Path(root), CACHE, seen)
    return seen


def cached(root, config=None):
    """What the page shows without looking again (a look may wait seconds on a hung folder): the last look, with the
    shell's newer report folded in."""
    from .thread import setting
    last = setting(Path(root), CACHE, None)
    if not isinstance(last, dict) or not last.get("items"):
        return view(root, config, self_check=False)
    shell = shell_report()
    if shell and str(shell.get("at") or "") > str(last.get("checked_at") or ""):
        return view(root, config, self_check=False, shell=shell)
    items = [_owner_switch(root, x) for x in last["items"]]   # switches flipped since the last look count at once
    return {**last, "items": items, "off": [x["key"] for x in items if x["state"] == "off"]}


def open_settings(key, *, app_path="", platform=None, run=subprocess.run):
    """Open the settings page for this permission (and, for 完全磁盘访问, show the app to add in Finder)."""
    if mac(platform):
        url = MAC_SETTINGS.get(key)
        if not url:
            return False
        run(["open", url], timeout=20)
        if key == "fda" and app_path:
            run(["open", "-R", app_path], timeout=20)
        return True
    if key == "storage":   # nothing to switch on: show the folder that cannot be written
        target = str(app_path or "")
    elif key == "background" and not (Path(os.environ.get("APPDATA") or "") / STARTUP_LINK).exists() and restore_startup_windows(run=run):
        return True   # the shortcut was gone (not switched off): put it back, as the installer made it
    else:
        target = WIN_SETTINGS.get(key)
    if not target:
        return False
    os.startfile(target) if hasattr(os, "startfile") else run(["cmd", "/c", "start", "", target], timeout=20)
    return True


def restore_startup_windows(*, exe=None, run=subprocess.run):
    """Make the Startup-folder shortcut the installer makes for 「开机自动启动」 again (only for an installed copy)."""
    top = install_dir_windows(exe)
    appdata = os.environ.get("APPDATA")
    if not top or not appdata:
        return False
    link, python = Path(appdata) / STARTUP_LINK, top / "python" / "pythonw.exe"
    q = lambda v: "'" + str(v).replace("'", "''") + "'"
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(link)});$s.TargetPath={q(python)};"
              f"$s.Arguments='-I -X utf8 -m agent_matrix.winclient --no-window';$s.WorkingDirectory={q(top)};"
              f"$s.IconLocation={q(top / 'xinxiang.ico')};$s.Save()")
    try:
        run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], timeout=30, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return link.exists()

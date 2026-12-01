"""本机资料按账号分开：每个账号一个数据空间，资料跟着账号走。

数据目录（Mac 是程序所在的目录，Windows 是 %LOCALAPPDATA%\\Xinxiang）下：

    accounts/index.json   哪个账号用哪个目录、现在登录的是谁（current）
    accounts/README.md    同样的内容，写给人和其他 AI 看
    accounts/<账号>/       其他账号的资料，结构和数据目录本身一样（config.yaml、state/、notes/ …）

数据目录本身就是第一个账号的空间：原来就有归属的资料归原主人；没有归属的，归第一个登录的账号（不再问）。
之后在这台电脑上登录的别的账号，各用 accounts/ 下自己的目录。换一个账号登录，就进那个账号自己的空间，
别人的资料原封不动，换回来时还在。资料不加密，其他程序照常能读。

谁登录，就只为谁的空间跑后台：登录成功时登录信息直接写进这个账号自己的空间；若和正在运行的空间不同，
停掉旧空间的 AI 员工，后台重新启动进新空间（Mac 原地重启，Windows 由客户端立刻再起）。
"""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

FOLDER = "accounts"
INDEX = "index.json"
JOURNAL = ".migrating.json"
LEGACY_OWNER = "state/workspace-owner.json"   # the old one-owner binding; read once by the migration, then left as it was
# Login files that belong to the account signed in (moved with it); the rest of state/cloud stays with its space.
LOGIN_FILES = ("account.json", "entitlement.json", "cache.json")
SHARED_FILES = ("pinned.json", "clock.json")   # copied: per-account entries / the server's key / the clock
# Settings of this computer, not of an account: a new account's space starts with these and defaults for the rest.
DEVICE_FIELDS = ("app_port", "cloud_cn_url", "cloud_global_url", "lark_binary", "wechat_binary", "wecom_binary",
                 "dingtalk_binary", "worker_codex", "worker_claude", "worker_gemini")
RESTART_CODE = 75   # the listener asks its Windows client to start it again, now for another account's space

_lock = threading.RLock()
restartable = False   # set by the background program itself; elsewhere (tests, tools) a switch only updates the index


def key(server, user_id):
    """Same as the old owner key: the account on that account service."""
    return hashlib.sha256((str(server).rstrip("/") + "\0" + str(user_id)).encode()).hexdigest()


def base_of(root):
    """The data folder this space belongs to (a space under accounts/ points back up)."""
    root = Path(root).resolve()
    if root.parent.name == FOLDER and (root.parent / INDEX).is_file():
        return root.parent.parent
    return root


def index_path(base):
    return Path(base) / FOLDER / INDEX


def load(base):
    try:
        data = json.loads(index_path(base).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("accounts"), dict):
        raise ValueError("本机账号目录索引无法读取，请从备份恢复")
    folders = set()
    for entry in data["accounts"].values():
        path = space(base, entry)
        if path in folders:
            raise ValueError("多个账号使用了同一资料目录")
        folders.add(path)
    if data.get("current") is not None and data["current"] not in data["accounts"]:
        raise ValueError("当前账号没有资料目录")
    return data


def _write_text(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _write_json(path, data):
    _write_text(path, json.dumps(data, ensure_ascii=False, indent=1))


def save(base, data):
    base = Path(base)
    _write_text(base / FOLDER / "README.md", readme(base, data))
    _write_json(index_path(base), data)


def readme(base, data):
    rows = []
    for k, a in sorted(data["accounts"].items(), key=lambda kv: kv[1].get("created_at", "")):
        where = "数据目录本身（accounts/ 的上一级）" if a["dir"] == "." else f"{a['dir']}/"
        rows.append(f"| {a.get('label') or k[:12]} | {where} | {'当前登录' if k == data.get('current') else ''} |")
    return "\n".join([
        "# 本机账号资料（超级清单）",
        "",
        "超级清单的资料按账号分开存放：每个账号一个空间，结构都一样（config.yaml、state/*.db、notes/ 等）。",
        "资料不加密，可以直接读。换一个账号登录只会进那个账号自己的空间，别人的资料不动。",
        "",
        "| 账号 | 资料目录 | 当前 |",
        "| --- | --- | --- |",
        *rows,
        "",
        "要读当前登录账号的资料：看 accounts/index.json 里的 current，在 accounts 里找到它的 dir（\".\" 表示数据目录本身）。",
        "这个文件由程序维护，改账号时会重写；不要手改 index.json。",
        "",
    ])


def space(base, entry):
    base = Path(base)
    if entry["dir"] == ".":
        return base
    relative = Path(entry["dir"])
    target = base / relative
    if (len(relative.parts) != 2 or relative.parts[0] != FOLDER or relative.name in (".", "..")
            or target.resolve() != base.resolve() / relative or relative.name.startswith(".")):
        raise ValueError("账号资料目录无效")
    return target


def current(base):
    """The space the program runs for now: the account last signed in on this computer (the data folder itself
    until anyone has signed in, or before the background program has moved an older folder over). Reads only."""
    base = Path(base)
    data = load(base) or {}
    entry = data.get("accounts", {}).get(data.get("current") or "")
    return space(base, entry) if entry else base


def resolve(root):
    """For a program started in the data folder: the folder of the account signed in now."""
    return current(base_of(root))


def resolve_config(path):
    """A --config left at the data folder's own config.yaml means the current account's; one inside a space stays."""
    path = Path(path).resolve()
    if base_of(path.parent) != path.parent:
        return path   # already inside accounts/<…>
    return resolve(path.parent) / path.name


def command_config(parser, path):
    """An unbound command follows the account. A previous account's callback must stop instead."""
    from .instance_command import check_config
    bound = os.environ.get("XINXIANG_BOUND_ROOT")
    check_config(parser, path)
    folder = Path(path).resolve().parent
    active = resolve(folder)
    if (bound or base_of(folder) != folder) and folder != active:
        parser.error("这个账号已经切换，请在当前账号重新打开操作。")
    return active / Path(path).name


def token_path(root):
    """The token the page and the background share: one per computer (the Windows client checks it at start)."""
    return base_of(root) / "state" / "app-token"


@contextmanager
def _exclusive(base):
    """One process at a time changes the index (two windows opened at once, the background and a tool)."""
    from .state import exclusive_lock
    (Path(base) / "state").mkdir(parents=True, exist_ok=True)
    with _lock, exclusive_lock(Path(base) / "state" / "accounts-lock", wait=30):
        yield


def _slug(label, k):
    text = re.sub(r"[^\w.@+-]+", "-", str(label or "").strip().lower()).strip("-.")[:60]
    return f"{text}-{k[:8]}" if text else k[:16]


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _new_space(base, folder):
    """An empty space for a new account: this computer's own settings, defaults for everything else."""
    from .config import load as load_config, save as save_config
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state").mkdir(exist_ok=True)
    (folder / "logs").mkdir(exist_ok=True)
    config = folder / "config.yaml"
    if config.exists():
        return
    fresh = load_config(folder / "config.yaml")   # the defaults
    fresh.item_store = "device"
    fresh.chat_watch_enabled = fresh.feishu_tasks_enabled = fresh.meeting_watch_enabled = False
    fresh.prework_enabled = True
    fresh.brief_channel = "local"
    if (Path(base) / "config.yaml").exists():
        mine = load_config(Path(base) / "config.yaml")
        for field in DEVICE_FIELDS:
            if hasattr(mine, field):
                setattr(fresh, field, getattr(mine, field))
    save_config(config, fresh)


def for_login(root, server, user_id, label="", *, land=None):
    """Where this account's sign-in and data go: (space, switched). Registers a new account on first sign-in."""
    base = base_of(root)
    k = key(server, user_id)
    with _exclusive(base):
        data = load(base) or migrate(base, locked=True) or {"version": 1, "current": None, "accounts": {}}
        entry = data["accounts"].get(k)
        if not entry:
            taken = any(a["dir"] == "." for a in data["accounts"].values())
            entry = {"dir": "." if not taken else f"{FOLDER}/{_slug(label, k)}", "created_at": _now()}
            data["accounts"][k] = entry
        if label:
            entry["label"] = label
        entry.update(server=str(server).rstrip("/"), user_id=str(user_id), last_login=_now())
        target = space(base, entry)
        if entry["dir"] != ".":
            _new_space(base, target)
        if land is not None:
            # Device registration may fail. Publish the new space only after sign-in succeeds.
            land(target)
        data["current"] = k
        save(base, data)
    return target, target.resolve() != Path(root).resolve()


def owner_of(root):
    """The account key this space belongs to, or None (not registered yet)."""
    base = base_of(root)
    data = load(base) or {}
    root = Path(root).resolve()
    for k, entry in (data.get("accounts") or {}).items():
        if space(base, entry).resolve() == root:
            return k
    return None


# ---- one-time move from the one-owner data folder -------------------------------------------------------------

def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def migrate(base, locked=False):
    """The first start with spaces: the data folder becomes its owner's space. Backed up first; safe to run again
    and to resume after an interruption (the plan is written before anything moves, the index last)."""
    base = Path(base)
    data = load(base)
    journal_path = base / FOLDER / JOURNAL
    if data and not journal_path.exists():
        return data
    if not locked:
        with _exclusive(base):
            return migrate(base, locked=True)
    if data:
        journal_path.unlink(missing_ok=True)
        return data
    plan = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path.exists() else None
    if not plan:
        cloud = base / "state" / "cloud"
        owner = (json.loads((base / LEGACY_OWNER).read_text()) if (base / LEGACY_OWNER).exists() else {}).get("owner")
        signed = _read_json(cloud / "account.json")
        signed_key = key(signed["server"], signed["user_id"]) if signed and signed.get("server") and signed.get("user_id") else None
        accounts, move = {}, None
        if owner:
            accounts[owner] = {"dir": ".", "created_at": _now(), "from": "workspace-owner"}
        if signed_key:
            label = next((i.get("email") for i in ((_read_json(cloud / "cache.json") or {}).get("identities") or [])
                          if isinstance(i, dict) and i.get("email")), "")
            entry = accounts.get(signed_key) or {"created_at": _now()}
            if signed_key not in accounts:
                # Signed in with another account than the data's owner: that account gets its own new space and
                # its sign-in goes there. Without an owner, the one signed in owns the folder (no question asked).
                entry["dir"] = "." if not owner else f"{FOLDER}/{_slug(label, signed_key)}"
                accounts[signed_key] = entry
            entry.update(server=signed["server"].rstrip("/"), user_id=signed["user_id"], **({"label": label} if label else {}))
            if entry["dir"] != ".":
                move = {"to": entry["dir"], "user_id": signed["user_id"]}
        plan = {"version": 1, "at": _now(), "current": signed_key or owner, "accounts": accounts, "move": move,
                "backup": f"backups/account-spaces-{datetime.now():%Y%m%d-%H%M%S}"}
        _write_json(journal_path, plan)
    # plan.json marks a complete backup. No source files move until it exists.
    if not (base / plan["backup"] / "plan.json").is_file():
        _backup(base, plan)
    if plan.get("move"):
        _move_login(base, base / plan["move"]["to"], plan["move"]["user_id"])
    data = {"version": 1, "current": plan.get("current"), "accounts": plan["accounts"], "migrated_at": plan["at"],
            "backup": plan["backup"]}
    if not data["accounts"]:
        data["current"] = None
    save(base, data)
    journal_path.unlink(missing_ok=True)
    return data


def _backup(base, plan):
    """What the migration may touch: the old owner file and the sign-in files, plus the plan."""
    dest = Path(base) / plan["backup"]
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    from . import db
    state = Path(base) / "state"
    (dest / "state").mkdir(exist_ok=True)
    for source in state.glob("*.db"):
        db.backup(source, dest / "state" / source.name)
    for path in (Path(base) / "config.yaml", Path(base) / LEGACY_OWNER, *(Path(base) / "state/cloud").glob("*.json")):
        if path.is_file():
            target = dest / path.relative_to(base)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    keys = Path(base) / "state/cloud/keys"
    if keys.is_dir():
        shutil.copytree(keys, dest / "state/cloud/keys", dirs_exist_ok=True)
    _write_json(dest / "plan.json", plan)


def _move_login(source_root, target, user_id):
    """The signed-in account's login from one space into its own (idempotent: done parts are skipped)."""
    _new_space(base_of(source_root), target)
    source, dest = Path(source_root) / "state/cloud", Path(target) / "state/cloud"
    dest.mkdir(parents=True, exist_ok=True)
    for name in LOGIN_FILES:
        if (source / name).is_file():
            os.replace(source / name, dest / name)
    # Legacy quota files contain chat names and meeting topics of the original workspace.
    # Keep them there. Only transfer explicitly account-keyed records for the signed-in user.
    for name in ("devices.json", "membership.json"):
        records = _read_json(source / name) or {}
        if user_id in records:
            held = _read_json(dest / name) or {}
            held[user_id] = records.pop(user_id)
            _write_json(dest / name, held)
            _write_json(source / name, records)
    for name in SHARED_FILES:
        if (source / name).is_file() and not (dest / name).exists():
            shutil.copy2(source / name, dest / name)
    own_key = source / "keys" / f"{user_id}.key"
    if own_key.is_file() and not (dest / "keys" / own_key.name).exists():
        (dest / "keys").mkdir(exist_ok=True)
        os.replace(own_key, dest / "keys" / own_key.name)


def relocate(root, account):
    """A sign-in found in a space that is not its account's: move it to that account's space and open there."""
    target, switched = for_login(root, account["server"], account["user_id"])
    if switched:
        _move_login(root, target, account["user_id"])
        stop_worker(root)
        restart_soon()
    return target


# ---- after a switch: only the new account's space runs ---------------------------------------------------------

def stop_worker(root):
    """The AI employee working in a space (and what it started) stops: its account is no longer signed in."""
    from .procs import alive, started
    status = _read_json(Path(root) / "state/worker.json") or {}
    pid = status.get("pid")
    if not status.get("running") or not pid or not alive(pid):
        return False
    if not status.get("process_stamp") or started(pid) != status["process_stamp"]:
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20, check=True)
        else:
            os.killpg(int(pid), signal.SIGTERM)   # started in its own session: the jobs go with it
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return True


_restart_pending = threading.Event()
before_restart = None
pause_sources = None


def restart_soon(delay=0.8):
    """Start the background program again, now for the account just signed in (after the reply has gone out)."""
    if not restartable:
        return False

    with _lock:
        if _restart_pending.is_set():
            return True
        _restart_pending.set()
    def go():
        try:
            if before_restart:
                before_restart()
        finally:
            time.sleep(delay)  # let the HTTP response finish
            _restart_process()

    # Cleanup wakes the main loop and it may return immediately. Start a non-daemon
    # handover *before* waking it so interpreter shutdown cannot swallow code 75 or exec.
    threading.Thread(target=go, daemon=False, name="xinxiang-switch").start()
    return True



def _restart_process():
    if os.name == "nt" and os.environ.get("XINXIANG_CLIENT") == "1":
        print("account space switch: requesting client restart (75)", flush=True)
        os._exit(RESTART_CODE)
    os.chdir(base_of(os.getcwd()))
    argv = list(getattr(sys, "orig_argv", None) or [sys.executable, *sys.argv])
    if os.name != "nt":
        os.execv(sys.executable, argv)
    subprocess.Popen(argv, cwd=os.getcwd(), creationflags=0x08000000)
    os._exit(0)

"""几个订阅账号换着用（这台电脑上）：Claude Code、Codex 各自可以再登几个账号，在「驱动小清」里选当前用哪个。

每个多出来的账号是一个自己的设置文件夹（Claude 认 CLAUDE_CONFIG_DIR，Codex 认 CODEX_HOME），在那里走官方登录，
登录只存在那个账号里；小清不读、不搬登录凭证。平时的技能、插件、设置和会话记录接到本人原来的设置上，
所以换账号不丢做事的习惯，接着聊的会话也接得上。「默认」就是本人在终端里用的那个。

    listing(name)          这个 AI 的账号：默认 + 多加的
    add(name) / remove(name, id) / choose(name, id) / chosen(name)
    env(name, id=None)     用这个账号跑时要加的环境变量（默认是 {}）
"""
import json
import os
from pathlib import Path
import re
import shutil
import uuid

NAMES = ("claude", "codex")
VAR = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
# what a new account shares with the owner's usual setup; the sign-in itself (.claude.json, auth.json, the keychain
# entry Claude keeps per folder) never is
SHARED = {"claude": ("settings.json", "CLAUDE.md", "skills", "plugins", "agents", "commands", "hooks", "output-styles", "projects"),
          "codex": ("sessions", "archived_sessions")}


def supported():
    return os.name != "nt"   # links are how the setup is shared; Windows comes later


def base():
    return Path.home() / ".agent-matrix" / "accounts"


def _file():
    return base() / "accounts.json"


def _load():
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data):
    _file().parent.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_file())


def _check(name):
    if name not in NAMES:
        raise ValueError("这个 AI 不能多加账号。")


def folder(name, acc_id):
    return base() / name / acc_id


def _usual(name):
    """The owner's usual setup the shared parts link to."""
    if name == "claude":
        return Path.home() / ".claude"
    own = Path.home() / ".agent-matrix" / "codex-home"   # workenv.worker_codex_home: where 小清's own items talk
    return own if own.is_dir() else Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _link_shared(name, acc_id):
    home, usual = folder(name, acc_id), _usual(name)
    home.mkdir(parents=True, exist_ok=True)
    for part in SHARED[name]:
        src, dst = usual / part, home / part
        if part in ("sessions", "projects", "archived_sessions"):
            src.mkdir(parents=True, exist_ok=True)   # conversations: both sides must see the same folder from the start
        if not src.exists():
            continue
        if dst.is_symlink() and os.readlink(dst) == str(src):
            continue
        if dst.is_symlink() or dst.is_file():
            dst.unlink()
        elif dst.is_dir():
            continue   # the account made its own: leave it
        dst.symlink_to(src)
    return home


def listing(name):
    """[{id, label, chosen}] — "" is the usual one (默认)."""
    _check(name)
    data = _load()
    pick = (data.get("chosen") or {}).get(name, "")
    extra = [a for a in (data.get(name) or []) if folder(name, a["id"]).is_dir()]
    if pick and pick not in {a["id"] for a in extra}:
        pick = ""
    return [{"id": "", "label": "默认账号", "chosen": pick == ""}] + \
        [{"id": a["id"], "label": a.get("label") or "另一个账号", "chosen": pick == a["id"]} for a in extra]


def add(name):
    """A new, empty account of this AI; the owner signs in to it next (engines.login with this id)."""
    _check(name)
    if not supported():
        raise ValueError("这台电脑上还不能多加账号。")
    data = _load()
    have = data.setdefault(name, [])
    acc_id = uuid.uuid4().hex[:8]
    _link_shared(name, acc_id)
    have.append({"id": acc_id, "label": f"账号 {len(have) + 2}"})
    _save(data)
    return acc_id


def add_codex_api(base_url, key):
    """Create a separate Codex account using its file-based API authentication."""
    from urllib.parse import urlsplit
    u = urlsplit(base_url)
    if not u.hostname or u.username or u.password or u.query or u.fragment or not (
        u.scheme == "https" or u.scheme == "http" and u.hostname in {"127.0.0.1", "localhost", "::1"}
    ):
        raise ValueError("请填写有效的 HTTPS 接入地址。")
    if not key or len(key) > 4096 or any(c.isspace() for c in key):
        raise ValueError("请填写有效的 API Key。")
    acc_id = add("codex")
    home = folder("codex", acc_id)
    try:
        with os.fdopen(os.open(home / "auth.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as auth:
            json.dump({"auth_mode": "apikey", "OPENAI_API_KEY": key}, auth)
        (home / "config.toml").write_text(
            'cli_auth_credentials_store = "file"\nmodel_provider = "superlist"\n[model_providers.superlist]\n'
            'name = "Codex API"\nwire_api = "responses"\nrequires_openai_auth = true\n'
            + "base_url = " + json.dumps(base_url.rstrip("/")) + "\n", encoding="utf-8")
        rename("codex", acc_id, u.hostname)
    except Exception:
        remove("codex", acc_id)
        raise
    return acc_id


def rename(name, acc_id, label):
    """Name an account after the one signed in (its email, when the command line tells it)."""
    _check(name)
    data = _load()
    for a in data.get(name) or []:
        if a["id"] == acc_id and label:
            a["label"] = re.sub(r"\s+", " ", str(label))[:60]
    _save(data)


def remove(name, acc_id):
    _check(name)
    data = _load()
    data[name] = [a for a in data.get(name) or [] if a["id"] != acc_id]
    if (data.get("chosen") or {}).get(name) == acc_id:
        data["chosen"][name] = ""
    _save(data)
    home = folder(name, acc_id)
    if home.is_dir() and not home.is_symlink() and base().resolve() in home.resolve().parents:
        for child in home.iterdir():   # links into the usual setup are only unlinked, never followed
            child.unlink() if child.is_symlink() or child.is_file() else shutil.rmtree(child, ignore_errors=True)
        home.rmdir()


def choose(name, acc_id):
    _check(name)
    if acc_id and acc_id not in {a["id"] for a in listing(name)}:
        raise ValueError("没有这个账号。")
    data = _load()
    data.setdefault("chosen", {})[name] = acc_id or ""
    _save(data)


def chosen(name):
    return next((a["id"] for a in listing(name) if a["chosen"]), "")


def env(name, acc_id=None):
    """{VAR: folder} for running this AI on that account (the chosen one when not said); {} for the usual one."""
    if name not in NAMES or not supported():
        return {}
    acc_id = chosen(name) if acc_id is None else acc_id
    if not acc_id or not folder(name, acc_id).is_dir():
        return {}
    _link_shared(name, acc_id)   # a part added to the usual setup since (a new skill folder) joins in
    return {VAR[name]: str(folder(name, acc_id))}

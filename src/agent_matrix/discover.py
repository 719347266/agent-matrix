"""What is on this computer that could help the AI get to know the owner: the AI tools they use (with the
instructions and memories those tools keep locally) and the projects they work on.

Only file names, paths and modification times are read here, never contents: the owner picks what the AI may
read in 让 AI 认识你, and the AI reads only those. Works on macOS, Windows and Linux.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from urllib.parse import unquote, urlparse

MAX_FILES = 40       # per tool: enough to know the owner, small enough to hand over
MAX_PROJECTS = 40
CODE_ROOTS = ("Projects", "projects", "code", "Code", "work", "dev", "src", "repos", "workspace", "github", "GitHub", "Developer",
              "Desktop", "Documents", "Downloads")
SKIP_DIRS = {"node_modules", ".venv", "venv", "Library", "AppData", "__pycache__", "dist", "build", ".Trash", "Applications"}


def appdata(name):
    """Where desktop apps keep their data on this system."""
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / name
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / name
    return Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / name


def _apps(*names):
    """Installed desktop apps with one of these names (macOS / Windows)."""
    home = Path.home()
    spots = [Path("/Applications"), home / "Applications"]
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        spots = [local / "Programs", local, Path(os.environ.get("ProgramFiles") or "C:/Program Files")]
    for spot in spots:
        for n in names:
            if (spot / f"{n}.app").exists() or (spot / n).is_dir():
                return True
    return False


def _glob(base, *patterns):
    out = []
    try:
        if not base.is_dir():
            return out
        for p in patterns:
            out += [f for f in base.glob(p) if f.is_file() and f.stat().st_size > 0]
    except OSError:
        return out
    return out


def _file(*paths):
    return [p for p in paths if p.is_file() and p.stat().st_size > 0]


def _storage_folders(app):
    """VS Code-family editors remember the folders they opened in workspaceStorage/*/workspace.json."""
    out = []
    base = appdata(app) / "User" / "workspaceStorage"
    try:
        entries = list(base.iterdir()) if base.is_dir() else []
    except OSError:
        return out
    for d in entries:
        try:
            data = json.loads((d / "workspace.json").read_text(encoding="utf-8"))
            url = data.get("folder") or ""
            if url.startswith("file://"):
                out.append((Path(unquote(urlparse(url).path.lstrip("/") if os.name == "nt" else urlparse(url).path)), (d / "workspace.json").stat().st_mtime))
        except (OSError, ValueError, AttributeError):
            continue
    return out


def _claude_folders():
    try:
        data = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
        return [(Path(p), None) for p in (data.get("projects") or {})]
    except (OSError, ValueError, AttributeError):
        return []


def _codex_folders():
    """Codex writes the folder of each session on the first line of its log; the latest few hundred are enough."""
    base = Path.home() / ".codex" / "sessions"
    try:
        logs = sorted(base.rglob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)[:300] if base.is_dir() else []
    except OSError:
        return []
    out = []
    for f in logs:
        try:
            with f.open(encoding="utf-8") as fh:
                cwd = (json.loads(fh.readline()).get("payload") or {}).get("cwd")
            if cwd:
                out.append((Path(cwd), f.stat().st_mtime))
        except (OSError, ValueError, AttributeError):
            continue
    return out


def _gemini_folders():
    try:
        data = json.loads((Path.home() / ".gemini" / "projects.json").read_text(encoding="utf-8"))
        return [(Path(p), None) for p in (data.get("projects") or {})]
    except (OSError, ValueError, AttributeError):
        return []


def _recent(base, pattern, days=30):
    """Chat logs a tool wrote in the last month (how many, and the folder they are in)."""
    try:
        if not base.is_dir():
            return 0
        cut = datetime.now(timezone.utc).timestamp() - days * 86400
        return sum(1 for f in base.glob(pattern) if f.is_file() and f.stat().st_mtime >= cut)
    except OSError:
        return 0


def _tools():
    """Every AI tool 小清 knows how to look for: the instructions and memories it keeps on this computer, where its
    chat history is (with how to read it), and the folders it worked in. Tools that keep everything online are
    still listed, so the owner sees they were found."""
    home = Path.home()
    claude, codex, gemini, ag = home / ".claude", home / ".codex", home / ".gemini", home / ".gemini" / "antigravity"
    vs = lambda app: [(appdata(app) / "User" / "workspaceStorage", "*/chatSessions/*.json", "每个文件是一次对话，requests 里的 message.text 是本人说的话"),
                      (appdata(app) / "User" / "globalStorage", "emptyWindowChatSessions/*.json", "同上")]
    cursorish = lambda app: [(appdata(app) / "User" / "globalStorage" / "state.vscdb", None,
                              "SQLite：`SELECT value FROM cursorDiskKV WHERE key LIKE 'composerData:%'`，每条是一次对话（JSON），按 lastUpdatedAt 取近 30 天的，看本人的提问"),
                             (appdata(app) / "User" / "workspaceStorage", "*/state.vscdb",
                              "SQLite：`SELECT value FROM ItemTable WHERE key='aiService.prompts'`，是本人在这个项目里问过的话")]
    return [
        {"id": "claude", "name": "Claude Code", "found": claude.is_dir(),
         "files": lambda: _file(claude / "CLAUDE.md") + _glob(claude / "projects", "*/memory/*.md") + _glob(claude, "rules/*.md"),
         "history": [(claude / "projects", "*/*.jsonl", "每个文件是一次对话，一行一条；只看 type 为 user 的消息")],
         "folders": _claude_folders},
        {"id": "codex", "name": "Codex", "found": codex.is_dir(),
         "files": lambda: _file(codex / "AGENTS.md") + _glob(codex / "memories", "*.md", "rollout_summaries/*.md"),
         "history": [(codex / "sessions", "**/*.jsonl", "每个文件是一次对话，一行一条；只看 role 为 user 的消息")],
         "folders": _codex_folders},
        {"id": "gemini", "name": "Gemini CLI", "found": (gemini / "settings.json").is_file() or (gemini / "GEMINI.md").is_file(),
         "files": lambda: _file(gemini / "GEMINI.md"),
         "history": [(gemini / "tmp", "*/logs.json", "本人发过的话（type 为 user）"), (gemini / "tmp", "*/chats/*.json", "保存下来的对话")],
         "folders": _gemini_folders},
        {"id": "antigravity", "name": "Antigravity", "found": _apps("Antigravity") or ag.is_dir(),
         "files": lambda: _glob(ag / "knowledge", "**/*.md"),
         "history": [(ag / "brain", "*/*.md", "每个文件夹是一次任务，里面的 task/plan/walkthrough 写了要做什么、做成了什么")],
         "folders": lambda: _storage_folders("Antigravity")},
        {"id": "cursor", "name": "Cursor", "found": _apps("Cursor") or (home / ".cursor").is_dir(),
         "files": lambda: _glob(home / ".cursor", "rules/*.md", "rules/*.mdc"), "history": cursorish("Cursor"),
         "folders": lambda: _storage_folders("Cursor")},
        {"id": "vscode", "name": "VS Code / Copilot", "found": appdata("Code").is_dir(),
         "files": lambda: _glob(appdata("Code") / "User" / "prompts", "*.md"), "history": vs("Code"), "folders": lambda: _storage_folders("Code")},
        {"id": "windsurf", "name": "Windsurf", "found": (home / ".codeium" / "windsurf").is_dir(),
         "files": lambda: _glob(home / ".codeium" / "windsurf" / "memories", "*.md"), "folders": lambda: _storage_folders("Windsurf")},
        {"id": "trae", "name": "Trae", "found": (home / ".trae").is_dir() or appdata("Trae").is_dir(),
         "files": lambda: _file(home / ".trae" / "user_rules.md") + _glob(home / ".trae", "rules/*.md"), "history": cursorish("Trae"),
         "folders": lambda: _storage_folders("Trae")},
        {"id": "kiro", "name": "Kiro", "found": (home / ".kiro").is_dir(), "files": lambda: _glob(home / ".kiro", "steering/*.md"),
         "folders": lambda: _storage_folders("Kiro")},
        {"id": "qwen", "name": "Qwen Code", "found": (home / ".qwen").is_dir(), "files": lambda: _file(home / ".qwen" / "QWEN.md"),
         "history": [(home / ".qwen" / "tmp", "*/logs.json", "本人发过的话")]},
        {"id": "opencode", "name": "OpenCode", "found": (home / ".config" / "opencode").is_dir() or appdata("ai.opencode.desktop").is_dir(),
         "files": lambda: _file(home / ".config" / "opencode" / "AGENTS.md"),
         "history": [(home / ".local" / "share" / "opencode" / "storage", "message/*/*.json", "每条消息一个文件，只看 role 为 user 的")]},
        {"id": "cindy", "name": "Cindy", "found": appdata("Cindy").is_dir(),
         "files": lambda: _glob(appdata("Cindy"), "*/CLAUDE.md", "*/AGENTS.md", "workspaces/*/*/CLAUDE.md", "workspaces/*/*/AGENTS.md")},
        {"id": "claude_app", "name": "Claude 桌面版", "found": _apps("Claude") or appdata("Claude").is_dir(), "cloud": True},
        {"id": "chatgpt", "name": "ChatGPT", "found": _apps("ChatGPT") or appdata("com.openai.chat").is_dir(), "cloud": True},
        {"id": "doubao", "name": "豆包", "found": _apps("Doubao", "豆包"), "cloud": True},
        {"id": "kimi", "name": "Kimi", "found": _apps("Kimi"), "cloud": True},
        {"id": "deepseek", "name": "DeepSeek", "found": _apps("DeepSeek"), "cloud": True},
        {"id": "perplexity", "name": "Perplexity", "found": _apps("Perplexity"), "cloud": True},
    ]


def _private(path):
    """Folders that are not the owner's own projects: app data, temp space, the home folder itself."""
    home = Path.home()
    try:
        rel = path.resolve().relative_to(home.resolve())
    except (OSError, ValueError):
        return True
    parts = rel.parts
    return not parts or parts == (parts[0],) and parts[0] in CODE_ROOTS or parts[0] in SKIP_DIRS or parts[0].startswith(".") or any(p in SKIP_DIRS or p.startswith(".") for p in parts)


def _repo_root(path):
    for p in [path, *path.parents][:5]:
        if (p / ".git").exists():
            return p
    return path


def _same(path):
    try:
        st = path.stat()
        return (st.st_dev, st.st_ino)
    except OSError:
        return str(path)


def _git_repos():
    """Code folders (with .git) up to three levels under the usual places."""
    home = Path.home()
    found = []

    def walk(d, depth):
        try:
            if (d / ".git").exists():
                found.append(d)
                return
            if depth == 0:
                return
            for c in d.iterdir():
                if c.is_dir() and not c.is_symlink() and c.name not in SKIP_DIRS and not c.name.startswith("."):
                    walk(c, depth - 1)
        except OSError:
            return

    seen = set()
    for name in CODE_ROOTS:
        d = home / name
        try:
            key = (d.stat().st_dev, d.stat().st_ino) if d.is_dir() else None
        except OSError:
            key = None
        if key and key not in seen:   # 「code」 and 「Code」 are one folder on most Macs
            seen.add(key)
            walk(d, 3)
    return found


def _age(ts):
    if not ts:
        return ""
    days = int((datetime.now(timezone.utc).timestamp() - ts) // 86400)
    return "今天" if days <= 0 else f"{days} 天前" if days < 30 else f"{days // 30} 个月前" if days < 365 else "一年多前"


def scan():
    """{"tools": [...], "projects": [...]}: what the owner can tick in 让 AI 认识你."""
    tools, used = [], {}
    for t in _tools():
        if not t["found"]:
            continue
        files = []
        if not t.get("cloud") and t.get("files"):
            try:
                files = sorted(t["files"](), key=lambda f: f.stat().st_mtime, reverse=True)[:MAX_FILES]
            except OSError:
                files = []
        history, talks = [], 0
        for base, pattern, how in t.get("history") or []:
            n = _recent(base, pattern) if pattern else int(base.is_file())
            if n:
                talks += n if pattern else 0
                history.append({"where": str(base / pattern) if pattern else str(base), "how": how})
        bits = ([f"{len(files)} 份说明和记忆"] if files else []) + ([f"近 30 天 {talks} 次对话" if talks else "有聊天记录"] if history else [])
        tools.append({"key": "ai:" + t["id"], "name": t["name"], "files": [str(f) for f in files], "history": history,
                      "cloud": bool(t.get("cloud")), "readable": bool(files or history),
                      "note": "聊天和记忆存在云端，这台电脑上读不到" if t.get("cloud") else "、".join(bits) or "这台电脑上没留下说明和聊天"})
        try:
            folders = t["folders"]() if t.get("folders") else []
        except OSError:
            folders = []
        for path, ts in folders:
            if not path.is_dir() or _private(path):
                continue
            root = _repo_root(path)
            item = used.setdefault(_same(root), {"path": root, "via": [], "ts": 0})
            if t["name"] not in item["via"]:
                item["via"].append(t["name"])
            item["ts"] = max(item["ts"], ts or 0)
    for repo in _git_repos():
        if not _private(repo):
            used.setdefault(_same(repo), {"path": repo, "via": [], "ts": 0})
    projects = []
    for item in used.values():
        p = item["path"]
        try:
            marks = [(p / f).stat().st_mtime for f in (".git/index", ".git/HEAD") if (p / f).exists()]   # a code folder: its last commit or change
            mtime = max(marks) if marks else p.stat().st_mtime
        except OSError:
            continue
        ts = max(item["ts"], mtime)
        projects.append({"key": "project:" + str(p), "name": p.name, "path": str(p), "code": (p / ".git").exists(),
                         "via": item["via"], "ts": ts, "age": _age(ts)})
    inside = lambda a, b: a["path"].startswith(b["path"] + os.sep)
    # a plain folder holding other projects is a shelf, not a project; a folder inside a project is that project
    projects = [p for p in projects if p["code"] or not any(inside(q, p) for q in projects)]
    projects.sort(key=lambda x: (bool(x["via"]), x["ts"]), reverse=True)
    kept = []
    for p in projects:
        if not any(inside(p, k) or inside(k, p) for k in kept):
            kept.append(p)
    return {"tools": tools, "projects": kept[:MAX_PROJECTS], "at": datetime.now(timezone.utc).isoformat()}

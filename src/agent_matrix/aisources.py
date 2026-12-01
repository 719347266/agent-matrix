"""What the owner's other AIs keep on this computer, read-only, in one local index the work can search.

For every AI tool the owner agreed may be read (setting profile_checked_sources: ai:claude, ai:codex, ai:cindy, …,
and project:<folder>) four kinds of material:
    memory   what the tool remembers about the owner (Claude project memory, Codex memories, Cindy's memory …)
    rules    the instructions the owner gave it (CLAUDE.md, AGENTS.md, GEMINI.md, Cursor rules …)
    skill    the skills the owner installed (SKILL.md)
    chat     the owner's own words in its conversations (never the AI's)

    sync(root)                 brings the index up to date: only changed files are read again, within a time budget
    search(root, words, …)     the most relevant pieces for a piece of work (memory, rules, skills, earlier talk)
    overview(root)             each source: what was read, how much, when last; for the settings page
    set_off(root, key, off)    the owner switches a source off: its rows leave the index at once
    start(root)                sync in a background thread (never two at once; never in the way of the page)

Credentials, tokens, cookies, .env and settings files are never opened; secrets inside what is read are blanked.
Nothing leaves this computer: the index is a file under state/.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import time

from . import db as database

TYPES = ("memory", "rules", "skill", "chat")
TYPE_LABEL = {"memory": "记忆", "rules": "规则", "skill": "技能", "chat": "对话"}
MAX_TEXT = 256 * 1024          # one file's text kept in the index
MAX_CHAT = 64 * 1024           # one conversation: the owner's newest words up to this
MAX_FILE = 64 * 1024 * 1024    # a log bigger than this is read from its end only
EXCERPT = 1500
PAUSE = 0.005                  # between files: never hog the machine
OFF = "aisources:off"

# never opened: what holds keys, passwords and sessions
SENSITIVE = re.compile(r"(?i)(?:^|/)(?:\.credentials[^/]*|[^/]*auth[^/]*\.json|[^/]*token[^/]*|[^/]*cookie[^/]*|\.env(?:\.[^/]*)?|"
                       r"[^/]*\.(?:pem|key|p12|pfx|keychain|keychain-db|kdbx)|id_(?:rsa|ed25519|ecdsa|dsa)[^/]*|settings[^/]*\.json|"
                       r"config\.toml|\.?mcp\.json|credentials[^/]*|[^/]*secret[^/]*)$|/(?:Cookies|Local Storage|Keychains|Login Data)(?:/|$)")
SECRET = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{8,}|\bxox[abprs]-[A-Za-z0-9\-]{8,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|"
                    r"\bBearer\s+[A-Za-z0-9._~+/=\-]{12,}|(?i:\b(?:api[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*[\"']?[^\s\"']{8,})")
HIDDEN = "［已隐去］"
# what a chat app or this system put into the owner's turn: not the owner's words
NOT_OWNER = re.compile(r"^\s*<|<system-reminder>|\[From Orca|This session is being continued|^\s*Caveat:|Base directory for this skill|"
                       r"\[Request interrupted|<environment_context>|<user_instructions>|^\s*# AGENTS\.md instructions|^\s*\[Schedule\]|"
                       r"^\s*#{1,3}\s|结果\.json|交付\.md|habits\.json|素材\.json|你是本人的 AI 员工")   # a prompt file this system handed an AI
CLIENT_NOTE = re.compile(r"\[客户端说明\].*|<cindy-[a-z-]+>.*", re.S)

OWN_RUN = re.compile(r"agent-matrix[/\\-]w[0-9a-f]{4,}")   # this system's own AI runs (~/.agent-matrix/w…): not the owner's other AIs
_LOCK = threading.Lock()


def redact(text):
    """Keys and passwords someone pasted into a note or a chat, blanked."""
    return SECRET.sub(HIDDEN, str(text or ""))


def sensitive(path):
    return bool(SENSITIVE.search(str(path).replace("\\", "/")))


# ---- where each tool keeps what -------------------------------------------------------------------------------------

def _appdata(home, name):
    import sys
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / name
    import os
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / name
    return home / ".config" / name


def tools(home=None):
    """The AI tools 小清 knows how to read: {key, name, found, cloud, places: [(type, base, glob)], chats: reader}."""
    home = Path(home or Path.home())
    claude, codex, gemini, cursor = home / ".claude", home / ".codex", home / ".gemini", home / ".cursor"
    cindy = _appdata(home, "Cindy")
    windsurf = home / ".codeium" / "windsurf"
    apps = lambda *names: any((base / f"{n}.app").exists() for n in names for base in (Path("/Applications"), home / "Applications"))
    return [
        {"key": "ai:claude", "name": "Claude Code", "found": claude.is_dir(), "places": [
            ("memory", claude / "projects", "*/memory/*.md"),
            ("rules", claude, "CLAUDE.md"), ("rules", claude, "rules/*.md"), ("rules", claude, "agents/*.md"),
            ("skill", claude, "skills/*/SKILL.md"), ("skill", claude, "plugins/*/*/skills/*/SKILL.md"),
            ("skill", claude, "plugins/marketplaces/*/plugins/*/skills/*/SKILL.md")],
         "chats": ("claude", claude / "projects", "*/*.jsonl")},
        {"key": "ai:codex", "name": "Codex", "found": codex.is_dir(), "places": [
            ("memory", codex / "memories", "*.md"), ("memory", codex / "memories", "rollout_summaries/*.md"),
            ("rules", codex, "AGENTS.md"), ("skill", codex, "skills/*/SKILL.md"), ("skill", home / ".agents", "skills/*/SKILL.md")],
         "chats": ("codex", codex / "sessions", "**/*.jsonl")},
        {"key": "ai:cindy", "name": "Cindy", "found": cindy.is_dir(), "places": [
            ("memory", cindy / "owners", "*/maker-memory/*/*.md"), ("skill", cindy / "owners", "*/skills/*/SKILL.md")],
         "chats": ("cindy", cindy, "cindy-*.db")},
        {"key": "ai:gemini", "name": "Gemini CLI", "found": gemini.is_dir(), "places": [
            ("rules", gemini, "GEMINI.md"), ("skill", gemini, "skills/*/SKILL.md")]},
        {"key": "ai:antigravity", "name": "Antigravity", "found": (gemini / "antigravity").is_dir(), "places": [
            ("memory", gemini / "antigravity" / "knowledge", "**/*.md")]},
        {"key": "ai:cursor", "name": "Cursor", "found": cursor.is_dir(), "places": [
            ("rules", cursor, "rules/*.md"), ("rules", cursor, "rules/*.mdc"), ("rules", cursor, "agents/*.md"),
            ("skill", cursor, "skills/*/SKILL.md")]},
        {"key": "ai:windsurf", "name": "Windsurf", "found": windsurf.is_dir(), "places": [
            ("memory", windsurf / "memories", "*.md"), ("rules", windsurf, "memories/global_rules.md")]},
        {"key": "ai:trae", "name": "Trae", "found": (home / ".trae").is_dir(), "places": [
            ("rules", home / ".trae", "user_rules.md"), ("rules", home / ".trae", "rules/*.md")]},
        {"key": "ai:kiro", "name": "Kiro", "found": (home / ".kiro").is_dir(), "places": [("rules", home / ".kiro", "steering/*.md")]},
        {"key": "ai:qwen", "name": "Qwen Code", "found": (home / ".qwen").is_dir(), "places": [("rules", home / ".qwen", "QWEN.md")]},
        {"key": "ai:opencode", "name": "OpenCode", "found": (home / ".config" / "opencode").is_dir(), "places": [
            ("rules", home / ".config" / "opencode", "AGENTS.md")]},
        {"key": "ai:claude_app", "name": "Claude 桌面版", "found": _appdata(home, "Claude").is_dir() or apps("Claude"), "cloud": True},
        {"key": "ai:chatgpt", "name": "ChatGPT", "found": _appdata(home, "com.openai.chat").is_dir() or apps("ChatGPT"), "cloud": True},
        {"key": "ai:doubao", "name": "豆包", "found": apps("Doubao", "豆包"), "cloud": True},
        {"key": "ai:kimi", "name": "Kimi", "found": apps("Kimi"), "cloud": True},
        {"key": "ai:deepseek", "name": "DeepSeek", "found": apps("DeepSeek"), "cloud": True},
    ]


PROJECT_PLACES = [("rules", "CLAUDE.md"), ("rules", ".claude/CLAUDE.md"), ("rules", "AGENTS.md"), ("rules", "GEMINI.md"),
                  ("rules", ".cursorrules"), ("rules", ".cursor/rules/*.md"), ("rules", ".cursor/rules/*.mdc"),
                  ("skill", ".claude/skills/*/SKILL.md"), ("skill", ".agents/skills/*/SKILL.md")]


def claude_slug(path):
    """The folder name Claude Code keeps a project under (~/.claude/projects): every character but ASCII letters and
    digits becomes "-", and one beyond the basic plane (an emoji) two, as its JavaScript counts them."""
    return "".join(c if c.isascii() and c.isalnum() else ("--" if ord(c) > 0xFFFF else "-") for c in str(path))


def cindy_key(path):
    """The folder name Cindy keeps a folder's memory under (owners/*/maker-memory/<key>): the path without its first
    "/", the other "/" as "-"."""
    return str(path).strip("/").replace("/", "-")


_slug = claude_slug


def _glob(base, pattern):
    try:
        return [p for p in base.glob(pattern) if p.is_file() and not sensitive(p)] if base.is_dir() else []
    except OSError:
        return []


def _consent(root):
    from .thread import setting
    try:
        return set((setting(root, "profile_checked_sources", {}) or {}).keys())
    except Exception:
        return set()


def _off(root):
    from .thread import setting
    try:
        return set(setting(root, OFF, []) or [])
    except Exception:
        return set()


def _sources(root, home=None):
    """[(key, name, [(type, path, project)], chats)] for every source the owner agreed to and did not switch off."""
    home = Path(home or Path.home())
    allowed, off = _consent(root), _off(root)
    projects = [k[len("project:"):] for k in allowed if k.startswith("project:") and k not in off]
    slugs = {_slug(p): p for p in projects}
    out = []
    for t in tools(home):
        if t["key"] not in allowed or t["key"] in off or not t["found"] or t.get("cloud"):
            continue
        files = []
        for kind, base, pattern in t["places"]:
            for p in _glob(base, pattern):
                project = ""
                if t["key"] == "ai:claude" and kind == "memory":
                    slug = p.parent.parent.name
                    if OWN_RUN.search(slug):
                        continue
                    project = slugs.get(slug, "")
                files.append((kind, p, project))
        out.append((t["key"], t["name"], files, t.get("chats"), slugs))
    for folder in projects:
        base = Path(folder)
        files = [(kind, p, folder) for kind, pattern in PROJECT_PLACES for p in _glob(base, pattern)]
        out.append(("project:" + folder, base.name, files, None, {}))
    return out


# ---- reading one thing ----------------------------------------------------------------------------------------------

def _read_text(path, limit=MAX_TEXT):
    try:
        with open(path, "rb") as fh:
            data = fh.read(limit)
    except OSError:
        return ""
    return data.decode("utf-8", errors="ignore")


def _title(kind, path, text):
    m = re.search(r"^name:\s*(.+)$", text[:600], re.M)
    if m:
        return m.group(1).strip().strip("'\"")[:80]
    if kind == "skill":
        return path.parent.name
    m = re.search(r"^#\s+(.+)$", text[:2000], re.M)
    if kind == "memory" and path.name != "MEMORY.md":
        return (m.group(1).strip() if m else path.stem)[:80]
    return f"{path.parent.name}/{path.name}" if path.name in ("CLAUDE.md", "AGENTS.md", "GEMINI.md", "MEMORY.md") else (m.group(1).strip() if m else path.stem)[:80]


def _tail_lines(path):
    """The lines of a log, from its end only when it is huge."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > MAX_FILE:
                fh.seek(size - MAX_FILE)
                fh.readline()
            for raw in fh:
                yield raw.decode("utf-8", errors="ignore")
    except OSError:
        return


def _owner_words(text):
    text = CLIENT_NOTE.sub("", str(text or "")).strip()
    return text if 4 <= len(text) <= 4000 and not NOT_OWNER.search(text) else ""


def _claude_chat(path):
    """(the owner's words in a Claude Code conversation, the folder it ran in)."""
    said, cwd = [], ""
    for line in _tail_lines(path):
        if '"user"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        cwd = row.get("cwd") or cwd
        if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain"):
            continue
        content = (row.get("message") or {}).get("content")
        text = content if isinstance(content, str) else " ".join(
            x.get("text", "") for x in content or [] if isinstance(x, dict) and x.get("type") == "text")
        words = _owner_words(text)
        if words:
            said.append(f"[{str(row.get('timestamp') or '')[:10]}] {words}")
    return said, cwd


def _codex_chat(path):
    said, cwd = [], ""
    for line in _tail_lines(path):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        payload = row.get("payload") or {}
        cwd = payload.get("cwd") or cwd
        if payload.get("type") != "message" or payload.get("role") != "user":
            continue
        words = _owner_words(" ".join(x.get("text", "") for x in payload.get("content") or [] if isinstance(x, dict)))
        if words:
            said.append(f"[{str(row.get('timestamp') or '')[:10]}] {words}")
    return said, cwd


def _cindy_text(content):
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return str(content or "")
    if isinstance(data, dict):
        if data.get("orcaSource"):   # relayed by an AI lead or worker: not the owner's words
            return ""
        return str(data.get("text") or "")
    if isinstance(data, str):
        return data
    return ""


def _cindy_sessions(db_path, known):
    """Cindy keeps every conversation in one database: one entry per conversation the owner had (not the ones an AI
    lead drives, nor scheduler or bot runs), changed since `known` ({id: last message ms})."""
    try:
        con = database.read(db_path)
    except Exception:
        return []
    try:
        rows = con.execute("SELECT s.id, s.title, max(m.created_at) FROM sessions s JOIN messages m ON m.session_id=s.id "
                           "WHERE m.role='user' AND coalesce(s.orca_role,'')!='worker' AND coalesce(s.source,'') NOT IN ('scheduler','bot') "
                           "GROUP BY s.id").fetchall()
        out = []
        for sid, title, last in rows:
            if known.get(sid) == last:
                out.append((sid, title, last, None))   # unchanged: not read again
                continue
            said = []
            for content, at in con.execute("SELECT content, created_at FROM messages WHERE session_id=? AND role='user' "
                                           "ORDER BY created_at DESC LIMIT 400", (sid,)):
                words = _owner_words(_cindy_text(content))
                if words:
                    day = datetime.fromtimestamp(int(at) / 1000, timezone.utc).date().isoformat() if str(at).isdigit() else ""
                    said.append(f"[{day}] {words}")
            out.append((sid, title, last, list(reversed(said))))
        return out
    except Exception:
        return []
    finally:
        con.close()


# ---- the index ------------------------------------------------------------------------------------------------------

def _db(root):
    return database.open(root, "aisources")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _put(con, path, source, kind, project, title, text, mtime, size):
    text = redact(text)
    digest = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()
    con.execute("DELETE FROM docs WHERE path=?", (path,))
    con.execute("INSERT INTO docs (path, source, type, project, title, body) VALUES (?,?,?,?,?,?)",
                (path, source, kind, project, title, text))
    con.execute("INSERT OR REPLACE INTO files (path, source, type, project, title, mtime, size, hash, indexed) VALUES (?,?,?,?,?,?,?,?,?)",
                (path, source, kind, project, title, mtime, size, digest, _now()))


def _drop(con, paths):
    for p in paths:
        con.execute("DELETE FROM docs WHERE path=?", (p,))
        con.execute("DELETE FROM files WHERE path=?", (p,))


def sync(root, *, home=None, budget_seconds=20, pause=PAUSE):
    """Bring the index up to date with what the owner's AIs keep now. Only new or changed files are read; within the
    time budget (the rest next time). Returns {"files", "changed", "removed", "done"}."""
    deadline = time.monotonic() + budget_seconds
    home = Path(home or Path.home())
    con = _db(root)
    changed = removed = total = 0
    done = True
    try:
        sources = _sources(root, home)
        keep = {s[0] for s in sources}
        for (source,) in con.execute("SELECT DISTINCT source FROM files").fetchall():   # switched off or no longer allowed
            if source not in keep:
                removed += con.execute("SELECT count(*) FROM files WHERE source=?", (source,)).fetchone()[0]
                _drop(con, [p for (p,) in con.execute("SELECT path FROM files WHERE source=?", (source,)).fetchall()])
                con.execute("DELETE FROM syncs WHERE source=?", (source,))
        con.commit()
        for key, name, files, chats, slugs in sources:
            known = {p: (m, s) for p, m, s in con.execute("SELECT path, mtime, size FROM files WHERE source=?", (key,)).fetchall()}
            seen, complete = set(), True
            for kind, path, project in files:
                p = str(path)
                seen.add(p)
                try:
                    st = path.stat()
                except OSError:
                    continue
                if known.get(p) == (st.st_mtime, st.st_size):
                    continue
                if time.monotonic() > deadline:
                    complete = done = False
                    break
                text = _read_text(path)
                _put(con, p, key, kind, project, _title(kind, path, text), text, st.st_mtime, st.st_size)
                changed += 1
                time.sleep(pause)
            if chats and complete:
                how, base, pattern = chats
                if how == "cindy":
                    for db_path in sorted(_glob(base, pattern))[:1]:
                        known_c = {p[len("cindy://"):]: m for p, (m, _) in known.items() if p.startswith("cindy://")}
                        for sid, title, last, said in _cindy_sessions(db_path, known_c):
                            p = f"cindy://{sid}"
                            seen.add(p)
                            if said is None:
                                continue
                            if time.monotonic() > deadline:
                                complete = done = False
                                break
                            text = "\n".join(said)[-MAX_CHAT:]
                            if text:
                                _put(con, p, key, "chat", "", str(title or said[-1][13:])[:80], text, last, len(text))
                            else:   # nothing of the owner's in it: remembered as read
                                con.execute("INSERT OR REPLACE INTO files (path, source, type, project, title, mtime, size, hash, indexed) "
                                            "VALUES (?,?,?,?,?,?,?,?,?)", (p, key, "chat", "", "", last, 0, "", _now()))
                            changed += 1
                else:
                    for path in _glob(base, pattern):
                        p = str(path)
                        if OWN_RUN.search(path.parent.name):
                            continue
                        seen.add(p)
                        try:
                            st = path.stat()
                        except OSError:
                            continue
                        if known.get(p) == (st.st_mtime, st.st_size):
                            continue
                        if time.monotonic() > deadline:
                            complete = done = False
                            break
                        said, cwd = (_claude_chat if how == "claude" else _codex_chat)(path)
                        if how == "claude":
                            project = slugs.get(path.parent.name, "")
                        else:
                            project = next((v for v in slugs.values() if cwd and (cwd == v or cwd.startswith(v + "/"))), "")
                        if cwd and OWN_RUN.search(cwd):
                            said = []
                        text = "\n".join(said)[-MAX_CHAT:]
                        if text:
                            _put(con, p, key, "chat", project, said[0][13:][:80], text, st.st_mtime, st.st_size)
                        else:   # nothing of the owner's: remembered as read, so it is not opened again
                            con.execute("INSERT OR REPLACE INTO files (path, source, type, project, title, mtime, size, hash, indexed) "
                                        "VALUES (?,?,?,?,?,?,?,?,?)", (p, key, "chat", project, "", st.st_mtime, st.st_size, "", _now()))
                        changed += 1
                        time.sleep(pause)
            if complete:   # what is gone from disk leaves the index
                gone = [p for p in known if p not in seen]
                _drop(con, gone)
                removed += len(gone)
                n = con.execute("SELECT count(*) FROM files WHERE source=? AND hash!=''", (key,)).fetchone()[0]
                con.execute("INSERT OR REPLACE INTO syncs (source, at, files) VALUES (?,?,?)", (key, _now(), n))
            con.commit()
            total += len(seen)
            if not complete:
                break
    finally:
        con.commit()
        con.close()
    return {"files": total, "changed": changed, "removed": removed, "done": done}


def search(root, words, *, types=None, tools=None, project=None, limit=20):
    """The pieces most about these words: [{tool, tool_name, type, path, project, title, text, mtime}], best first
    (how often the words come up, in the title more than the body, then how recent)."""
    words = [w.strip() for w in words or [] if str(w or "").strip()][:12]
    if not words:
        return []
    names = {t["key"]: t["name"] for t in tools_list()}
    clauses, args = [], []
    for w in words:
        clauses.append("(title LIKE ? OR body LIKE ?)")
        args += [f"%{w}%", f"%{w}%"]
    where = "(" + " OR ".join(clauses) + ")"
    if types:
        where += f" AND type IN ({','.join('?' * len(types))})"
        args += list(types)
    if tools:
        where += f" AND source IN ({','.join('?' * len(tools))})"
        args += list(tools)
    if project:
        where += " AND (project=? OR project LIKE ?)"
        args += [str(project), str(project).rstrip("/") + "/%"]
    try:
        con = database.read(Path(root) / database.FILES["aisources"])
    except Exception:
        return []
    try:
        rows = con.execute(f"SELECT path, source, type, project, title, body FROM docs WHERE {where} LIMIT 400", args).fetchall()
        mtimes = dict(con.execute("SELECT path, mtime FROM files").fetchall())
    except Exception:
        return []
    finally:
        con.close()
    now = time.time()
    scored = []
    for path, source, kind, proj, title, body in rows:
        hits = sum(body.count(w) for w in words)
        score = sum(3 for w in words if w in (title or "")) + hits / (1 + len(body) / 4000) + sum(1 for w in words if w in body)
        age_days = max(0.0, (now - float(mtimes.get(path) or 0)) / 86400)
        score += 2 / (1 + age_days / 30)
        scored.append((score, path, source, kind, proj, title, body, mtimes.get(path)))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [{"tool": source, "tool_name": names.get(source) or Path(source.split(":", 1)[-1]).name, "type": kind, "path": path,
             "project": proj, "title": title, "text": _excerpt(body, words), "mtime": mtime}
            for _, path, source, kind, proj, title, body, mtime in scored[:limit]]


def _excerpt(body, words):
    at = min((body.find(w) for w in words if w in body), default=0)
    start = max(0, at - 300)
    return ("…" if start else "") + body[start:start + EXCERPT].strip()


def tools_list(home=None):
    return tools(home)


def overview(root, home=None):
    """Each AI tool found on this computer and each project the owner allowed: what was read (counts by type), when
    last brought up to date, and whether the owner switched it off."""
    allowed, off = _consent(root), _off(root)
    counts, synced = {}, {}
    try:
        con = database.read(Path(root) / database.FILES["aisources"])
        try:
            for source, kind, n in con.execute("SELECT source, type, count(*) FROM files WHERE hash!='' GROUP BY source, type"):
                counts.setdefault(source, {})[kind] = n
            synced = dict(con.execute("SELECT source, at FROM syncs").fetchall())
        finally:
            con.close()
    except Exception:
        pass
    out = []
    for t in tools(home):
        if not t["found"]:
            continue
        out.append({"key": t["key"], "name": t["name"], "found": True, "readable": not t.get("cloud"), "allowed": t["key"] in allowed,
                    "counts": counts.get(t["key"], {}), "last_sync": synced.get(t["key"], ""), "off": t["key"] in off})
    for k in sorted(allowed):
        if k.startswith("project:"):
            out.append({"key": k, "name": Path(k[len("project:"):]).name, "found": Path(k[len("project:"):]).is_dir(), "readable": True,
                        "allowed": True, "counts": counts.get(k, {}), "last_sync": synced.get(k, ""), "off": k in off, "project": True})
    return out


def set_off(root, key, off):
    """The owner switches one source off (its rows leave the index now, and sync skips it) or back on."""
    from .thread import set_setting
    now = _off(root)
    now = (now | {key}) if off else (now - {key})
    set_setting(root, OFF, sorted(now))
    if off:
        con = _db(root)
        try:
            _drop(con, [p for (p,) in con.execute("SELECT path FROM files WHERE source=?", (key,)).fetchall()])
            con.execute("DELETE FROM syncs WHERE source=?", (key,))
            con.commit()
        finally:
            con.close()
    return sorted(now)


def start(root, *, home=None, budget_seconds=20):
    """sync in a daemon thread; a second call while one runs does nothing. Returns whether one was started."""
    if not _LOCK.acquire(blocking=False):
        return False

    def run():
        try:
            sync(root, home=home, budget_seconds=budget_seconds)
        except Exception as exc:
            try:
                from . import activity
                activity.swallowed(root, "aisources.sync", exc)
            except Exception:
                pass
        finally:
            _LOCK.release()

    threading.Thread(target=run, daemon=True, name="aisources-sync").start()
    return True

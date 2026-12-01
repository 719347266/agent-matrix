"""What the owner said about one project goes back into that project's own memory in the AIs they use there: their
Claude's project memory (a feedback file in its own format, and its MEMORY.md index), and their Cindy (a 「记到 memory:」
message to her conversation in that folder, so she records it her own way). This app keeps no second copy of it.

Codex keeps no memory of its own to write to (~/.codex/memories is rebuilt from its sessions), so nothing is written
for it; what the owner said reaches it through this app's own memory when the work is handed over.
"""
from datetime import datetime
from glob import escape
from pathlib import Path
import re

from . import db as database

CINDY_PREFIX = "记到 memory:"


from .aisources import _appdata, claude_slug, cindy_key  # noqa: E402  (where each AI keeps a folder's memory)


def claude_project(folder, home=None):
    return Path(home or Path.home()) / ".claude" / "projects" / claude_slug(Path(folder))


def uses_claude(folder, home=None):
    """The owner has worked with Claude Code in this folder (it keeps the project, with its sessions or memory)."""
    return claude_project(folder, home).is_dir()


def _name(text):
    words = re.sub(r"[^0-9A-Za-z一-鿿]+", "-", str(text or "")).strip("-").lower()
    return (words[:24].strip("-") or "note")   # a short name, as the owner's own memory files have


def write_claude(folder, *, title, rule, why="", how="", name=None, home=None):
    """One feedback memory in the owner's Claude memory for this project: memory/feedback_<name>.md in its format
    (frontmatter, the rule, **Why:**, **How to apply:**), and its line in MEMORY.md. The same name again replaces that
    one memory (a correction of it). Returns {path, before, after}."""
    memory = claude_project(folder, home) / "memory"
    memory.mkdir(parents=True, exist_ok=True)
    slug = name or _name(title)
    path = memory / f"feedback_{slug}.md"
    before = path.read_text(encoding="utf-8") if path.is_file() else ""
    body = [str(rule).strip()]
    if why:
        body.append(f"**Why:** {str(why).strip()}")
    if how:
        body.append(f"**How to apply:** {str(how).strip()}")
    after = ("---\n" f"name: {slug}\n" f"description: {_one_line(title)}\n" "metadata:\n  type: feedback\n" "---\n\n"
             + "\n".join(body) + "\n")
    path.write_text(after, encoding="utf-8")
    index = memory / "MEMORY.md"
    lines = index.read_text(encoding="utf-8").splitlines() if index.is_file() else []
    entry = f"- [{_one_line(title)}]({path.name}) — {_one_line(rule)[:80]}"
    lines = [l for l in lines if f"]({path.name})" not in l] + [entry]
    index.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return {"path": str(path), "before": before, "after": after, "index": str(index)}


def _one_line(text):
    return " ".join(str(text or "").split())


def _cindy_db(home=None):
    found = sorted(_appdata(Path(home or Path.home()), "Cindy").glob("cindy-*.db"))
    return found[0] if found else None


IDLE_MINUTES = 10   # a conversation the owner used this recently is theirs right now: notes wait


def cindy_idle(session, home=None, now=None):
    """The conversation is not running a turn and the owner has not used it in the last few minutes; False when it
    cannot be told (a note waits rather than lands in the middle of their work)."""
    import time
    db = _cindy_db(home)
    if not db or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(session or "")):
        return False
    try:
        con = database.read(db)
        try:
            row = con.execute("SELECT active_turn_started_at, last_turn_ended_at, last_activity_at, user_send_at FROM sessions "
                              "WHERE id=? AND hidden_at IS NULL", (session,)).fetchone()
        finally:
            con.close()
    except Exception:
        return False
    if not row:
        return False
    started, ended, active, sent = (int(x or 0) for x in row)
    if started and started > ended:
        return False   # a turn is running
    now_ms = int((now if now is not None else time.time()) * 1000)
    return now_ms - max(active, sent, ended) >= IDLE_MINUTES * 60 * 1000


def cindy_session(folder, home=None):
    """The owner's own Cindy conversation in this folder they used last (not a schedule's, a bot's or an AI lead's
    worker's), or None: where a 「记到 memory:」 goes so Cindy records it for this folder."""
    found = _cindy_db(home)
    if not found:
        return None
    try:
        con = database.read(found)
        try:
            row = con.execute("SELECT id FROM sessions WHERE (working_dir=? OR project_dir=?) AND hidden_at IS NULL "
                              "AND coalesce(source,'') NOT IN ('scheduler','bot') AND coalesce(orca_role,'') NOT IN ('worker','lead') "
                              "ORDER BY coalesce(last_activity_at, updated_at) DESC LIMIT 1", (str(folder), str(folder))).fetchone()
        finally:
            con.close()
    except Exception:
        return None
    return row[0] if row else None


def cindy_message(rule, why=""):
    """What Cindy is told so she records it in her memory for that folder, in her own way."""
    return f"{CINDY_PREFIX} {_one_line(rule)}" + (f"（原因：{_one_line(why)}）" if why else "")


def remember(root, folder, *, title, rule, why="", how="", home=None, send=True):
    """What the owner said about this project, into the memory of each AI they use in it. Returns what was done:
    [{ai, path | session, before, after | message}]. Claude's memory file is written now; for Cindy the note waits in
    「待写回 Cindy」 and goes in the daily tidy-up, several in one message, only to a conversation that is idle
    (flush_cindy). send=False only says what would go to Cindy."""
    done = []
    if uses_claude(folder, home):
        done.append({"ai": "Claude", **write_claude(folder, title=title, rule=rule, why=why, how=how, home=home)})
    session = cindy_session(folder, home)
    if session:
        line = cindy_line(rule, why)
        if send:
            pend_cindy(root, folder, line)
        done.append({"ai": "Cindy", "session": session, "message": f"{CINDY_PREFIX} {line}", "queued": "waiting" if send else None})
    return done


# ---- 待写回 Cindy: what goes to Cindy waits for the daily tidy-up (the scheduler calls flush_cindy) --------------------
PENDING = "cindy:pending"   # [{folder, line, at}]


def cindy_line(rule, why=""):
    return _one_line(rule) + (f"（原因：{_one_line(why)}）" if why else "")


def pend_cindy(root, folder, line):
    """One note for Cindy's memory of this folder, kept until the tidy-up sends it (the same note once)."""
    from .thread import set_setting, setting
    notes = setting(root, PENDING, []) or []
    if not any(n.get("folder") == str(folder) and n.get("line") == line for n in notes):
        set_setting(root, PENDING, [*notes, {"folder": str(folder), "line": line, "at": stamp()}][-200:])


def pending_cindy(root, home=None):
    """What waits for Cindy, by folder: [{folder, session, idle, lines}]."""
    from .thread import setting
    out = {}
    for n in setting(root, PENDING, []) or []:
        out.setdefault(n.get("folder") or "", []).append(n.get("line") or "")
    groups = []
    for folder, lines in out.items():
        session = cindy_session(folder, home)
        groups.append({"folder": folder, "session": session, "idle": bool(session) and cindy_idle(session, home), "lines": lines})
    return groups


def cindy_batch(lines):
    """Several notes in one message: one numbered line each."""
    lines = [l for l in lines if l]
    return f"{CINDY_PREFIX} {lines[0]}" if len(lines) == 1 else CINDY_PREFIX + "\n" + "\n".join(f"{i}. {l}" for i, l in enumerate(lines, 1))


def flush_cindy(root, home=None, now=None):
    """The daily tidy-up sends what waits for Cindy: per folder one message to the owner's conversation there, only
    when it is idle; the rest keeps waiting. Returns [{folder, session, sent | waiting: why, count}]."""
    from .thread import set_setting, setting
    notes = setting(root, PENDING, []) or []
    report, keep = [], []
    by_folder = {}
    for n in notes:
        by_folder.setdefault(n.get("folder") or "", []).append(n)
    for folder, group in by_folder.items():
        session = cindy_session(folder, home)
        why = "这个文件夹里还没有你的 Cindy 对话" if not session else "" if cindy_idle(session, home, now) else "对话正在用，等它空闲"
        if why:
            keep += group
            report.append({"folder": folder, "session": session, "waiting": why, "count": len(group)})
            continue
        state = queue_cindy(root, session, cindy_batch([n.get("line") for n in group]))
        report.append({"folder": folder, "session": session, "sent": state, "count": len(group)})
    set_setting(root, PENDING, keep)
    return report


def queue_cindy(root, session, message):
    """Queued for the Cindy bridge (cindy_pickup), which sends it to that conversation the way it sends hand-overs.
    Returns "queued" / "delivered" / "error"."""
    import json
    from contextlib import closing
    from hashlib import sha256
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(session or "")) or not str(message).startswith(CINDY_PREFIX):
        raise ValueError("这条记忆没有可交给的 Cindy 对话。")
    key = sha256(json.dumps([session, message], ensure_ascii=False).encode()).hexdigest()
    with closing(database.open(root, "pickup", timeout=5)) as con, con:
        con.execute("INSERT OR IGNORE INTO pickup(request_key,session,rid,message) VALUES(?,?,?,?)", (key, session, "", message))
        receipt, error = con.execute("SELECT receipt,error FROM pickup WHERE request_key=?", (key,)).fetchone()
    if not receipt and not error:
        (Path(root) / "state/cindy-pickup.wake").touch(mode=0o600)   # the bridge's wake file (cindy_pickup.signal_file)
    return "delivered" if receipt else "error" if error else "queued"


def stamp():
    return datetime.now().isoformat(timespec="seconds")


# ---- the memory page: what each AI keeps for one project, shown where it lives, edited there ------------------------
UNDO_KEY = "nativemem:edits"   # [{path, before, after, at}] the last Claude memory edits made from the memory page
PROJECT_RULES = ("CLAUDE.md", "AGENTS.md", ".claude/CLAUDE.md", "GEMINI.md")


def _front(text):
    """(fields, body) of a memory file with a frontmatter (name/title, description), or ({}, text)."""
    m = re.match(r"---\s*\n(.*?)\n---\s*\n?", text, re.S)
    if not m:
        return {}, text
    fields = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        if v.strip():
            fields[k.strip()] = v.strip().strip("'\"")
    return fields, text[m.end():]


def _cindy_dirs(folder, home=None):
    base = _appdata(Path(home or Path.home()), "Cindy") / "owners"
    try:
        key = escape(cindy_key(folder))
        return [d for d in base.glob(f"*/maker-memory/{key}") if d.is_dir()] if key else []
    except OSError:
        return []


def read_memory(folder, path, home=None):
    """The whole text of one memory listed for this folder (its body, without the frontmatter), for editing it."""
    for m in project_memories(folder, home, limit=10 ** 6):
        if m["path"] == str(path):
            return m["text"]
    raise ValueError("这条记忆找不到了，刷新一下。")


def project_memories(folder, home=None, limit=300):
    """What the owner's AIs keep for this folder, each where it lives: Claude's project memory (edited in place), Cindy's
    memory for the folder (changed by telling her), the folder's own rule files (the owner's, only shown)."""
    if not folder:
        return []
    out = []

    def add(ai, path, how):
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        fields, body = _front(text)
        out.append({"ai": ai, "path": str(path), "how": how, "name": fields.get("title") or fields.get("name") or Path(path).stem,
                    "description": fields.get("description", ""), "text": body.strip()[:limit], "full": len(body.strip()) <= limit})
    def newest(paths):
        return sorted((p for p in paths if p.name != "MEMORY.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    memory = claude_project(folder, home) / "memory"
    for p in newest(memory.glob("*.md")) if memory.is_dir() else []:
        add("Claude Code", p, "edit")
    for d in _cindy_dirs(folder, home):
        for p in newest(d.glob("*.md")):
            add("Cindy", p, "tell")
    for name in PROJECT_RULES:
        p = Path(folder) / name
        if p.is_file():
            add("项目里的规则文件", p, "read")
    return out


def _inside(path, base):
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except (ValueError, OSError):
        return False


def edit(root, folder, path, text, home=None):
    """The owner changed one memory on the memory page: a Claude memory file is rewritten in place (its frontmatter
    kept, the old text kept for 撤销); a Cindy memory is changed by telling her in her conversation in this folder;
    the folder's own rule files are the owner's and are not written. Returns what happened, in words."""
    text = str(text or "").strip()
    if not text:
        raise ValueError("内容不能为空；不要这条的话，到对应的 AI 里删。")
    p = Path(path)
    memory = claude_project(folder, home) / "memory"
    if p.suffix == ".md" and p.name != "MEMORY.md" and p.parent.resolve() == memory.resolve() and p.is_file():
        before = p.read_text(encoding="utf-8")
        fields, _ = _front(before)
        head = re.match(r"---\s*\n.*?\n---\s*\n?", before, re.S)
        after = (head.group(0).rstrip("\n") + "\n\n" if head else "") + text + "\n"
        p.write_text(after, encoding="utf-8")
        from .thread import set_setting, setting
        edits = [*(setting(root, UNDO_KEY, []) or []), {"path": str(p), "before": before, "after": after, "at": stamp()}][-20:]
        set_setting(root, UNDO_KEY, edits)
        return f"已改好 Claude 在这个项目的记忆《{fields.get('name') or p.stem}》（{p}）"
    if any(_inside(p, d) for d in _cindy_dirs(folder, home)) and p.suffix == ".md":
        session = cindy_session(folder, home)
        if not session:
            raise ValueError("Cindy 在这个文件夹里还没有你的对话，没法交给她改。")
        fields, _ = _front(p.read_text(encoding="utf-8", errors="replace"))
        line = f"把「{fields.get('title') or fields.get('name') or p.stem}」这条记忆改成：{_one_line(text)}"
        pend_cindy(root, folder, line)
        return f"已排进「待写回 Cindy」，每天整理时段等她在这个文件夹的对话空闲时一起交给她：{line}"
    raise ValueError("这份文件是你自己的项目文件或不在记忆里，超级清单不改它。")


def undo_edit(root, path):
    """Put back the last memory-page edit of this Claude memory file (if it was not changed since)."""
    from .thread import set_setting, setting
    edits = setting(root, UNDO_KEY, []) or []
    last = next((e for e in reversed(edits) if e.get("path") == str(path)), None)
    if not last:
        raise ValueError("没有可以撤销的修改。")
    p = Path(path)
    if not p.is_file() or p.read_text(encoding="utf-8") != last["after"]:
        raise ValueError("这条记忆之后又被改过，不撤销，免得盖掉新的内容。")
    p.write_text(last["before"], encoding="utf-8")
    set_setting(root, UNDO_KEY, [e for e in edits if e is not last])
    return "已撤销这次修改。"


# ---- the owner's template lines for one project, mirrored into that project's own memory ------------------------------
SYNCED = "nativemem:scoped"   # {"<folder>|<kind>": [lines last mirrored]}


def sync_scoped(root, kind, home=None):
    """The sentences of the owner's template for this kind that hold for one project only, mirrored into that project's
    memory: one Claude memory file per kind (rewritten in place), and for Cindy only the sentences new since last time
    (in 「待写回 Cindy」). The template stays the owner's master copy. Returns [{project, folder, lines, claude, cindy}]."""
    from . import habits, projects
    from .thread import set_setting, setting
    kind = habits.resolve(root, kind) or kind
    data = habits.load(root, kind) or {}
    scoped = [(l.get("scope"), l.get("text")) for lines in (data.get("sections") or {}).values() for l in lines
              if l.get("scope") and l.get("text")]
    if not scoped:
        return []
    try:
        listed = projects.all(root)
    except Exception:
        return []
    synced, out = dict(setting(root, SYNCED, {}) or {}), []
    for project in listed:
        folder = project.get("folder")
        mine = [habits.FROM.sub("", t).strip() for scope, t in scoped if habits.in_scope(scope, project.get("name"))]
        if not folder or not mine:
            continue
        done = {"project": project.get("name"), "folder": folder, "lines": mine, "claude": None, "cindy": 0}
        if uses_claude(folder, home):
            done["claude"] = write_claude(folder, title=f"「{kind}」在这个项目的写法", rule="\n".join(f"- {t}" for t in mine),
                                          why="本人的写法里只对这个项目的几句（超级清单的记忆模板，本人改那边）",
                                          how=f"在这个项目里写「{kind}」时照做", name=_name(f"{kind}-写法"), home=home)["path"]
        key = f"{folder}|{kind}"
        new = [t for t in mine if t not in (synced.get(key) or [])]
        if new and cindy_session(folder, home):
            for t in new:
                pend_cindy(root, folder, f"写「{kind}」时：{t}")
            done["cindy"] = len(new)
        synced[key] = mine
        out.append(done)
    set_setting(root, SYNCED, synced)
    return out

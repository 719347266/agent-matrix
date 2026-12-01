"""What the owner said about one project goes back into that project's own memory in the AIs they use there: their
Claude's project memory (a feedback file in its own format, and its MEMORY.md index), and their Cindy (a 「记到 memory:」
message to her conversation in that folder, so she records it her own way). This app keeps no second copy of it.

Codex keeps no memory of its own to write to (~/.codex/memories is rebuilt from its sessions), so nothing is written
for it; what the owner said reaches it through this app's own memory when the work is handed over.
"""
from datetime import datetime
from pathlib import Path
import re

from . import db as database

CINDY_PREFIX = "记到 memory:"


def claude_slug(path):
    """The folder name Claude Code keeps a project under: every character but ASCII letters and digits becomes "-",
    and one beyond the basic plane (an emoji) two, as its JavaScript counts them."""
    return "".join(c if c.isascii() and c.isalnum() else ("--" if ord(c) > 0xFFFF else "-") for c in str(path))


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


def cindy_session(folder, home=None):
    """The owner's own Cindy conversation in this folder they used last (not a schedule's, a bot's or an AI lead's
    worker's), or None: where a 「记到 memory:」 goes so Cindy records it for this folder."""
    base = Path(home or Path.home()) / "Library/Application Support/Cindy"
    found = sorted(base.glob("cindy-*.db"))
    if not found:
        return None
    try:
        con = database.read(found[0])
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
    [{ai, path | session, before, after | message}]. send=False only says what would go to Cindy."""
    done = []
    if uses_claude(folder, home):
        done.append({"ai": "Claude", **write_claude(folder, title=title, rule=rule, why=why, how=how, home=home)})
    session = cindy_session(folder, home)
    if session:
        message = cindy_message(rule, why)
        queued = None
        if send:
            queued = queue_cindy(root, session, message)
        done.append({"ai": "Cindy", "session": session, "message": message, "queued": queued})
    return done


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

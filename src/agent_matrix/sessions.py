"""小清 · AI 会话：哪个 AI 在用哪段对话做哪件事，能打开接着聊。

Every job a driver takes runs in one AI conversation. The built-in driver keeps one conversation per item in
the item's folder (.thread for GPT / codex, .claude-session for Claude). An outside AI (Cindy, Claude Code,
Cursor …) says which conversation it is with `xinxiang next --session <id or link>`.

    running(root)              the sessions working right now and the item each one is on
    by_item(root)              every session that ever worked on an item, newest first
    open_session(root, key)    a link opens in the browser; a GPT / Claude conversation resumes in Terminal
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
from urllib.parse import urlsplit

from .models import MatrixError
from .timeutil import TZ

from .modelnames import LEGACY_DRIVERS

ENGINES = {"codex": "gpt", "claude": "claude", "gemini": "gemini", "api": "api"}
ENGINES.update({old: ENGINES[key] for old, key in LEGACY_DRIVERS.items()})
FILES = {"gpt": ".thread", "claude": ".claude-session", "gemini": ".gemini-session"}
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{3,120}")

NATIVE_URI = re.compile(r"(?:cindy://session/[\w-]+|codex://threads/[\w-]+|claude://(?:code/continue|resume)\?session=[\w-]+)\Z", re.ASCII)
DRIVER_APP = {"cindy": "cindy", "codex": "codex", "claude": "claude", "claude code": "claude"}
APPS = Path("/Applications")   # where the AIs' desktop apps are (ChatGPT.app, Claude.app, Cindy.app)
DESKTOP_CLAUDE = re.compile(r"local_[A-Za-z0-9-]{1,64}")   # a conversation started in Claude.app itself


def conversation_link(value):
    if not isinstance(value, str) or any(c.isspace() for c in value):
        return None
    if NATIVE_URI.fullmatch(value):
        return value
    try:
        uri = urlsplit(value)
        if uri.scheme in {"https", "http"} and uri.hostname and not uri.username and not uri.password:
            return value
    except ValueError:
        pass
    return None


def reported_link(driver, session):
    if not session or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session):
        return None
    app = DRIVER_APP.get((driver or "").casefold())
    if app == "claude":
        if re.fullmatch(r"local_[A-Za-z0-9-]+", session):
            return "claude://code/continue?session=" + session
        if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", session):
            return None
        return "claude://resume?session=" + session
    prefix = {"cindy": "cindy://session/", "codex": "codex://threads/"}.get(app)
    return prefix + session if prefix else None


def open_with(engine, session, link):
    """Where 「接着聊」 opens this conversation on this computer, so the button can say so:
    chatgpt / claude / cindy (the AI's own desktop app, at that conversation), terminal (resumed on the command line),
    link (a web page), or "" (nothing here can open it: the page shows its text instead).
    A Claude command-line conversation goes to the terminal: Claude.app (6.28899) lists it under claude://resume but
    does not load it (tested 2026-11-30), and only its own desktop conversations open with claude://code/continue."""
    have = lambda name: (APPS / f"{name}.app").is_dir()
    link = conversation_link(link) if link else None
    if link:
        if link.startswith("cindy://"):
            return "cindy" if have("Cindy") else ""
        if link.startswith("codex://"):
            return "chatgpt" if have("ChatGPT") else ("terminal" if engine == "gpt" and session else "")
        if link.startswith("claude://code/continue"):
            return "claude" if have("Claude") else ""
        if link.startswith("claude://resume"):
            return "terminal"
        return "link"
    if not session or not SAFE_ID.fullmatch(session):
        return ""
    if engine == "gpt":
        return "chatgpt" if have("ChatGPT") else "terminal"
    if engine == "claude":
        return "claude" if DESKTOP_CLAUDE.fullmatch(session) and have("Claude") else "terminal"
    if engine == "gemini":
        return "terminal"
    if engine == "cindy":
        return "cindy" if have("Cindy") else ""
    return ""


def _jobs(root, where="1=1", args=()):
    from .jobstore import _db
    db = _db(root)
    try:
        cols = [c[1] for c in db.execute("PRAGMA table_info(jobs)")]
        rows = db.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY created DESC", args).fetchall()
    finally:
        db.close()
    return [dict(zip(cols, r)) for r in rows]


def _engine(job):
    from .jobstore import run_of
    info = run_of(job)
    return ENGINES.get(info.get("engine")) or job.get("session_engine") or ENGINES.get(job.get("driver") or "", "other")


def _session_of(job):
    """(engine, conversation id, link) of one job."""
    engine = _engine(job)
    session, link = job.get("session"), job.get("link")
    if engine in FILES and not session and job.get("folder"):
        found = Path(job["folder"]) / FILES[engine]
        if not found.is_file() and engine == "gpt":
            found = Path(job["folder"]) / FILES["claude"]  # the same driver name ran on Claude
            engine = "claude" if found.is_file() else engine
        # The item folder is reused on later rounds. Only a marker written during *this* run belongs to it.
        try:
            with found.open(encoding="utf-8") as f:
                stamp = os.fstat(f.fileno()).st_mtime
                started = datetime.fromisoformat(job["created"]).timestamp()
                ended = datetime.fromisoformat(job["updated"]).timestamp() + 1
                if started <= stamp and (job["status"] == "open" or stamp < ended):
                    value = f.read(201).strip()
                    session = value if SAFE_ID.fullmatch(value) else None
        except (OSError, ValueError, UnicodeError):
            pass
    return engine, session, conversation_link(link) or conversation_link(session) or reported_link(job.get("driver"), session)


def _minutes(since):
    try:
        return max(0, int((datetime.now(TZ) - datetime.fromisoformat(since)).total_seconds() // 60))
    except (TypeError, ValueError):
        return None


def _public(job):
    engine, session, link = _session_of(job)
    ref = json.loads(job.get("ref") or "{}") if isinstance(job.get("ref"), str) else (job.get("ref") or {})
    from .jobstore import actor
    return {"job": job["id"], "kind": job["kind"], "title": job.get("title") or "", "n": job.get("n"),
            "record_id": ref.get("record_id"), "driver": actor(job), "engine": engine,
            "session": session, "link": link, "status": ("expired" if job["status"] == "open" and (job.get("lease_until") or "") <= datetime.now(TZ).isoformat(timespec="seconds") else job["status"]), "step": job.get("step") or "",
            "started": str(job.get("created") or "")[:16].replace("T", " "), "minutes": _minutes(job.get("created")),
            "can_open": bool(link or (session and engine in FILES and SAFE_ID.fullmatch(session or ""))),
            "open_with": open_with(engine, session, link)}


def running(root):
    """Sessions working right now: one per open job (lease still valid), newest first."""
    from .jobstore import now
    return [_public(j) for j in _jobs(root, "status='open' AND lease_until>?", (now().isoformat(timespec="seconds"),))]


def by_item(root, recover=None):
    """{record_id: [sessions that worked on it, newest first]}; one entry per conversation."""
    out = {}
    jobs = _jobs(root, "kind='item'")
    if recover:
        recover(root, jobs)
    for job in jobs:
        s = _public(job)
        if not job.get("session") and s["session"] and s["engine"] in FILES:
            from .jobstore import _db
            from contextlib import closing
            with closing(_db(root)) as db, db:
                db.execute("UPDATE jobs SET session=?, session_engine=? WHERE id=? AND session IS NULL AND link IS NULL",
                           (s["session"], s["engine"], job["id"]))
        if not s["record_id"]:
            continue
        seen = out.setdefault(s["record_id"], [])
        key = (s["driver"], s["session"] or s["link"])
        same = next((x for x in seen if key[1] and (x["driver"], x["session"] or x["link"]) == key), None)
        if same:
            same["rounds"] = same.get("rounds", 1) + 1
            same["first"] = s["started"]
            continue
        seen.append({**s, "rounds": 1, "first": s["started"]})
    return out


def engine_of(driver):
    """Which AI a driver is, as far as its name says: gpt / claude / gemini / cindy, None when it does not say."""
    name = str(driver or "")
    if name in ENGINES:
        return ENGINES[name]
    low = name.casefold()
    return "cindy" if "cindy" in low else "claude" if low in ("claude", "claude code") else "gpt" if "codex" in low else None


def started(root, job):
    """Said when a job starts, not guessed afterwards: which AI it is and so how the owner will open it. The
    conversation's own id follows as soon as it is known (the built-in AI binds it before its first word when it
    goes on in the item's conversation, at its first event otherwise; an outside AI with --session)."""
    engine = engine_of(job.get("driver"))
    if engine:
        bind(root, job["id"], engine=engine)


def bind(root, job_id, session=None, link=None, engine=None, *, only_open=False, driver=None):
    """Which conversation a job works in (an id, or a link that opens it), the AI it is, and so how it opens."""
    from .jobstore import _db
    value = str(session or "").strip()
    if conversation_link(value) and not link:
        value, link = "", value
    if link and not conversation_link(link):
        raise MatrixError("请使用原对话的完整地址。")
    db = _db(root)
    try:
        with db:
            db.execute("UPDATE jobs SET session=coalesce(?, session), link=coalesce(?, link), session_engine=coalesce(?,session_engine) "
                       "WHERE id=? AND (?=0 OR status='open') AND (? IS NULL OR driver=?)",
                       (value[:200] or None, link or None, engine, job_id, only_open, driver, driver))
            row = db.execute("SELECT session, link, session_engine, driver FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row:
                way = open_with(row[2] or ENGINES.get(row[3] or "", "other"), row[0], row[1] or reported_link(row[3], row[0]))
                db.execute("UPDATE jobs SET open_with=? WHERE id=?", (way or None, job_id))
    finally:
        db.close()


def _job(root, job_id):
    found = _jobs(root, "id=?", (job_id,))
    if not found:
        raise MatrixError("找不到这段 AI 会话。")
    return found[0]


def command(root, config, job_id):
    """The shell line that resumes this conversation in its own folder (shown to the owner, also run)."""
    job = _job(root, job_id)
    engine, session, link = _session_of(job)
    if not session or not SAFE_ID.fullmatch(session):
        raise MatrixError("这段会话没有记下对话编号，打不开。")
    folder = shlex.quote(str(job.get("folder") or Path.home()))
    if engine == "gpt":
        from .workenv import _env, codex_binary, provider_overrides
        binary = codex_binary(config)
        if not binary:
            raise MatrixError("找不到 codex 命令。")
        process_env = _env(config)
        home = process_env.get("CODEX_HOME")
        env = f"CODEX_HOME={shlex.quote(str(home))} " if home else ""
        flags = " ".join(shlex.quote(x) for x in provider_overrides())
        # GPT's tools break on non-ASCII PATH entries, so it gets a plain PATH (same as the worker)
        return f"cd {folder} && PATH={shlex.quote(process_env['PATH'])} {env}{shlex.quote(binary)} resume {flags} {shlex.quote(session)}"
    if engine == "claude":
        from .workenv import claude_binary
        binary = claude_binary(config)
        if not binary:
            raise MatrixError("找不到 claude 命令。")
        return f"cd {folder} && {shlex.quote(binary)} --resume {shlex.quote(session)}"
    raise MatrixError("请使用这个 AI 提供的链接打开原对话。")




TABBY = "/Applications/Tabby.app/Contents/MacOS/Tabby"
ITERM = "/Applications/iTerm.app"


def _terminal(run=None):
    """The owner's own terminal: a running Tabby / iTerm first, then an installed one, else Apple's Terminal.
    ponytail: Tabby and iTerm only (both take a command from outside); add Ghostty/Warp when someone uses them."""
    run = run or subprocess.run

    def running(name):
        return run(["pgrep", "-xq", name], capture_output=True).returncode == 0
    have = [(name, ok) for name, ok in (("tabby", os.path.exists(TABBY)), ("iterm", os.path.exists(ITERM))) if ok]
    for name, _ in have:
        if running({"tabby": "Tabby", "iterm": "iTerm2"}[name]):
            return name
    return have[0][0] if have else "terminal"


def resume_cli(binary, args, folder, env=None):
    if os.name == "nt":
        try:
            subprocess.Popen([binary, *args], cwd=folder, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
        except OSError as exc:
            raise MatrixError("系统未能启动原对话的命令行客户端。") from exc
    else:
        # The worker may use a separate Codex profile. Only put its path in the terminal command.
        prefix = "env -u CODEX_HOME " if env is not None else ""
        if env and env.get("CODEX_HOME"):
            prefix = "CODEX_HOME=" + shlex.quote(env["CODEX_HOME"]) + " "
        open_terminal(f"cd {shlex.quote(str(folder))} && {prefix}{shlex.join([binary, *args])}")


def open_terminal(line):
    run = subprocess.run   # looked up per call, so tests can stand in for it
    try:
        where = _terminal(run)
        if where == "tabby":
            # a new tab running the line; the shell stays open after it so the owner can keep going
            # Tabby's own option parser eats "-lc", so the line goes in a script file and only plain words are passed
            shell = os.environ.get("SHELL") or "/bin/zsh"
            fd, script_path = tempfile.mkstemp(prefix="xinxiang-", suffix=".sh")
            with os.fdopen(fd, "w") as script_file:
                script_file.write(f"rm -f {shlex.quote(script_path)}\n{line}\nexec {shlex.quote(shell)} -l\n")
            subprocess.Popen([TABBY, "run", shell, script_path],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return
        if where == "iterm":
            script = ('on run argv\n tell application "iTerm"\n activate\n set w to (create window with default profile)\n'
                      ' tell current session of w to write text (item 1 of argv)\n end tell\nend run')
        else:
            script = 'on run argv\n tell application "Terminal"\n do script (item 1 of argv)\n activate\n end tell\nend run'
        try:
            run(["osascript", "-e", script, line], check=True, capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            if where != "terminal":
                raise
            _command_file(run, line)   # no permission to drive Terminal: hand it a .command file to run instead
    except (OSError, subprocess.SubprocessError) as exc:
        raise MatrixError("未能在终端中打开原对话，请检查终端是否可用以及系统的自动化权限。") from exc


def _command_file(run, line):
    """Terminal runs a .command file it is asked to open; that needs no automation permission (AppleScript does).
    The file removes itself, then the line runs, and the shell stays open after it."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    fd, path = tempfile.mkstemp(prefix="xinxiang-", suffix=".command")
    with os.fdopen(fd, "w") as f:
        f.write(f"#!{shell}\nrm -f {shlex.quote(path)}\n{line}\nexec {shlex.quote(shell)} -l\n")
    os.chmod(path, 0o700)
    run(["open", "-a", "Terminal", path], check=True, capture_output=True, timeout=20)


# ---- reading a built-in GPT conversation inside 小清 --------------------------------------------------------

CMD = re.compile(r'cmd:\s*"((?:[^"\\]|\\.)*)"')


def _when(stamp):
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(TZ).strftime("%m-%d %H:%M")
    except ValueError:
        return ""


def _command_of(payload):
    raw = payload.get("input") or payload.get("arguments") or ""
    found = CMD.search(raw)
    if found:
        try:
            return json.loads('"' + found.group(1) + '"')
        except ValueError:
            return found.group(1)
    try:
        args = json.loads(raw)
        cmd = args.get("cmd") or args.get("command")
        return " ".join(cmd) if isinstance(cmd, list) else str(cmd or "")
    except (ValueError, AttributeError):
        return ""


def read_rollout(path, limit=150):
    """One codex conversation as plain lines: the task it was given, what it said, what it ran, when a round ended."""
    entries = []
    with Path(path).open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            kind, p, at = o.get("type"), o.get("payload") or {}, _when(o.get("timestamp"))
            if kind == "response_item" and p.get("type") == "message":
                text = "\n".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict)).strip()
                if p.get("role") == "assistant" and text:
                    entries.append({"who": "ai", "text": text[:4000], "at": at})
                elif p.get("role") == "user" and text and not text.startswith(("<", "# AGENTS.md instructions for")):
                    entries.append({"who": "task", "text": text[:6000], "at": at})
            elif kind == "response_item" and p.get("type") in ("custom_tool_call", "function_call"):
                cmd = _command_of(p)
                if cmd:
                    entries.append({"who": "run", "text": cmd[:400], "at": at})
            elif kind == "event_msg" and p.get("type") in ("task_complete", "turn_aborted"):
                entries.append({"who": "sys", "text": "这一轮做完了" if p["type"] == "task_complete" else "这一轮被停下了", "at": at})
    return entries[-limit:]


def _read_claude_transcript(sid, limit=120):
    """Read a Claude Code session JSONL (read-only) as plain chat turns."""
    base = Path.home() / ".claude/projects"
    if not base.is_dir():
        return []
    files = sorted(base.glob(f"*/{sid}.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return []
    entries = []
    try:
        with files[0].open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                typ, at = o.get("type"), _when(o.get("timestamp"))
                if typ == "user" and not o.get("isMeta"):
                    content = (o.get("message") or {}).get("content")
                    if isinstance(content, str):
                        text = content.strip()
                    elif isinstance(content, list):
                        text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text").strip()
                    else:
                        text = ""
                    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S).strip()
                    if text and not text.startswith(("Caveat:", "[Request interrupted")):
                        entries.append({"who": "task", "text": text[:6000], "at": at})
                elif typ == "assistant":
                    content = (o.get("message") or {}).get("content") or []
                    if isinstance(content, list):
                        texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text" and c.get("text")]
                        if texts:
                            entries.append({"who": "ai", "text": "\n".join(texts).strip()[:6000], "at": at})
                        for c in content:
                            if isinstance(c, dict) and c.get("type") == "tool_use":
                                name = c.get("name") or ""
                                inp = c.get("input") or {}
                                arg = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("query") or ""
                                if name:
                                    entries.append({"who": "run", "text": f"{name}: {str(arg)[:200]}" if arg else name, "at": at})
    except OSError:
        return []
    return entries[-limit:]


def _read_cindy_transcript(sid, limit=120):
    """Read a Cindy conversation from its local SQLite (read-only) as plain chat turns."""
    from contextlib import closing
    import sqlite3
    from . import db as database
    base = Path.home() / "Library/Application Support/Cindy"
    if not base.is_dir():
        return []
    for p in sorted(base.glob("cindy-*.db")):
        try:
            with closing(database.read(p, timeout=0.3)) as db:
                rows = db.execute(
                    "SELECT role, content, created_at FROM messages WHERE session_id=? AND role IN ('user','assistant','tool_use') ORDER BY created_at, rowid",
                    (sid,),
                ).fetchall()
                if not rows:
                    continue
                entries = []
                for role, content, ts in rows:
                    at = datetime.fromtimestamp(float(ts) / 1000, TZ).strftime("%m-%d %H:%M") if ts else ""
                    text = ""
                    raw = str(content or "").strip()
                    if raw.startswith("{"):
                        try:
                            obj = json.loads(raw)
                            if role == "tool_use":
                                tname = obj.get("toolName") or obj.get("name") or ""
                                inp = obj.get("input") or {}
                                arg = inp.get("command") or inp.get("file_path") or inp.get("query") or ""
                                text = f"{tname}: {str(arg)[:200]}" if arg else tname
                            else:
                                text = str(obj.get("text") or obj.get("content") or "").strip()
                        except ValueError:
                            text = raw
                    else:
                        text = raw
                    if not text:
                        continue
                    who = "task" if role == "user" else "ai" if role == "assistant" else "run"
                    entries.append({"who": who, "text": text[:6000], "at": at})
                return entries[-limit:]
        except (OSError, sqlite3.Error, ValueError, TypeError):
            continue
    return []


def transcript(root, config, job_id, run=False):
    """Read an AI conversation (GPT/Codex, Claude Code, or Cindy) inside 小清 — supports job IDs, pickup:<seq>, and local:<src>:<sid>.
    run: only that job's own run (an item goes on in one conversation round after round)."""
    jid = str(job_id or "")
    if run and not jid.startswith(("local:", "pickup:")):
        job = _job(root, jid)
        from .jobstore import actor
        entries = run_entries(root, jid)
        return {"entries": (entries or [])[-150:], "running": job["status"] == "open", "title": job.get("title") or "", "n": job.get("n"),
                "driver": actor(job), "run": True, **({} if entries is not None else {"unreadable": True, **where_open(root, jid)})}
    # 1) External local sessions: local:cindy:<sid> / local:claude:<sid> / local:codex:<sid>
    if jid.startswith("local:"):
        parts = jid.split(":", 2)
        if len(parts) == 3:
            src, sid = parts[1], parts[2]
            if not SAFE_ID.fullmatch(sid):   # the id goes into a file pattern: never a path
                raise MatrixError("这段对话的编号不对。")
            if src == "cindy":
                return {"entries": _read_cindy_transcript(sid), "running": False, "title": "", "n": None, "driver": "Cindy"}
            if src == "claude":
                return {"entries": _read_claude_transcript(sid), "running": False, "title": "", "n": None, "driver": "Claude"}
            if src == "codex":
                files = sorted((Path.home() / ".codex").glob(f"sessions/*/*/*/rollout-*{sid}.jsonl"))
                entries = [e for f in files for e in read_rollout(f)]
                return {"entries": entries[-150:], "running": False, "title": "", "n": None, "driver": "GPT"}
    # 2) Cindy pickup records: pickup:<seq>
    if jid.startswith("pickup:"):
        from . import cindy_pickup
        sid = cindy_pickup.delivered_session(root, int(jid.split(":", 1)[1]))
        return {"entries": _read_cindy_transcript(sid), "running": False, "title": "", "n": None, "driver": "Cindy"}
    # 3) Standard job rows in xinxiang.db
    job = _job(root, jid)
    engine, session, _ = _session_of(job)
    from .jobstore import actor
    driver = actor(job)
    running = job["status"] == "open"
    entries = []
    if engine == "gpt" and session and SAFE_ID.fullmatch(session):
        from .workenv import worker_codex_home
        for home in dict.fromkeys(h for h in (worker_codex_home(), Path.home() / ".codex") if h):
            files = sorted(Path(home).glob(f"sessions/*/*/*/rollout-*{session}.jsonl"))
            if files:
                entries = [e for f in files for e in read_rollout(f)]
                break
    elif engine == "claude" and session and SAFE_ID.fullmatch(session):
        entries = _read_claude_transcript(session)
    elif (engine == "cindy" or "cindy" in driver.lower()) and session:
        entries = _read_cindy_transcript(session)
    return {"entries": entries[-150:], "running": running, "title": job.get("title") or "", "n": job.get("n"),
            "driver": driver}


# ---- one run's process and answer, read where they live: the AI's own conversation ----------------------------------
# An item keeps the things (plan, deliveries, the owner's verdicts, what they did by hand) in its own record; what the
# working AI said and did in a run stays in that AI's conversation, one copy. The item's line for a run's answer is a
# pointer (NATIVE + job id) with a short summary; the page reads the words from there each time, and falls back to the
# summary and 「在 X 中打开」 when they cannot be read on this computer.
#
# Any AI: where each one keeps its conversations is a line in STORES (the owner can add more in the setting
# "native_stores", same shape); a conversation is found by its id wherever it is. Codex and Claude Code have readers of
# their own; every other one (Gemini CLI, Qwen Code, Kimi, OpenCode, DeepSeek or Kimi run through Claude Code or Codex
# with an API key, …) is read by the generic reader: JSON or JSON lines with the usual role / content / parts / time.
# A run whose conversation cannot be found when it ends keeps its words in the item, as before (nothing is lost).

NATIVE = "native:"                    # the url of an item line whose words live in the AI's own conversation
STORES = [   # {app, format, homes: [folders, ~ / $VAR / * allowed], files: glob under a home ({session}, {session8})}
    {"app": "Codex", "format": "codex", "files": "sessions/*/*/*/rollout-*{session}.jsonl",
     "homes": ["~/.agent-matrix/codex-home", "$CODEX_HOME", "~/.codex", "~/.agent-matrix/accounts/codex/*"]},
    {"app": "Claude", "format": "claude", "files": "projects/*/{session}.jsonl",
     "homes": ["$CLAUDE_CONFIG_DIR", "~/.claude", "~/.agent-matrix/claude-api", "~/.agent-matrix/accounts/claude/*"]},
    {"app": "Gemini", "format": "generic", "files": "tmp/*/chats/*{session8}*.json", "homes": ["~/.gemini"]},
    {"app": "Qwen Code", "format": "generic", "files": "tmp/*/chats/*{session8}*.json", "homes": ["~/.qwen"]},
    {"app": "Kimi", "format": "generic", "files": "**/*{session}*.json*", "homes": ["~/.kimi"]},
    {"app": "OpenCode", "format": "generic", "files": "**/*{session}*.json*", "homes": ["~/.local/share/opencode"]},
    {"app": "Cindy", "format": "cindy"},   # its own database: messages by session id
]
ENGINE_APP = {"gpt": "Codex", "codex": "Codex", "claude": "Claude", "gemini": "Gemini", "cindy": "Cindy"}   # looked in first
SLACK_SECONDS = 15                    # clocks of the two programs, and the answer written just after the run ended
SUMMARY_CHARS = 160
_PARSED = {}                          # (file, mtime, size) → its events: a long conversation is read once per change
_FOUND = {}                           # session id → (file, store): found once, checked it is still there


def summary(text, limit=SUMMARY_CHARS):
    """The first thing an answer says, short: what the item's line keeps when the words stay in the AI's conversation."""
    kept = [x for x in (re.sub(r"^[#>*\-\s]+|[*`_]+", "", l).strip() for l in str(text or "").splitlines()) if x]
    if not kept:
        return ""
    first = kept[0]
    if len(kept) == 1 and len(first) <= limit:
        return first
    return (first if len(first) < limit else first[:limit - 1].rstrip()) + "…"


def _instant(value):
    """An aware time from an ISO string (Z or offset) or epoch seconds / milliseconds; None when it is neither."""
    try:
        if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit():
            n = float(value)
            return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, TZ)
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=TZ)).astimezone(TZ)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _rollout_events(path):
    """A codex conversation as events {t, who, text, answer?}: what it said, what it ran, each round's final answer."""
    out = []
    with Path(path).open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            kind, p, t = o.get("type"), o.get("payload") or {}, _instant(o.get("timestamp"))
            if not t:
                continue
            if kind == "response_item" and p.get("type") == "message" and p.get("role") == "assistant":
                text = "\n".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict)).strip()
                if text:
                    out.append({"t": t, "who": "ai", "text": text})
            elif kind == "response_item" and p.get("type") in ("custom_tool_call", "function_call"):
                cmd = _command_of(p)
                if cmd:
                    out.append({"t": t, "who": "run", "text": cmd[:400]})
            elif kind == "event_msg" and p.get("type") in ("task_complete", "turn_aborted"):
                out.append({"t": t, "who": "sys", "text": "这一轮做完了" if p["type"] == "task_complete" else "这一轮被停下了",
                            "answer": str(p.get("last_agent_message") or "").strip()})
    return out


def _claude_events(path):
    """A Claude Code conversation as events: what it said (its last words in a round are the answer) and what it ran."""
    out = []
    with Path(path).open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            t = _instant(o.get("timestamp"))
            if o.get("type") != "assistant" or not t or o.get("isSidechain"):
                continue
            out += _said(t, (o.get("message") or {}).get("content"))
    return out


AI_ROLES = {"assistant", "model", "gemini", "ai", "bot", "agent", "qwen", "kimi"}
TIME_KEYS = ("timestamp", "time", "created_at", "createdAt", "create_time", "createTime", "ts", "date")
TEXT_KEYS = ("content", "text", "parts", "message", "output", "answer")


def _said(t, content):
    """What one AI message holds, as events: its words and the tools it called, in the shapes the usual formats use
    (a string; a list of parts {type: text | tool_use | function_call | output_text, text, name, input | args})."""
    out, words = [], []
    for c in content if isinstance(content, list) else [content]:
        if isinstance(c, str):
            words.append(c)
        elif isinstance(c, dict):
            kind = str(c.get("type") or "")
            if kind in ("tool_use", "function_call", "tool_call", "functionCall") or c.get("functionCall") or (c.get("name") and ("input" in c or "args" in c)):
                call = c.get("functionCall") or c
                inp = call.get("input") or call.get("args") or call.get("arguments") or {}
                if isinstance(inp, str):
                    try:
                        inp = json.loads(inp)
                    except ValueError:
                        inp = {"command": inp}
                arg = inp.get("command") or inp.get("cmd") or inp.get("file_path") or inp.get("path") or inp.get("pattern") or inp.get("query") or "" \
                    if isinstance(inp, dict) else ""
                arg = " ".join(map(str, arg)) if isinstance(arg, list) else arg
                if call.get("name"):
                    out.append({"t": t, "who": "run", "text": f"{call['name']}: {str(arg)[:200]}" if arg else str(call["name"])})
            elif kind in ("", "text", "output_text", "markdown") and isinstance(c.get("text"), str):
                words.append(c["text"])
    text = "\n".join(w for w in words if w and w.strip()).strip()
    return ([{"t": t, "who": "ai", "text": text}] if text else []) + out


def _records(data):
    """The messages of a conversation file of any usual shape: a list, or the list under messages / history / items …"""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("messages", "history", "items", "conversation", "turns", "chat", "entries", "events"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data]
    return []


def _generic_events(path):
    """Any AI's conversation saved as JSON or JSON lines: its AI messages (role / type / author among AI_ROLES) with
    their words and tool calls, at the time the message says (none: the file's own time)."""
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    try:
        records = _records(json.loads(raw))
    except ValueError:
        records = []
        for line in raw.splitlines():
            try:
                records += _records(json.loads(line))
            except ValueError:
                continue
    fallback = datetime.fromtimestamp(Path(path).stat().st_mtime, TZ)
    out = []
    for r in records:
        if not isinstance(r, dict):
            continue
        inner = r.get("message") if isinstance(r.get("message"), dict) else r
        role = str(inner.get("role") or r.get("role") or r.get("type") or r.get("author") or r.get("sender") or "").lower()
        if role not in AI_ROLES:
            continue
        t = next((x for x in (_instant(r.get(k)) or _instant(inner.get(k)) for k in TIME_KEYS) if x), None) or fallback
        content = next((inner.get(k) for k in TEXT_KEYS if inner.get(k) not in (None, "", [])), None)
        out += _said(t, content)
        for call in r.get("toolCalls") or r.get("tool_calls") or []:   # Gemini CLI / OpenAI-style calls beside the words
            if isinstance(call, dict):
                fn = call.get("function") if isinstance(call.get("function"), dict) else call
                out += [e for e in _said(t, [{"type": "tool_call", "name": fn.get("name") or call.get("displayName"),
                                               "args": fn.get("arguments") or fn.get("args") or {}}]) if e["who"] == "run"]
    return out


PARSERS = {"codex": _rollout_events, "claude": _claude_events, "generic": _generic_events}


def stores(root=None):
    """Where AI conversations are kept: the built-in ones and those the owner added (setting native_stores)."""
    extra = []
    if root:
        try:
            from .thread import setting
            extra = [x for x in setting(Path(root), "native_stores", []) or [] if isinstance(x, dict) and x.get("files") and x.get("homes")]
        except Exception:
            extra = []
    return STORES + [{"format": "generic", **x, "app": str(x.get("app") or "AI")[:30]} for x in extra]


def _homes(spec, home):
    for h in spec.get("homes") or []:
        h = str(h)
        if h.startswith("$"):
            value = os.environ.get(h[1:])
            if value:
                yield Path(value)
            continue
        h = str(home) + h[1:] if h.startswith("~") else h
        if "*" not in h:
            yield Path(h)
            continue
        parts = Path(h).parts
        i = next(k for k, part in enumerate(parts) if "*" in part)
        base = Path(*parts[:i])
        if base.is_dir():
            yield from sorted(base.glob(str(Path(*parts[i:]))))


def find(session, engine=None, *, root=None, home=None):
    """(file, store) of the conversation with this id on this computer, or (None, None). The store the run's own AI
    uses is looked in first; then every other one (an API key run through Claude Code or Codex, an AI added later)."""
    session = str(session or "")
    if not SAFE_ID.fullmatch(session):
        return None, None
    home = Path(home or Path.home())
    hit = _FOUND.get((str(home), session))
    if hit and hit[0].is_file():
        return hit
    first = ENGINE_APP.get(str(engine or ""))
    for spec in sorted(stores(root), key=lambda x: x["app"] != first):
        if spec["format"] == "cindy" or spec["format"] not in PARSERS:
            continue
        pattern = spec["files"].replace("{session8}", session[:8]).replace("{session}", session)
        for base in dict.fromkeys(_homes(spec, home)):
            try:
                found = [p for p in base.glob(pattern) if p.is_file()] if base.is_dir() else []
            except (OSError, ValueError):
                continue
            if found:
                pick = max(found, key=lambda p: p.stat().st_mtime)
                _FOUND[(str(home), session)] = (pick, spec)
                return pick, spec
    return None, None


def _cached(path, parse):
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _PARSED:
        if len(_PARSED) >= 8:
            _PARSED.pop(next(iter(_PARSED)))
        _PARSED[key] = parse(path)
    return _PARSED[key]


def _cindy_events(session, start, end, home=None):
    from contextlib import closing
    import sqlite3
    from . import db as database
    base = Path(home or Path.home()) / "Library/Application Support/Cindy"
    for p in sorted(base.glob("cindy-*.db")) if base.is_dir() else []:
        try:
            with closing(database.read(p, timeout=0.3)) as db:
                rows = db.execute("SELECT role, content, created_at FROM messages WHERE session_id=? AND role IN ('assistant','tool_use') "
                                  "AND created_at BETWEEN ? AND ? ORDER BY created_at, rowid",
                                  (session, int(start.timestamp() * 1000), int(end.timestamp() * 1000))).fetchall()
                known = rows or db.execute("SELECT 1 FROM sessions WHERE id=?", (session,)).fetchone()
        except (OSError, sqlite3.Error):
            continue
        if not known:
            continue
        out = []
        for role, content, ts in rows:
            raw = str(content or "").strip()
            if role == "tool_use":
                try:
                    obj = json.loads(raw)
                    out += [e for e in _said(_instant(ts), [{"type": "tool_use", "name": obj.get("toolName") or obj.get("name"),
                                                             "input": obj.get("input") or {}}]) if e["who"] == "run"]
                except (ValueError, AttributeError):
                    pass
            elif raw:
                out.append({"t": _instant(ts), "who": "ai", "text": raw})
        return out
    return None


def events_between(engine, session, start, end, *, root=None, home=None):
    """What the AI's own conversation holds between start and end (events {t, who, text, answer?}, with the app it is
    in), or None when that conversation cannot be found on this computer (another computer, cleaned up, an AI whose
    conversations are kept somewhere no store names)."""
    if not session or not SAFE_ID.fullmatch(str(session)) or not start or not end:
        return None
    if engine == "cindy":
        evs = _cindy_events(session, start, end, home)
        return None if evs is None else {"app": "Cindy", "events": evs}
    path, spec = find(session, engine, root=root, home=home)
    if not path:
        evs = _cindy_events(session, start, end, home)   # an outside AI's run (Cindy took it) says only its session id
        return None if evs is None else {"app": "Cindy", "events": evs}
    try:
        evs = _cached(path, PARSERS[spec["format"]])
    except (OSError, ValueError):
        return None
    return {"app": spec["app"], "events": [e for e in evs if start <= e["t"] <= end]}


def _window(job, until=None):
    from datetime import timedelta
    slack = timedelta(seconds=SLACK_SECONDS)
    start, end = _instant(job.get("created")), _instant(until) or _instant(job.get("updated"))
    if job.get("status") == "open" and not until:
        end = datetime.now(TZ)
    return (start - slack if start else None), (end + slack if end else None)


def run_answer(root, job_id, until=None, *, home=None):
    """The answer one run gave, from the AI's own conversation: {text, app} (the last answer up to `until`, the time
    the item's line was written), or None when it cannot be read here."""
    try:
        job = _job(root, job_id)
    except MatrixError:
        return None
    engine, session, _ = _session_of(job)
    got = events_between(engine, session, *_window(job, until), root=root, home=home)
    evs = (got or {}).get("events") or []
    answers = [e["answer"] for e in evs if e.get("answer")] or [e["text"] for e in evs if e["who"] == "ai"]
    return {"text": answers[-1], "app": got["app"]} if answers else None


def run_entries(root, job_id, *, home=None):
    """One run's process as the transcript shows it (what it said, what it ran, when the round ended), only this run's
    part of a conversation an item goes on in round after round. None when it cannot be read here."""
    job = _job(root, job_id)
    engine, session, _ = _session_of(job)
    got = events_between(engine, session, *_window(job), root=root, home=home)
    if got is None:
        return None
    return [{"who": e["who"], "text": e["text"][:4000], "at": e["t"].strftime("%m-%d %H:%M")} for e in got["events"]]


def where_open(root, job_id):
    """{job, app, open_with}: where 「在 X 中打开」 takes the owner for this run's conversation ("" open_with: nowhere here)."""
    try:
        job = _job(root, job_id)
    except MatrixError:
        return {"job": job_id, "app": "", "open_with": ""}
    engine, session, link = _session_of(job)
    from .jobstore import actor
    return {"job": job_id, "app": ENGINE_APP.get(engine) or actor(job), "open_with": open_with(engine, session, link)}

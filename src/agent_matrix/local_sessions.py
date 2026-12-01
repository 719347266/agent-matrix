"""Discover this user's ongoing AI conversations from local runtime records (Cindy, Claude, Codex). No network calls.

A conversation counts as ongoing while it is open: a live Claude process, a Cindy session or a Codex thread used in
the last few hours. Each one says which app it is in, what it is about (its title and the latest request), whether it
is replying right now, and which 小清 item it belongs to: a conversation clearly about one item (opened from that
item, or naming it) binds itself; the owner binds the rest by hand, or undoes a binding on the item."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

from . import db as database
from .models import MatrixError
from .timeutil import TZ

ID = re.compile(r"[a-zA-Z0-9_-]{1,128}\Z")
HOST = re.compile(r"local_[A-Za-z0-9-]{1,64}")   # a Claude desktop conversation (claude://code/continue?session=…)
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")  # a Claude CLI conversation
LIVE_SECONDS = 3 * 3600  # Cindy / Codex: used within this window = still an open conversation
SHOWN = 10
NAMES = {"cindy": "Cindy", "codex": "Codex", "claude": "Claude"}
ISSUES = (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError)


def _ro(p):
    return database.read(p, timeout=.2)


def _record(source, sid, title, stamp, *, sdk=None, cwd=None, working=True, doing="", app=None, live=False, host=None):
    if not isinstance(sid, str) or not ID.fullmatch(sid):
        return None
    return dict(key=f"{source}:{sid}", source=source, sid=sid, title=str(title or NAMES[source])[:100],
                stamp=float(stamp), sdk=sdk, cwd=str(cwd or ""), working=bool(working),
                doing=_short(doing), app=app or NAMES[source], live=bool(live),
                host=host if isinstance(host, str) and HOST.fullmatch(host) else None)


def _short(text, limit=140):
    text = " ".join(str(text or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


CINDY_SOURCES = {"scheduler": "Cindy 定时任务", "feishu": "Cindy 飞书"}


def _cindy(home, now):
    base = home / "Library/Application Support/Cindy"
    for p in base.glob("cindy-*.db"):
        with closing(_ro(p)) as db:
            cols = {c[1] for c in db.execute("PRAGMA table_info(sessions)")}
            pick = lambda name: name if name in cols else "NULL"
            for sid,title,start,ended,seen,engine_sid,cwd,preview,origin in db.execute(f"""
                SELECT id,title,active_turn_started_at,last_turn_ended_at,coalesce(last_activity_at,active_turn_started_at),
                       sdk_session_id,{pick("working_dir")},{pick("list_preview")},{pick("source")} FROM sessions
                WHERE status='active' AND hidden_at IS NULL
                  AND coalesce(last_activity_at,active_turn_started_at,0) BETWEEN ? AND ?
                ORDER BY coalesce(last_activity_at,active_turn_started_at) DESC LIMIT 64""",
                                    (int((now-LIVE_SECONDS)*1000),int((now+30)*1000))):
                working = bool(start) and (start or 0) > (ended or 0)
                yield _record("cindy",sid,title,(seen or start or 0)/1000,sdk=engine_sid,cwd=cwd,working=working,
                              doing=preview,app=CINDY_SOURCES.get(origin,"Cindy"),live=True)


def _alive(pid):
    from .procs import alive
    return type(pid) is int and alive(pid)   # not a signal-0 probe: on Windows that ends the process


def _plain_request(text):
    """What the owner typed: system notes dropped, paste wrappers removed, the words kept."""
    text = re.sub(r"<system-reminder>.*?</system-reminder>", " ", str(text or ""), flags=re.S)
    text = re.sub(r"</?[a-zA-Z][\w-]*(?:\s[^<>]*)?>", " ", text)
    return " ".join(text.split())


def _tail_lines(path, limit=16 * 1024 * 1024, block=512 * 1024):
    """Lines of a file from the end backwards, reading at most `limit` bytes."""
    with path.open("rb") as f:
        end = f.seek(0, 2)
        pos, rest = end, b""
        while pos > 0 and end - pos < limit:
            step = min(block, pos)
            pos -= step
            f.seek(pos)
            chunk = f.read(step) + rest
            lines = chunk.split(b"\n")
            rest = lines.pop(0) if pos > 0 else b""
            for line in reversed(lines):
                yield line
            if pos == 0 and rest:
                yield rest


def _last_request(home, sid):
    """The owner's latest request in a Claude conversation (its transcript), skipping tool results and system notes."""
    for path in (home/".claude/projects").glob(f"*/{sid}.jsonl"):
        for line in _tail_lines(path):
            if b'"type":"user"' not in line[:400] and b'"type": "user"' not in line[:400]:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("type") != "user" or obj.get("isMeta"):
                continue
            content = (obj.get("message") or {}).get("content")
            parts = [content] if isinstance(content, str) else [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
            text = _plain_request(" ".join(x for x in parts if x))
            if text and not text.startswith(("Caveat:", "[Request interrupted")):
                return text
    return ""


def _claude(home, now):
    for p in (home/".claude/sessions").glob("[0-9]*.json"):
        if not p.stem.isdigit() or p.stat().st_size>32768:
            continue
        try:
            obj=json.loads(p.read_bytes())
            if not _alive(obj.get("pid")):
                continue  # a live Claude process is an open conversation, replying or waiting for the owner
            stamp=float(obj.get("updatedAt") or obj.get("statusUpdatedAt") or obj.get("startedAt") or now*1000)/1000
            sid=obj.get("sessionId")
            desktop=obj.get("entrypoint")=="claude-desktop"
            yield _record("claude",sid,obj.get("name"),min(stamp,now),cwd=obj.get("cwd"),
                          working=obj.get("status") in {"busy","running","working","processing"},
                          doing=_last_request(home,sid) if isinstance(sid,str) and ID.fullmatch(sid) else "",
                          app="Claude 桌面" if desktop else "终端 · Claude",live=True,host=obj.get("hostSessionId"))
        except ISSUES:
            continue


def _turn_signal(path,now):
    """Use typed turn events, never a recently opened thread or quoted text in a message."""
    if not path.is_file() or not -30 <= now-path.stat().st_mtime <= 300:
        return None
    with path.open("rb") as f:
        f.seek(max(0,f.seek(0,2)-131072))
        lines=f.read().splitlines()
    for line in reversed(lines):
        if b'"event_msg"' not in line[:160] or not any(t in line for t in (b'"task_started"',b'"task_complete"',b'"turn_aborted"')):
            continue
        try:
            ev=json.loads(line)
            if ev.get("type")!="event_msg": continue
            typ=ev.get("payload",{}).get("type")
            if typ in ("task_complete","turn_aborted"): return False
            if typ=="task_started":
                stamp=datetime.fromisoformat(ev["timestamp"].replace("Z","+00:00")).timestamp()
                return True if -30 <= now-stamp <= 300 else None
        except ISSUES:
            continue
    return None


def _codex(home,now):
    base=home/".codex"
    alive={}
    registry=base/"process_manager/chat_processes.json"
    if registry.is_file() and registry.stat().st_size<4000000:
        for proc in json.loads(registry.read_bytes()):
            if isinstance(proc,dict) and _alive(proc.get("osPid")) and now-300 <= float(proc.get("updatedAtMs") or 0)/1000 <= now+30:
                alive[proc.get("conversationId")]=proc.get("turnId")
    for p in sorted(base.glob("state_[0-9]*.sqlite"),reverse=True)[:1]:
        with closing(_ro(p)) as db:
            # `codex exec` runs are scripts (小清's own jobs, other apps' judges), not conversations the owner opened
            scripted="AND source!='exec'" if "source" in {c[1] for c in db.execute("PRAGMA table_info(threads)")} else ""
            rows=db.execute(f"""SELECT id,title,cwd,rollout_path,updated_at FROM threads WHERE archived=0 {scripted}
                ORDER BY updated_at DESC LIMIT 48""").fetchall()
        for sid,title,cwd,rollout,updated in rows:
            if not rollout: continue
            try:
                path=Path(rollout).resolve()
                if not path.is_relative_to((base/"sessions").resolve()): continue
                signal = _turn_signal(path,now)
                stamp = min(now,max(float(updated or 0),path.stat().st_mtime))
                if signal is True or sid in alive or now-stamp <= LIVE_SECONDS:
                    yield _record("codex",sid,title,stamp,cwd=cwd,working=signal is True,doing=title,live=sid in alive)
            except ISSUES:
                continue


def discover(home=None):
    home=Path(home or Path.home())
    now=time.time()
    out={}
    for reader in (_cindy,_claude,_codex):
        try:
            for r in reader(home,now):
                if r: out[r["key"]]=r
        except ISSUES:
            continue  # unavailable app or older metadata schema must not interrupt the other sources
    owned={r["sdk"] for r in out.values() if r["source"]=="cindy" and r.get("sdk")}
    kept=[v for v in out.values() if v["source"]=="cindy" or v["sid"] not in owned]
    kept.sort(key=lambda r:(not r["working"],-r["stamp"]))  # replying first, then most recent
    return {r["key"]:r for r in kept[:SHOWN]}


def _db(root):
    return database.open(root, "xinxiang")


def _title(text):
    """A run 小清 started shows its first line as the title: 「# 你是本人的 AI 员工。这一轮只做一件事：#61 …」 → 「#61 …」."""
    return re.sub(r"^#\s*你是本人的 AI 员工。?\s*这一轮只做一件事：", "", str(text or "")).strip() or str(text or "")


def _public(rec, present):
    """present: the conversation is open now (replying or waiting); otherwise only remembered on an item."""
    working = present and rec.get("working", True)
    return {"job":"local:"+rec["key"],"engine":{"codex":"gpt"}.get(rec["source"],rec["source"]),
            "driver":rec.get("app") or NAMES[rec["source"]],"session":rec["sid"],"title":_title(rec["title"]),
            "doing":rec.get("doing",""),"working":working,
            "status":"open" if working else ("idle" if present else "recorded"),"can_open":True,"local":True,
            "step":"正在回复" if working else ("等你" if present else ""),
            "started":datetime.fromtimestamp(rec["stamp"],TZ).strftime("%m-%d %H:%M")}


ITEM_RUN = re.compile(r"^\s*(?:小清|小清)\s*#(\d{1,5})\s")   # a scheduled run reports its job first: 「小清 #94 标题 …」
SCHEDULED = CINDY_SOURCES["scheduler"]


def _bind_of(root, rec, items):
    """The item a conversation is clearly about, or None: it runs in the item's own folder (opened from 小清);
    a scheduled run that did that item's work (its report starts 「小清 #94 …」, not a meeting, a lesson or a
    tidy-up that only mentions items); or it names one item ("#62", or the item's full title) in its title or, for
    Claude and Codex, in the owner's last request. Cindy's preview is not read for this: it is often the AI's own
    report of whatever it did last, other items and meetings too."""
    from .workenv import work_base
    cwd = str(rec.get("cwd") or "")
    if cwd:
        base = str(work_base(root))
        for i in items:
            if Path(cwd) == Path(base) / i["rid"]:
                return i["rid"]
    shown = [i for i in items if not i.get("hidden")]
    if rec.get("app") == SCHEDULED:
        m = ITEM_RUN.match(str(rec.get("doing") or ""))
        hit = [i for i in shown if m and i["n"] == int(m.group(1))]
        return hit[0]["rid"] if hit else None
    text = str(rec.get("title") or "") + ("" if rec.get("source") == "cindy" else " " + str(rec.get("doing") or ""))
    numbers = {int(x) for x in re.findall(r"(?<![\w#-])#(\d{1,5})(?![\w-])", text)}
    hit = [i for i in shown if i["n"] in numbers]
    if not hit:
        hit = [i for i in shown if len(i.get("title") or "") >= 6 and i["title"] in text]
    return hit[0]["rid"] if len(hit) == 1 else None


def _forget_wrong(root, db, records, items):
    """Once: scheduled runs bound before the rule above (a meeting run, a lesson, a tidy-up that only mentioned an
    item) come off; a run that did the item's work stays."""
    if db.execute("SELECT 1 FROM local_session_skips WHERE key='cleanup:scheduled-v1'").fetchone():
        return
    for key, (rid, r) in list(records.items()):
        if r.get("app") == SCHEDULED and _bind_of(root, r, items) != rid:
            db.execute("DELETE FROM local_session_items WHERE key=?", (key,))
            records.pop(key)
    db.execute("INSERT OR IGNORE INTO local_session_skips VALUES('cleanup:scheduled-v1')")


def _scheduled_view(public, kept):
    """A scheduled run on its item: which run, and what it did there (as kept when it was bound), not what it
    went on to do after."""
    return {**public, "title": f"定时任务 {public['started']} 那一轮", "doing": kept.get("doing") or public.get("doing", "")}


def view(root,by_item,running,items):
    """Ongoing conversations for the sidebar, each with its item. A conversation clearly about one item is bound to it
    by itself (and stays bound); the owner can undo that on the item. Every bound conversation is listed on its item."""
    obs=discover()
    known = {}
    for rid, history in by_item.items():
        for session in history:
            if session.get("session"):
                known.setdefault(session["session"], set()).add(rid)
    with closing(_db(root)) as db, db:
        records={key:(rid,json.loads(data)) for key,rid,data in db.execute("SELECT key,rid,data FROM local_session_items")}
        skipped={key for (key,) in db.execute("SELECT key FROM local_session_skips")}
        _forget_wrong(root,db,records,items)
        for key,r in obs.items():
            if key in skipped:
                continue
            candidates = known.get(r["sid"], set()) | known.get(r.get("sdk"), set())
            if key in records:
                rid, old = records[key]
                # A desktop host id can arrive after its CLI session has been seen.
                if not r.get("host") or r["host"] == old.get("host"):
                    continue
                r = {**old, "host": r["host"]}
            else:
                if len(candidates) > 1:
                    continue
                rid = next(iter(candidates)) if candidates else _bind_of(root, r, items)
            if rid:
                db.execute("INSERT INTO local_session_items VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET data=excluded.data WHERE rid=excluded.rid",
                           (key,rid,json.dumps(r,ensure_ascii=False)))
                records[key]=(rid,r)
    assigned={i["rid"]:i["n"] for i in items}
    active={s.get("session") for s in running if s.get("session")}
    result=[]
    for key,(rid,r) in records.items():
        if rid not in assigned: continue
        identifiers = {v for v in (r["sid"], r.get("sdk")) if v}
        for job in running:
            if job.get("record_id") == rid and job.get("session") in identifiers:
                job.update(native_job="local:" + key, can_open=True)
        matches = [s for s in by_item.get(rid, []) if s.get("session") in identifiers]
        if matches:
            for session in matches:
                session.update(native_job="local:" + key, can_open=True)
        else:
            now=obs.get(key)
            extra={**_public(now or r,key in obs),"key":key}
            if r.get("app")==SCHEDULED: extra=_scheduled_view(extra,r)
            by_item.setdefault(rid,[]).append({**extra,"first":extra["started"],"rounds":1})
    for key,r in obs.items():
        if r["sid"] in active or (r.get("sdk") and r["sdk"] in active): continue
        rid=records[key][0] if key in records else None
        result.append({**_public(r,True),"n":assigned.get(rid),"key":key})
    return result


def unbind(root, key):
    """The owner says a conversation is not about that item: unbind it and never bind it by itself again."""
    with closing(_db(root)) as db, db:
        db.execute("DELETE FROM local_session_items WHERE key=?", (key,))
        db.execute("INSERT OR IGNORE INTO local_session_skips VALUES(?)", (key,))
    return {"ok": True}


def associate(root,key,n):
    from .snapshot import _snapshot
    rec=discover().get(key)
    if not rec: raise MatrixError("这段会话已经不在运行，刷新后再试。")
    rid=next((r.get("record_id") for r in _snapshot(root).get("rows",[]) if str(r.get("编号"))==str(n)),None)
    if not rid: raise MatrixError("找不到这个事项编号。")
    with closing(_db(root)) as db, db:
        db.execute("INSERT OR REPLACE INTO local_session_items VALUES(?,?,?)",(key,rid,json.dumps(rec,ensure_ascii=False)))
    return {"n":n}


def open_native(url):
    from .sessions import NATIVE_URI
    if not NATIVE_URI.fullmatch(url):
        raise MatrixError("原对话地址无效。")
    try:
        if sys.platform == "win32":
            os.startfile(url)
        else:
            subprocess.run(["open", url], capture_output=True, check=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise MatrixError("系统未能打开这段原对话，请检查对应的 AI 客户端是否已安装。") from exc
    return {"opened": url.split(":", 1)[0]}


def open_claude(sid, host=None):
    """Into the Claude app, right at that conversation: a desktop one by its id, a command-line one imported by its id."""
    if host and HOST.fullmatch(host):
        url = "claude://code/continue?session=" + host
    elif sid and UUID.fullmatch(sid):
        url = "claude://resume?session=" + sid
    else:
        raise MatrixError("这段 Claude 对话没有可以打开的编号。")
    return open_native(url)


def open_local(root,config,key):
    with closing(_db(root)) as db:
        row = db.execute("SELECT data FROM local_session_items WHERE key=?", (key,)).fetchone()
    rec = json.loads(row[0]) if row else discover().get(key)
    if not rec or not ID.fullmatch(rec["sid"]): raise MatrixError("没有可打开的原会话。")
    src,sid=rec["source"],rec["sid"]
    if src=="cindy":
        return open_native("cindy://session/" + sid)
    if src=="claude":
        try:
            return open_claude(sid, rec.get("host"))
        except MatrixError:
            # no Claude desktop app to take claude:// links: resume it with the command line in its own folder
            from . import sessions
            from .workenv import claude_binary
            binary = claude_binary(config)
            if not binary or not UUID.fullmatch(sid):
                raise MatrixError("没装 Claude 桌面版，也没找到 claude 命令行，无法打开这段对话。")
            folder = rec.get("cwd") if rec.get("cwd") and Path(rec["cwd"]).is_dir() else root
            sessions.resume_cli(binary, ["--resume", sid], folder)
            return {"opened": "terminal"}
    return open_native("codex://threads/" + sid)


CINDY_APP = Path("/Applications/Cindy.app")
CLAUDE_APP = Path("/Applications/Claude.app")
CHATGPT_APP = Path("/Applications/ChatGPT.app")
PICKUP = ("cindy", "claude", "terminal-claude", "terminal-codex", "terminal-gemini")   # where the owner picks an item up
GPT_OPEN = ("here", "chatgpt", "terminal")                         # where a built-in GPT conversation opens


def apps(config=None):
    """What this computer can use: the apps that are installed and the command-line tools on PATH."""
    from . import workenv
    return {"cindy": CINDY_APP.is_dir(), "claude": CLAUDE_APP.is_dir(), "chatgpt": CHATGPT_APP.is_dir(),
            "terminal-claude": bool(workenv.claude_binary(config)) if config else bool(__import__("shutil").which("claude")),
            "terminal-codex": bool(workenv.codex_binary(config)) if config else bool(__import__("shutil").which("codex")),
            "terminal-gemini": bool(workenv.gemini_binary(config)) if config else bool(__import__("shutil").which("gemini"))}


def pickup_choice(root, found=None):
    """The owner's choice for picking items up, or the first installed (Cindy, Claude, then the command line)."""
    from .thread import setting
    found = found or apps()
    chosen = setting(Path(root), "pickup_app", None)
    if chosen in PICKUP and found.get(chosen):
        return chosen
    return next((k for k in PICKUP if found.get(k)), "terminal-claude")


def gpt_open_choice(root, found=None):
    return "here"   # the built-in GPT's conversation is always read in 小清 (the choice was taken away)


def _gpt_said(root, record_id, limit=12):
    """What the built-in GPT said and handed in on this item (its own conversation files), newest last."""
    from . import sessions
    from .workenv import worker_codex_home
    home = worker_codex_home() or Path.home() / ".codex"
    said = []
    for s in reversed(sessions.by_item(root).get(record_id, [])):
        if s.get("engine") != "gpt" or not s.get("session") or not ID.fullmatch(str(s["session"])):
            continue
        for path in sorted(home.glob(f"sessions/*/*/*/rollout-*{s['session']}.jsonl")):
            said += [f"[{e['at']}] {e['text']}" for e in sessions.read_rollout(path) if e["who"] == "ai"]
    return said[-limit:]


def write_context(root, item, history="", *, buddy=False):
    """The item's folder becomes the place to pick it up: 小清事项.md with the facts, the conversation so far and what
    the built-in GPT already did, plus AGENTS.md / CLAUDE.md so whichever AI opens the folder reads it first."""
    from . import eventbrief, itemwork
    folder = itemwork.workdir_for(root, item["record_id"])
    # Claude opened here (Terminal or the Claude app) reads the owner's own memory, not an empty one for this folder
    from .workenv import owner_claude_memory
    (folder / ".claude").mkdir(exist_ok=True)
    (folder / ".claude/settings.local.json").write_text(json.dumps({"autoMemoryDirectory": owner_claude_memory()}))
    told = eventbrief.build(root, item["record_id"])
    if told:   # the brief: standing on its own, nothing to dig for; the conversation so far follows it
        lines = [told.rstrip()]
        if history:
            lines += ["", "## 这件事之前的对话（小清记录）", history]
        said = _gpt_said(root, item["record_id"])
        if said:
            lines += ["", "## 本机 GPT 之前做这件事时说的话", *said]
        (folder / "事件.md").write_text(told, encoding="utf-8")
        (folder / "小清事项.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        guide = (f"这个文件夹是小清事项 #{item['n']}「{item.get('title') or ''}」的工作文件夹。下面是这件事的简报，照它接着做，不要从头来；"
                 "先用两三句话说清现在到哪一步、还差什么，再问本人接下来要做什么。\n\n" + told)
        if buddy:
            guide = "接手：照下面的简报接着做，按所属项目规范直接续做；没有新反馈不重做、不代验收。\n\n" + told
        for name in ("AGENTS.md", "CLAUDE.md"):
            (folder / name).write_text(guide, encoding="utf-8")
        return folder
    lines = [f"# 小清事项 #{item['n']}：{item.get('title') or ''}", "",
             f"- 状态：{item.get('status') or ''}；谁来做：{item.get('who') or ''}；截止：{item.get('due') or '无'}",
             f"- 来源：{item.get('source') or '手动'} {item.get('source_url') or ''}".rstrip(),
             f"- 要做：{item.get('next') or item.get('title') or ''}"]
    if item.get("criterion"):
        lines.append(f"- 做到算完：{item['criterion']}")
    if item.get("quote"):
        lines += ["", "## 原话", str(item["quote"])[:1500]]
    if buddy:
        for label, key in (("补充材料", "extra"), ("退回意见", "rejected")):
            if item.get(key):
                lines += ["", "## " + label, str(item[key])]
    if item.get("url"):
        lines += ["", "## 已有交付", item["url"]]
    files = [name for name in ("交付.md", "任务单.md", "背景.md", "结果.json") if (folder / name).is_file()]
    if files:
        lines += ["", "## 这个文件夹里已有的材料", *[f"- {name}" for name in files]]
    if history:
        lines += ["", "## 这件事之前的对话（小清记录）", history]
    said = _gpt_said(root, item["record_id"])
    if said:
        lines += ["", "## 本机 GPT 之前做这件事时说的话", *said]
    (folder / "小清事项.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    guide = (f"这个文件夹是小清事项 #{item['n']}「{item.get('title') or ''}」的工作文件夹。\n"
             "接手时先读 小清事项.md：里面有来龙去脉、之前的对话和已经做出的东西。接着往下做，不要从头来；"
             "先用两三句话说清现在到哪一步、还差什么，再问本人接下来要做什么。\n")
    if buddy:
        guide = "接手：先读 小清事项.md、已有交付和最新反馈，再按所属项目规范直接续做；没有新反馈不重做、不代验收。\n"
    for name in ("AGENTS.md", "CLAUDE.md"):
        (folder / name).write_text(guide, encoding="utf-8")
    return folder


def start_in_cindy(root, config, item, history=""):
    """Pick an item up in Cindy (the owner's GPT subscription lives there): a new Cindy task in the item's own folder,
    which holds the whole context. The task binds itself to the item by that folder (see view), so later
    「打开对话」 goes straight back to it."""
    if not CINDY_APP.is_dir():
        raise MatrixError("这台电脑上没有找到 Cindy。")
    from . import cindy_pickup
    route = cindy_pickup.binding(root)
    folder = write_context(root, item, history, buddy=bool(route))
    if route:
        result = cindy_pickup.enqueue(root, route, item, folder, history)
        try:
            subprocess.run(["open", "-a", str(CINDY_APP), "cindy://session/" + route["session"]],
                           capture_output=True, check=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            result["navigation_failed"] = True  # independent of queue/receipt; never resend here
        return result
    try:
        subprocess.run(["open", "-a", str(CINDY_APP), "--", str(folder)], capture_output=True, check=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise MatrixError("无法打开 Cindy。") from exc
    return {"opened": "cindy", "folder": str(folder)}


def pick_up(root, config, item, history="", where=None):
    """Pick an item up with the whole context in the item's folder: in the app chosen for this one item (`where`),
    else in the owner's usual one (设置 → 打开对话). Choosing for one item changes nothing else."""
    found = apps(config)
    if where is not None and (where not in PICKUP or not found.get(where)):
        raise MatrixError("这台电脑上没有这个 App。")
    where = where or pickup_choice(root, found)
    if where == "cindy":
        return start_in_cindy(root, config, item, history)
    if where == "claude":
        return start_for_item(root, config, item, history)
    return start_in_terminal(root, config, item, history, cli=where.split("-", 1)[1])


def start_in_terminal(root, config, item, history="", cli="claude"):
    """For people without a desktop app: the command-line AI in Terminal, in the item's folder."""
    from . import sessions, workenv
    import shlex
    folder = write_context(root, item, history)
    binary = {"claude": workenv.claude_binary, "gemini": workenv.gemini_binary}.get(cli, workenv.codex_binary)(config)
    if not binary:
        raise MatrixError(f"没有找到 {cli} 命令行。")
    prompt = "照当前文件夹 小清事项.md 里的简报接着这件事往下做（不用再去翻别处）。先说清现在到哪一步、还差什么，再问我接下来要做什么。"
    sessions.open_terminal(f"cd {shlex.quote(str(folder))} && {shlex.join([binary, prompt])}")
    return {"opened": "terminal", "folder": str(folder)}


def open_gpt_in_chatgpt(thread_id):
    """A built-in GPT conversation in the ChatGPT app: only this one is linked into the owner's Codex folder
    (a hard link, so both sides share one file and the AI's next round sees what the owner said there)."""
    from .workenv import owner_codex_home, worker_codex_home
    home = worker_codex_home()
    if not ID.fullmatch(thread_id):
        raise MatrixError("这段对话打不开。")
    if not home:
        return open_native("codex://threads/" + thread_id)
    found = sorted(home.glob(f"sessions/*/*/*/rollout-*{thread_id}.jsonl"))
    if not found:
        if any(owner_codex_home().glob(f"sessions/*/*/*/rollout-*{thread_id}.jsonl")):
            return open_native("codex://threads/" + thread_id)
        raise MatrixError("找不到这段对话的记录。")
    for path in found:
        target = owner_codex_home() / path.relative_to(home)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            try:
                os.link(path, target)
            except OSError as exc:
                raise MatrixError("没能把这段对话放进 ChatGPT 的 Codex。") from exc
    open_native("codex://threads/" + thread_id)
    return {"opened": "chatgpt"}


def start_for_item(root, config, item, history=""):
    """The same, in the Claude app."""
    folder = write_context(root, item, history)
    prompt = "照当前文件夹 小清事项.md 里的简报接着这件事往下做（不用再去翻别处）。先说清现在到哪一步、还差什么，再问我接下来要做什么。"
    from urllib.parse import urlencode
    url = "claude://code/new?" + urlencode({"folder": str(folder), "q": prompt})
    try:
        subprocess.run(["open", url], capture_output=True, check=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise MatrixError("无法打开 Claude。") from exc
    return {"opened": "claude", "folder": str(folder)}


# ---- Cindy as the one doing items: its projects, its pickup schedule, the message that sets it up -------------

def schedule_name(root):
    from .instance_command import instance_id
    return "心响｜领活来做 · " + instance_id(root)


def _cindy_db(home=None):
    base = Path(home or Path.home()) / "Library/Application Support/Cindy"
    found = sorted(base.glob("cindy-*.db"))
    return found[0] if found else None


_last_recovery = {}


def recover_cindy(root, jobs):
    """Restore a missing address only from a pickup run covering the claim and reporting that exact item."""
    missing = [j for j in jobs if j.get("driver") == "Cindy" and j.get("n") and j.get("title")
               and not (j.get("session") or j.get("link"))]
    now = time.monotonic()
    if not missing or now - _last_recovery.get(root, float("-inf")) < 300:
        return
    _last_recovery[root] = now
    path = _cindy_db()
    if not path:
        return
    try:
        with closing(_ro(path)) as source, closing(_db(root)) as db, db:
            for job in missing:
                # Job timestamps are stored to the second. The claim may be up to 999ms after this instant.
                claimed = int(datetime.fromisoformat(job["created"]).timestamp()) * 1000
                rows = source.execute("""SELECT s.id, s.list_preview FROM sessions s
                    JOIN schedule_runs r ON r.session_id=s.id JOIN schedules h ON h.id=r.schedule_id
                    WHERE h.name=? AND s.hidden_at IS NULL AND r.fired_at<=?
                      AND coalesce(r.finished_at,s.last_activity_at)>=?""",
                                      (schedule_name(root), claimed + 999, claimed))
                prefix = f"小清 #{job['n']} {job['title']}"
                hits = {sid for sid, preview in rows if ID.fullmatch(sid or "") and (preview or "").startswith(prefix)}
                if len(hits) != 1:
                    continue
                sid = hits.pop()
                changed = db.execute("""UPDATE jobs SET session=? WHERE id=? AND session IS NULL AND link IS NULL
                    AND NOT EXISTS (SELECT 1 FROM local_session_skips WHERE key=?)""",
                                     (sid, job["id"], "cindy:" + sid))
                if changed.rowcount:
                    job["session"] = sid
    except (OSError, sqlite3.Error, ValueError):
        # Older/unavailable host metadata is optional. Explicitly bound jobs remain usable.
        return


def cindy_projects(home=None, limit=8):
    """The owner's Cindy projects (folders), most used first; bots, temporary and download folders left out."""
    db_path = _cindy_db(home)
    if not db_path:
        return []
    with closing(_ro(db_path)) as db:
        rows = db.execute("""SELECT coalesce(project_dir, working_dir) AS d, count(*) FROM sessions
            WHERE hidden_at IS NULL AND coalesce(project_dir, working_dir) IS NOT NULL GROUP BY d ORDER BY 2 DESC LIMIT 40""").fetchall()
    out = []
    for folder, count in rows:
        if not folder or any(x in folder for x in ("/bots/", "/tmp", "/Codex/", "/var/folders/", "/.agent-matrix/")):
            continue
        out.append({"folder": folder, "name": Path(folder).name, "tasks": count})
        if len(out) >= limit:
            break
    return out


def cindy_schedule(root, home=None):
    """Cindy's pickup schedule for 小清, read from Cindy's own records: set up or not, active, last run."""
    db_path = _cindy_db(home)
    if not db_path:
        return None
    with closing(_ro(db_path)) as db:
        cols = {c[1] for c in db.execute("PRAGMA table_info(schedules)")}
        pick = lambda c: c if c in cols else "NULL"
        row = db.execute(f"""SELECT id, status, cron_expr, working_dir, {pick("pre_run_hook_command")}, last_fired_at,
            {pick("last_finished_at")}, agent_kind FROM schedules WHERE name=? ORDER BY updated_at DESC LIMIT 1""", (schedule_name(root),)).fetchone()
        if not row:
            return None
        last = _cindy_last_run(db, row[0])
    sid, status, cron, folder, hook, fired, finished, kind = row
    when = lambda ms: datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%m-%d %H:%M") if ms else ""
    # the hook may run `xinxiang gate` itself or through the project's own check script: either way the gate's
    # answer ({"ok": .., "work": ..}) shows up in the hook output Cindy keeps for each run
    # (looked for in the last few rounds: the round going on right now has no answer written down yet)
    gate_seen = bool(last and last.get("answered"))
    return {"id": sid, "status": status, "cron": cron, "folder": folder or "", "engine": kind,
            # True: the gate answers; False: no hook at all; None: a hook that has not run yet, so not known
            "hooked": True if hook and ("gate" in hook or gate_seen) else (None if hook and not last else False),
            "last_run": when(fired), "last_done": when(finished),
            "last_check": ({"at": when(last["at"]), "result": last["result"]} if last else None)}


def _cindy_last_run(db, schedule_id):
    """Cindy's own log of the latest round: when, what the pre-run check said, whether the AI ran."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schedule_runs'").fetchone():
        return None
    cols = {c[1] for c in db.execute("PRAGMA table_info(schedule_runs)")}
    if not {"schedule_id", "fired_at", "status"} <= cols:
        return None
    hook = "pre_run_hook_result" if "pre_run_hook_result" in cols else "NULL"
    rows = db.execute(f"SELECT fired_at, status, {hook} FROM schedule_runs WHERE schedule_id=? ORDER BY fired_at DESC LIMIT 6",
                      (schedule_id,)).fetchall()
    if not rows:
        return None

    def said(out):
        try:
            return str(json.loads(out).get("stdout") or "") if out else ""   # Cindy keeps the hook result as JSON
        except (ValueError, AttributeError):
            return str(out or "")
    fired, status, out = rows[0]
    result = {"skipped": "没活，跳过", "running": "正在做", "failed": "出错了", "error": "出错了"}.get(status, "领了活" if status else "")
    return {"at": fired, "result": result, "hook": said(out), "answered": any('"work"' in said(o) for _, _, o in rows)}


_CINDY_SEEN = {}   # when, projects, schedule: the last time Cindy's records could be read


def cindy_status(root):
    """For the settings page: installed, projects to choose from, and whether the pickup schedule is in place."""
    if not CINDY_APP.is_dir():
        return {"installed": False}
    from .thread import setting
    try:
        projects, schedule = cindy_projects(), cindy_schedule(root)
        _CINDY_SEEN[root] = (time.time(), projects, schedule)
    except ISSUES:
        # Cindy was writing its records at that moment: what was read a moment ago still holds
        when, projects, schedule = _CINDY_SEEN.get(root, (0, [], None))
        if time.time() - when >= 900:
            projects, schedule = [], None
    chosen = setting(Path(root), "cindy_project", "") or (projects[0]["folder"] if projects else "")
    ok = bool(schedule and schedule["status"] == "active" and schedule["hooked"] is True)
    return {"installed": True, "projects": projects, "project": chosen, "schedule": schedule, "ready": ok,
            "same_project": bool(schedule and chosen and schedule["folder"] == chosen)}


def cindy_setup_text(root):
    """The one message the owner sends to Cindy: its own AI creates (or updates) the pickup schedule."""
    from .instance_command import command
    status = cindy_status(root)
    project = status.get("project") or "（你的项目文件夹）"
    cmd = command(root)
    return f"""请用你的定时任务工具一次做完下面的配置，中间不要停下来问我，也不要留步骤给我；做完再一起告诉我结果。

第一步，建（已有同名的就改成下面这样）一个定时任务，替小清做事：

- 名称：{schedule_name(root)}
- 频率：每 5 分钟（cronExpr="*/5 * * * *"，timezone="Asia/Shanghai"，recurring=true）
- 引擎：codex（用我在 Cindy 里绑定的 GPT 订阅），effort=high
- 工作目录（workingDir）：{project}
- silentWhenIdle=true；不发桌面和飞书通知
- 前置检查：用 schedule_set_pre_run_hook 挂一个前置检查，执行 `{cmd} gate`，原样沿用它的退出码：0 = 有活放行，2 = 没活跳过本轮（不烧 token）
- prompt 用下面这段：

你是本人在 Cindy 里的 AI 员工，替小清做事。一次只做一件，做完就结束。
1. 运行 `{cmd} next --driver Cindy --session "<当前 Cindy 对话的实际会话编号>"`，拿到这件事（folder、instructions、job）。返回 {{"idle": true}} 就直接结束。
2. 回复第一行写「小清 #编号 标题」。
3. kind 是 item 的，属于当前项目：按本项目的规范、模板和记忆来做；小清只是派活、收交付的系统，不是要做需求的产品。kind 是 meeting、chat、triage、learn 的是整理类的活：只按 instructions 做，不要套用项目模板。
4. 按 instructions 做，交付文件写到 folder 里；按 instructions 末尾的命令报进度、交活：`{cmd} submit --job <job>`。返回 fix 就按 problem 改好再交。

第二步，让小清有活时能马上叫你，不用等下一个 5 分钟：
1. 用 schedule_update 给「{schedule_name(root)}」打开 Webhook 触发：webhookTrigger 设为 {{"source": {{"preset": "standard-webhooks", "signed": false}}}}。
   不验签就行：收到请求只会跑一轮前置检查，没活照样跳过、不花 token，也不用密钥。
2. 用 schedule_webhook_list 找到这个定时任务的接收地址。
3. 运行 `{cmd} wake-hook --driver Cindy --url "<接收地址>"`。它会真叫你一次试通，返回 "ok": true 就接好了；不是的话按它说的原因改好再运行一次。

第三步，用 schedule_get 读回来核对：名称、频率、工作目录、前置检查、Webhook 都对。最后用几行告诉我：哪些配好了、试叫通没通。"""


def continue_chat(config, job, engine, session, link):
    """「在 X 中接着聊」: the AI's own desktop app, right at this conversation; else a terminal that resumes it in the
    folder it ran in. MatrixError when neither can — the page then shows the conversation's text instead.
    Only opens: nothing is said into the conversation."""
    from . import sessions
    where = sessions.open_with(engine, session, link)
    if where == "link":
        return {"link": link}
    if where in ("cindy", "claude") and link:
        return {**open_native(link), "engine": engine}
    if where == "cindy":
        return {**open_native("cindy://session/" + session), "engine": "cindy"}
    if where == "claude":
        return {**open_claude(None, session), "engine": "claude"}
    if where == "chatgpt":
        try:
            return {**(open_native(link) if link else open_gpt_in_chatgpt(session)), "engine": "gpt"}
        except MatrixError:
            where = "terminal"   # the ChatGPT app could not take it: the command line, same conversation
    if where != "terminal":
        raise MatrixError("这段对话在这台电脑上打不开。")
    folder = job.get("folder") or ""
    if not folder or not Path(folder).is_dir():
        raise MatrixError("这段对话当时的工作文件夹已经不在了，终端里接不上。")
    if engine == "gpt":
        from .workenv import _env, codex_binary, provider_overrides
        binary = codex_binary(config)
        if not binary:
            raise MatrixError("没有找到 codex 命令，终端里接不上。")
        sessions.resume_cli(binary, ["resume", *provider_overrides(), session], folder, env=_env(config))
    elif engine == "claude":
        from .workenv import claude_binary
        binary = claude_binary(config)
        if not binary or not sessions.SAFE_ID.fullmatch(session or ""):
            raise MatrixError("没有找到 claude 命令，终端里接不上。")
        sessions.resume_cli(binary, ["--resume", session], folder)
    elif engine == "gemini":
        from .workenv import gemini_binary
        binary = gemini_binary(config)
        if not binary:
            raise MatrixError("没有找到 Gemini 命令，终端里接不上。")
        sessions.resume_cli(binary, ["--resume", session], folder)
    else:
        raise MatrixError("这段对话在这台电脑上打不开。")
    return {"opened": "terminal", "engine": engine}


def open_session(root, config, job_id, original=False):
    """Open one conversation so the owner can keep talking to it: a link → returned for the browser;
    a local GPT / Claude conversation → a Terminal window that resumes it."""
    if job_id.startswith("pickup:"):
        from .cindy_pickup import delivered_session
        return open_native("cindy://session/" + delivered_session(root, job_id[7:]))
    if job_id.startswith("local:"):
        return open_local(root, config, job_id[6:])
    from . import sessions
    job = sessions._job(root, job_id)
    engine, session, link = sessions._session_of(job)
    if original:
        return continue_chat(config, job, engine, session, link)
    if link:
        return open_native(link) if sessions.NATIVE_URI.fullmatch(link) else {"link": link}
    if engine == "gemini" and session and ID.fullmatch(session):
        from .workenv import gemini_binary
        binary = gemini_binary(config)
        if not binary:
            raise MatrixError("未找到 Gemini CLI，无法打开原对话。")
        sessions.resume_cli(binary, ["--resume", session], job["folder"])
        return {"opened": "terminal"}
    if engine == "claude" and session:   # the same way 「接着聊」 goes (Claude.app does not load command-line conversations)
        return continue_chat(config, job, engine, session, link)
    # the built-in GPT runs `codex exec`: read here (default), in the ChatGPT app, or resumed in Terminal (设置 → AI 对话)
    where = gpt_open_choice(root)
    if where == "chatgpt" and session:
        return {**open_gpt_in_chatgpt(session), "engine": engine}
    if where == "terminal" and session:
        sessions.open_terminal(sessions.command(root, config, job_id))
        return {"opened": "terminal", "engine": engine}
    return {"transcript": True, "engine": engine}


# ---- 用订阅驱动小清时：接入就在终端里打开本人的 Claude Code / Codex，带着这段话开工；要他做的那一两步，他在旁边看着做 ----

def terminal_prompt(root, what):
    """What the owner's own Claude Code / Codex is told, in a terminal opened for them, to connect one tool."""
    from .setupasks import WHAT
    from .setupshim import _cmd
    cmd = _cmd(root)
    name = WHAT.get(what, what)
    only = "" if what == "fix" else f" --only {what}"
    guide = f"\n- 接微信前先运行 `{cmd} guide wechat`，读完整说明再动手（微信是用开源的 wechat-cli 只在本机读，不要自己写读取微信的办法）。" if what == "wechat" else ""
    return f"""请你帮我把电脑上的「小清」{'剩下没配好的部分' if what == 'fix' else '接上' + name}。超级清单是本机的待办工具（里面的 AI 助手叫小清）：把要做的事收进来，交给 AI 做，做完我来验收。

- 先运行 `{cmd} doctor{only}`，照它列的步骤一步步做。{guide}
- 开始前用一句话告诉我要做什么、大概几分钟、中间要我做哪一两件事。
- 要我做的（登录、扫码、输开机密码、点允许）说清楚在哪做、做什么，等我说好了再继续。密码和验证码只输在终端或网页里，不要发给你。
- 做完再运行一次 `{cmd} doctor{only}`，显示已就绪再告诉我「{'都配好了' if what == 'fix' else name + '接好了'}」；没接成就说清卡在哪。
- 只做接入相关的事；飞书、微信里的内容只读，不发任何消息。"""


def setup_in_terminal(root, config, engine, what):
    """Open the owner's own command-line AI (the subscription that drives 小清) in a terminal to connect one tool."""
    import shlex
    from . import sessions, workenv
    from pathlib import Path
    from .models import MatrixError
    windows = _windows()   # no osascript there: a new console window, the way 「继续原对话」 opens one
    if engine == "api":   # the owner's API Key: opened by 小清's own command, so the key stays out of the terminal
        import sys
        from .engines import api_interactive
        from .setupasks import WHAT
        from .setupshim import _cmd
        api_interactive(config, "")   # says now, not in the terminal, when something is missing
        what = what if what in WHAT else "fix"
        if windows:
            _new_console([sys.executable, "-m", "agent_matrix.setupcheck", "connect", what, "--config", str(Path(root) / "config.yaml")], root)
        else:
            sessions.open_terminal(f"{_cmd(root)} connect {shlex.quote(what)}")
        return {"opened": "terminal"}
    binary = {"claude": workenv.claude_binary, "codex": workenv.codex_binary, "gemini": workenv.gemini_binary}.get(engine, lambda c: "")(config)
    if not binary:
        raise MatrixError("这台电脑上找不到驱动小清的那个 AI 的命令行。")
    if windows:
        _new_console([binary, terminal_prompt(root, what)], Path.home())
    else:
        sessions.open_terminal(f"cd {shlex.quote(str(Path.home()))} && {shlex.join([binary, terminal_prompt(root, what)])}")
    return {"opened": "terminal"}


def _windows():
    import os
    return os.name == "nt"


def _new_console(argv, folder):
    """Windows: the program in a console window of its own, for the owner to answer it there."""
    import subprocess
    from .models import MatrixError
    try:
        subprocess.Popen(argv, cwd=str(folder), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
    except OSError as exc:
        raise MatrixError("没能打开命令行窗口：" + str(exc)[:120]) from exc

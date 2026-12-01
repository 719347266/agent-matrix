"""企业微信、钉钉：在这台电脑上用它们的命令行（wecom-cli、dws）只读地读，和飞书、微信走同一条路。

    run(argv, ...)                       one call to the command, its JSON answer; MatrixError says what went wrong
    put_meeting(root, state, ...)        a finished meeting with its words: into the same queue as Feishu meetings,
                                         the transcript already in hand, so the same AI round picks out the todos
    put_agenda(state, source, events)    the coming meetings and appointments: shown in 日程, and alerts wait while
                                         the owner is in one (proactive.quiet)
    agenda(state)                        everything put there, from every source
    file_lines(config, root, state, ...) chat lines into chat_candidates, through the same filter as WeChat
    LABEL                                how each source is named on the page

Pure code, no model. Nothing is sent anywhere.
"""
from datetime import datetime, timedelta
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from ..models import MatrixError
from .chats import classify, muted_chat, owner_words, recent_lines, skipped_chat, skipped_text

LABEL = {"wecom": "企业微信", "dingtalk": "钉钉", "mail": "邮箱", "telegram": "电报", "tencent_meeting": "腾讯会议"}
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
AGENDA_KEY = "outside:agenda:"
MEETING_DAYS = 3            # meetings that ended within this many days are read (a first read does not dig up the past)
TRANSCRIPT_WAIT = timedelta(hours=24)   # a meeting whose words are not there yet is asked again until then
NOW = threading.Event()     # 「刚连好，马上读」: the reader in the background program goes at once
EVERY_MINUTES = 5
ALL = re.compile(r"@(所有人|全体成员|all|All|ALL|everyone)(?![\w])")


def find(config, field, command):
    """The command: the path set in config, else on PATH, else in npm's global folder (a fresh install)."""
    set_ = getattr(config, field, "") or ""
    if set_ and Path(set_).exists():
        return set_
    found = shutil.which(command)
    if found:
        return found
    for folder in (Path.home() / ".npm-global/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
                   Path(os.environ.get("APPDATA", "")) / "npm" if os.name == "nt" else None):
        if folder and (folder / command).exists():
            return str(folder / command)
        if folder and os.name == "nt" and (folder / f"{command}.cmd").exists():
            return str(folder / f"{command}.cmd")
    return ""


def run(argv, *, timeout=60, what="命令行"):
    """One call, its JSON answer (dict or list). The command's own words are the error, never message text."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise MatrixError(f"{what}太久没有返回。") from None
    except OSError as exc:
        raise MatrixError(f"{what}启动不了（{type(exc).__name__}）。") from None
    out = (done.stdout or "").strip()
    try:
        data = json.loads(out) if out else None
    except ValueError:
        data = None
    if data is None:
        lines = [ln.strip() for ln in f"{done.stderr}\n{done.stdout}".splitlines() if ln.strip()]
        raise MatrixError(f"{what}没有返回结果" + (f"：{lines[-1][:160]}" if lines else "。"))
    return data


# ---- meetings ---------------------------------------------------------------------------------------

def meeting_id(source, key):
    """The id this meeting has here: safe as a folder name, the same every time for the same meeting."""
    return f"{source}-{sha1(str(key).encode()).hexdigest()[:20]}"


def known_meeting(state, mid):
    return state.db.execute("SELECT status FROM meeting_queue WHERE meeting_id=?", (mid,)).fetchone() is not None


def put_meeting(root, state, source, key, meta, text, now):
    """A finished meeting and what was said in it. Its words are written where Feishu transcripts go and the
    meeting waits as 「prepared」: the next AI round picks its todos out like any other. Returns the id here, or
    None when it is already here."""
    mid = meeting_id(source, key)
    if known_meeting(state, mid):
        return None
    text = str(text or "").strip()
    if not text:
        raise ValueError("没有会议原文")
    folder = Path(root) / "state/meeting-transcripts" / mid
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    path = folder / "transcript.md"
    path.write_text(text + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    digest = sha256(path.read_bytes()).hexdigest()
    meta = {**meta, "meeting_id": mid, "source": source, "source_label": LABEL.get(source, source)}
    from .. import cloudaccount   # the month's meetings used up: kept here as quota_wait, sorted out once there is room
    status = "prepared" if cloudaccount.meeting_allow(root, mid, meta.get("topic", "")) else "quota_wait"
    state.db.execute("INSERT OR IGNORE INTO meeting_queue(meeting_id,metadata,status,next_check,transcript_path,transcript_sha256) "
                     "VALUES(?,?,?,?,?,?)",
                     (mid, json.dumps(meta, ensure_ascii=False), status, now.isoformat(), str(path.relative_to(Path(root))), digest))
    state.db.commit()
    return mid


def waiting(state, source):
    """Meetings whose words were not there yet: {their key there: first seen}."""
    return dict(state.get(f"{source}:meetings-waiting") or {})


def wait_for(state, source, key, now):
    left = waiting(state, source)
    left.setdefault(str(key), now.isoformat())
    # keep only what is still worth asking about
    left = {k: v for k, v in left.items() if now - datetime.fromisoformat(v) < TRANSCRIPT_WAIT}
    state.set(f"{source}:meetings-waiting", left)


def gave_up(state, source, key, now):
    first = waiting(state, source).get(str(key))
    return bool(first) and now - datetime.fromisoformat(first) >= TRANSCRIPT_WAIT


def done_waiting(state, source, key):
    left = waiting(state, source)
    if left.pop(str(key), None) is not None:
        state.set(f"{source}:meetings-waiting", left)


# ---- what is coming (日程) ------------------------------------------------------------------------------

def put_agenda(state, source, events, now):
    """[{event_id, summary, start_time, end_time}] (ISO times), as Feishu's agenda keeps them."""
    keep = [e for e in events if isinstance(e, dict) and e.get("start_time") and e.get("end_time")]
    state.set(AGENDA_KEY + source, {"checked_at": now.isoformat(), "events": keep[:300]})


def agenda(state):
    out = []
    for source in LABEL:
        out += [{**e, "source": source} for e in (state.get(AGENDA_KEY + source) or {}).get("events", [])]
    return out


# ---- chats ------------------------------------------------------------------------------------------------

def _not_for_owner(kind, mode, text, from_owner, muted):
    """As for WeChat: in a group only what @-s or names the owner (or the owner's own promise) goes on; @所有人 does
    not. In a private chat what the other person says may be for them."""
    if not kind:
        return "只是客套话或表情"
    if muted and kind != "@你":
        return "这个会话设成只看 @你"
    if mode == "group" and not from_owner and kind not in ("@你", "找你的"):
        return "群里没有点名找你" if not ALL.search(text) else "@所有人，不是点名找你"
    return None


def file_lines(config, root, state, now, source, chats, *, me=()):
    """chats: [{"id", "name", "group": bool, "lines": [{"id", "at": "YYYY-MM-DD HH:MM", "sender", "text",
    "mine": bool, "at_me": bool}]}]. Each line kept goes into chat_candidates once (its id), with the two lines
    before it. Returns how many were looked at and kept."""
    label = LABEL[source]
    names = owner_words(config) | {n for n in me if len(n) >= 2}
    kept = scanned = 0
    for chat in chats:
        if skipped_chat(config, chat.get("name") or ""):
            continue
        cname = f"{label} · {chat.get('name') or '会话'}"
        muted = muted_chat(config, chat.get("name") or "")
        history_key = f"{source}:recent:{chat['id']}"
        history = recent_lines(state, history_key)
        dialog_key = f"{source}:dialog:{chat['id']}"
        dialog = {r["id"]: r for r in state.get(dialog_key) or []}
        for line in chat.get("lines") or []:
            mode = "group" if line.get("group", chat.get("group")) else "p2p"
            text = " ".join(str(line.get("text") or "").split())
            sender, mine = str(line.get("sender") or "").strip(), bool(line.get("mine"))
            if not text or skipped_text(config, text):
                continue
            scanned += 1
            mentioned = bool(line.get("at_me")) or (not mine and any("@" + w in text for w in names))
            kind = classify(text, from_owner=mine, chat_mode=mode, names=names, mentioned=mentioned)
            mid = f"{source}:" + sha1(f"{chat['id']}|{line.get('id') or ''}|{line.get('at')}|{sender}|{text}".encode("utf-8")).hexdigest()[:24]
            speaker = "我" if mine else ("对方" if sender in ("我", "本人") else sender)
            if mode == "p2p" and not muted:
                dialog[mid] = {"id": mid, "at": str(line.get("at") or "")[:16], "who": speaker, "text": text[:200]}
            if _not_for_owner(kind, mode, text, mine, muted) is not None:
                history.append(f"{speaker}：{text[:120]}")
                continue
            state.db.execute("INSERT OR IGNORE INTO chat_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)", (
                mid, chat["id"], cname, mode, sender, speaker, str(line.get("at") or "")[:16], text[:500],
                json.dumps(history[-2:], ensure_ascii=False), kind, "pending"))
            kept += state.db.execute("SELECT changes()").fetchone()[0]
            if line.get("reply_source"):
                state.db.execute("INSERT OR IGNORE INTO kv(key,value) VALUES(?,?)",
                                 ("reply-source:" + mid, json.dumps(line["reply_source"], ensure_ascii=False)))
            history.append(f"{speaker}：{text[:120]}")
        if dialog:
            state.set(dialog_key, sorted(dialog.values(), key=lambda r: r["at"])[-32:])
        state.set(history_key, history[-2:])
    state.db.commit()
    if kept:
        from .. import activity
        activity.log(root, "detect", f"{label}里发现 {kept} 条可能跟你有关的话，很快统一提取")
    return {"scanned": scanned, "candidates": kept}


def status(state, source):
    return state.get(f"{source}:status") or {}


def set_status(state, source, now, **values):
    state.set(f"{source}:status", {"at": now.strftime("%m-%d %H:%M"), **values})

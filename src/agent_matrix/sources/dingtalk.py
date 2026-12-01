"""钉钉 → 聊天、AI 听记、日程。Pure code, no model.

Read through DingTalk's own command `dws` (npm: dingtalk-workspace-cli), signed in once in the browser. The
company admin may have to switch on 「CLI 访问」 first (开发者后台 → CLI 访问管理).

    聊天    group lines that @ the owner (「@我」), and private chats with new lines: the same filter as WeChat and
            Feishu, then the same AI round picks out what someone wants of the owner
    听记    AI 听记 (recorded meetings) of the last days with their words go to the meeting queue, like Feishu's
    日程    the next two weeks show in 日程

    collect(config, state, now)   talks to the command (slow, no lock, no writes)
    store(config, root, state, now, read)   files it (quick, under the lock)
    check(config)                 what can be read right now, for the settings page
"""
from datetime import datetime, timedelta
import json
import re

from ..models import MatrixError
from . import outside

SOURCE = "dingtalk"
AGENDA_DAYS = 14
CHAT_HOURS = 24             # a first read looks back this far
PRIVATE_PER_ROUND = 8
TRANSCRIPT_PAGES = 40
SETTLE = timedelta(minutes=20)   # a 听记 younger than this may still be recording
LOGIN = re.compile(r"未登录|not logged in|unauthenticated|token.*(expired|invalid)|登录已过期|请先登录", re.I)
CLOSED = re.compile(r"CLI 访问|未开通|not enabled|管理员|permission denied|无权限|forbidden", re.I)


def binary(config):
    return outside.find(config, "dingtalk_binary", "dws")


def call(cli, *args, timeout=90):
    """One `dws` call with JSON out. The answer's `result` (or the whole answer); MatrixError with what went wrong:
    code "login" when not signed in, "closed" when the company has not opened it."""
    data = outside.run([cli, *args, "-f", "json"], timeout=timeout, what="钉钉命令行")
    bad = isinstance(data, dict) and (data.get("ok") is False or data.get("success") is False or isinstance(data.get("error"), (dict, str)))
    if bad:
        error = data.get("error")
        said = (error.get("message") or error.get("reason") or "") if isinstance(error, dict) else str(error or data.get("message") or "")
        hint = (error.get("hint") or "") if isinstance(error, dict) else ""
        err = MatrixError(f"钉钉返回错误：{str(said)[:120]}" if said else "钉钉返回错误。")
        err.code = "login" if LOGIN.search(f"{said} {hint}") else "closed" if CLOSED.search(f"{said} {hint}") else "error"
        raise err
    return data.get("result", data) if isinstance(data, dict) and "result" in data and data.get("success") is not None else data


def rows(payload, *keys):
    """The list in an answer, wherever it is (a list itself, or under result / data and a usual name)."""
    keys = keys or ("items", "itemList", "list", "records", "messages", "events", "conversations", "data", "result")
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for k in keys:
        v = payload.get(k)
        if isinstance(v, list):
            return v
    for k in ("result", "data"):
        if isinstance(payload.get(k), dict):
            got = rows(payload[k], *keys)
            if got:
                return got
    return []


def status(cli):
    """{"signed_in": bool | None, "me": name or ""}."""
    try:
        data = outside.run([cli, "auth", "status", "-f", "json"], timeout=30, what="钉钉命令行")
    except MatrixError:
        return {"signed_in": None, "me": ""}
    if not isinstance(data, dict):
        return {"signed_in": None, "me": ""}
    me = ""
    for k in ("userName", "user_name", "nick", "name", "displayName"):
        for where in (data, data.get("user") if isinstance(data.get("user"), dict) else {}, data.get("profile") if isinstance(data.get("profile"), dict) else {}):
            if isinstance(where, dict) and isinstance(where.get(k), str) and where[k].strip():
                me = me or where[k].strip()
    return {"signed_in": bool(data.get("authenticated")), "me": me}


# ---- small helpers ---------------------------------------------------------------------------------------

def _first(d, *keys):
    for k in keys:
        v = d.get(k) if isinstance(d, dict) else None
        if v not in (None, ""):
            return v
    return None


def _time(value, tz):
    """A time as DingTalk gives it (epoch ms or s, or text) → aware datetime, or None."""
    if value in (None, ""):
        return None
    if isinstance(value, dict):
        value = value.get("dateTime") or value.get("date")
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            v = int(value)
            return datetime.fromtimestamp(v / 1000 if v > 10**11 else v, tz)
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00").replace("/", "-"))
        return at.astimezone(tz) if at.tzinfo else at.replace(tzinfo=tz)
    except (TypeError, ValueError, OSError):
        return None


def _name(value):
    if isinstance(value, dict):
        return str(_first(value, "name", "nick", "displayName", "userName") or "")
    return str(value or "")


def _text(m):
    t = _first(m, "text", "content", "msgContent")
    if isinstance(t, dict):
        t = _first(t, "content", "text")
    return " ".join(str(t or "").split())


def _line(m, tz, me):
    at = _time(_first(m, "createTime", "sendTime", "time", "createAt"), tz)
    sender = _name(_first(m, "sender", "senderName", "senderNick", "from"))
    kind = str(_first(m, "messageType", "msgType", "type") or "text").lower()
    return {"id": str(_first(m, "messageId", "msgId", "id") or ""), "at": at.strftime("%Y-%m-%d %H:%M") if at else "",
            "reply_source": {"identity_known": bool(me), "sender_id": _first(m, "senderId", "senderUserId") or sender,
                             "route": {"kind": "dingtalk", "message_id": _first(m, "messageId", "msgId", "id")}},
            "sender": sender, "text": _text(m) if kind in ("text", "markdown", "richtext", "rich_text", "1") else "",
            "mine": bool(me) and sender == me, "when": at}


# ---- reading -------------------------------------------------------------------------------------------------

def _at_me(cli, since, tz, me):
    """Group lines that @ the owner since then, by chat."""
    days = max(1, min(7, (datetime.now(tz) - since).days + 1))
    data = call(cli, "chat", "+at-me", "--days", str(days), "--page-all", "--max-items", "100")
    chats = {}
    for m in rows(data, "messages", "items"):
        line = _line(m, tz, me)
        if not line["text"] or not line["when"] or line["when"] <= since:
            continue
        cid = str(_first(m, "conversationId", "openConversationId", "cid") or "")
        name = str(_first(m, "conversationName", "conversationTitle", "conversation", "groupName", "chatName") or "群聊")
        chat = chats.setdefault(cid or name, {"id": cid or name, "name": name, "group": True, "lines": []})
        chat["lines"].append({**line, "at_me": True})
    return list(chats.values())


def _private(cli, since, tz, me):
    """Private chats with new lines since then, each with its lines (oldest first)."""
    data = call(cli, "chat", "+recent-conversations", "--start", since.strftime("%Y-%m-%d %H:%M:%S"))
    out = []
    for c in rows(data, "conversations", "items", "list"):
        kind = str(_first(c, "type", "conversationType", "chatType") or "").lower()
        if kind not in ("single", "p2p", "1", "user", "private", "direct"):
            continue
        cid = str(_first(c, "openConversationId", "conversationId", "id") or "")
        if not cid:
            continue
        name = str(_first(c, "name", "title") or "")
        try:
            got = call(cli, "chat", "+chat-messages", "--open-conversation-id", cid, "--start", since.isoformat(timespec="seconds"),
                       "--order", "asc", "--page-all", "--max-items", "80", "--no-reactions")
        except MatrixError:
            continue
        lines = []
        for m in rows(got, "messages", "items"):
            line = _line(m, tz, me)
            if line["text"] and line["when"] and line["when"] > since:
                line["mine"] = line["mine"] or (bool(name) and line["sender"] != name)   # a private chat: not them, so the owner
                lines.append(line)
        if lines:
            out.append({"id": cid, "name": name or next((ln["sender"] for ln in lines if not ln["mine"]), "单聊"), "group": False, "lines": lines})
        if len(out) >= PRIVATE_PER_ROUND:
            break
    return out


def transcript(cli, uuid):
    """Everything said in one 听记: 「说话人：话」 lines, every page."""
    lines, token = [], ""
    for _ in range(TRANSCRIPT_PAGES):
        data = call(cli, "minutes", "get", "transcription", "--id", uuid, *(["--next-token", token] if token else []), timeout=120)
        for p in rows(data, "paragraphs", "paragraphList", "items", "list", "sentences"):
            if isinstance(p, dict):
                said = _first(p, "text", "content", "sentence", "paragraph")
                if isinstance(said, list):
                    said = "".join(str(_first(s, "text", "content") or "") if isinstance(s, dict) else str(s) for s in said)
                if said:
                    who = _first(p, "speakerName", "speaker", "userName", "nickName")
                    lines.append(f"{_name(who)}：{said}" if who else str(said))
            elif isinstance(p, str) and p.strip():
                lines.append(p.strip())
        inner = data.get("result", data) if isinstance(data, dict) else {}
        token = str(_first(inner, "nextToken", "next_token") or _first(data, "nextToken") or "") if isinstance(inner, dict) else ""
        if not token:
            break
    return "\n".join(lines).strip()


def _minutes(cli, start, end, tz):
    data = call(cli, "minutes", "list", "all", "--start", start.strftime("%Y-%m-%d %H:%M:%S"), "--end", end.strftime("%Y-%m-%d %H:%M:%S"), "--max", "50")
    out = []
    for m in rows(data, "itemList", "items", "list", "records", "minutes"):
        if isinstance(m, str):
            try:
                m = json.loads(m)
            except ValueError:
                continue
        uuid = _first(m, "taskUuid", "id", "task_uuid")
        if not uuid:
            continue
        begin = _time(_first(m, "startTime", "beginTime", "createTime", "gmtCreate"), tz)
        length = _first(m, "duration", "durationMs", "recordDuration")
        try:
            length = int(length)
            length = length / 1000 if length > 100000 else length   # ms or s
        except (TypeError, ValueError):
            length = None
        finish = _time(_first(m, "endTime", "finishTime"), tz) or (begin + timedelta(seconds=length) if begin and length else None)
        out.append({"uuid": str(uuid), "title": str(_first(m, "title", "name") or "钉钉听记"), "start": begin, "end": finish,
                    "status": str(_first(m, "status", "taskStatus", "recordStatus") or "").lower(),
                    "url": str(_first(m, "url", "accessUrl", "link") or "")})
    return out


def _agenda(cli, now):
    end = now + timedelta(days=AGENDA_DAYS)
    data = call(cli, "calendar", "event", "list", "--start", now.isoformat(timespec="seconds"), "--end", end.isoformat(timespec="seconds"), "--limit", "100")
    events = []
    for e in rows(data, "events", "items", "list"):
        start, finish = _time(_first(e, "start", "startTime"), now.tzinfo), _time(_first(e, "end", "endTime"), now.tzinfo)
        state = str(_first(e, "status", "eventStatus") or "").lower()
        if not start or not finish or state == "cancelled":
            continue
        events.append({"event_id": "dingtalk-" + str(_first(e, "id", "eventId") or start.isoformat()), "summary": str(_first(e, "summary", "title") or "钉钉日程"),
                       "start_time": start.isoformat(), "end_time": finish.isoformat()})
    return events


def collect(config, state, now, *, days=outside.MEETING_DAYS):
    """What there is to read since last time. Slow; no lock; no writes. MatrixError when the command cannot be
    used at all (not installed, not signed in)."""
    cli = binary(config)
    if not cli:
        raise MatrixError("这台电脑上没有装钉钉命令行（dws）。")
    st = status(cli)
    if st["signed_in"] is False:
        raise MatrixError("钉钉还没登录：在设置里点「连接钉钉」，在打开的网页里扫码。")
    me = st["me"] or state.get("dingtalk:me") or ""
    upto = state.get("dingtalk:chats-upto")
    since = max(now - timedelta(hours=CHAT_HOURS), datetime.fromisoformat(upto)) if upto else now - timedelta(hours=CHAT_HOURS)
    read = {"me": me, "chats": [], "meetings": [], "waiting": [], "agenda": [], "closed": [], "problems": []}
    for name, step in (("聊天", lambda: read["chats"].extend(_at_me(cli, since, now.tzinfo, me) + _private(cli, since, now.tzinfo, me))),
                       ("听记", lambda: _read_minutes(cli, state, now, days, read)),
                       ("日程", lambda: read["agenda"].extend(_agenda(cli, now)))):
        try:
            step()
            if name == "聊天":
                read["chats_upto"] = now.isoformat()
        except MatrixError as exc:
            if getattr(exc, "code", "") == "login":
                raise MatrixError("钉钉登录过期了：在设置里点「连接钉钉」重新登录。") from None
            (read["closed"] if getattr(exc, "code", "") == "closed" else read["problems"]).append(f"{name}：{str(exc)[:80]}")
    return read


def _read_minutes(cli, state, now, days, read):
    for m in _minutes(cli, now - timedelta(days=days), now, now.tzinfo):
        key = m["uuid"]
        if outside.known_meeting(state, outside.meeting_id(SOURCE, key)) or outside.gave_up(state, SOURCE, key, now):
            continue
        if any(w in m["status"] for w in ("record", "processing", "ing", "pause")) or (m["start"] and now - m["start"] < SETTLE and not m["end"]):
            continue   # still being recorded or turned into text
        text = transcript(cli, key)
        (read["meetings"] if text else read["waiting"]).append({**m, "key": key, "text": text})


def store(config, root, state, now, read):
    """File what collect() read. Quick; call under the project lock."""
    added = []
    for m in read["meetings"]:
        start = m["start"] or now
        meta = {"topic": m["title"], "start_time": start.isoformat(), "end_time": (m["end"] or start).isoformat(), "source_url": m.get("url") or ""}
        if outside.put_meeting(root, state, SOURCE, m["key"], meta, m["text"], now):
            added.append(m["title"])
        outside.done_waiting(state, SOURCE, m["key"])
    for m in read["waiting"]:
        outside.wait_for(state, SOURCE, m["key"], now)
    if read["agenda"] or not any(p.startswith("日程") for p in read["problems"] + read["closed"]):
        outside.put_agenda(state, SOURCE, read["agenda"], now)
    if read.get("me"):
        state.set("dingtalk:me", read["me"])
    chat = outside.file_lines(config, root, state, now, SOURCE, read["chats"], me=[read["me"]] if read.get("me") else [])
    if read.get("chats_upto"):
        state.set("dingtalk:chats-upto", read["chats_upto"])
    if added:
        from .. import activity
        activity.log(root, "detect", f"钉钉听记：{'、'.join(added[:3])}" + (f" 等 {len(added)} 场" if len(added) > 3 else "") + "，很快提取里面给你的事")
    out = {"meetings": len(added), "waiting": len(read["waiting"]), "agenda": len(read["agenda"]), "chats": len(read["chats"]), **chat}
    outside.set_status(state, SOURCE, now, ok=True, closed=read["closed"], problems=read["problems"], me=read.get("me") or "", **out)
    return out


def check(config):
    """What can be read right now: {"ok", "installed", "signed_in", "me", "can": {聊天, 听记, 日程}, "error"}."""
    cli = binary(config)
    if not cli:
        return {"ok": False, "installed": False, "error": "这台电脑上没有装钉钉命令行。"}
    st = status(cli)
    if not st["signed_in"]:
        return {"ok": False, "installed": True, "signed_in": False,
                "error": "钉钉还没登录。" if st["signed_in"] is False else "钉钉命令行没有回应。"}
    from ..timeutil import TZ
    now = datetime.now(TZ).replace(microsecond=0)
    probes = {"聊天": ["chat", "+unread-chats"],
              "听记": ["minutes", "list", "all", "--max", "1"],
              "日程": ["calendar", "event", "list", "--start", now.isoformat(), "--end", (now + timedelta(days=1)).isoformat(), "--limit", "1"]}
    can = {}
    for name, args in probes.items():
        try:
            call(cli, *args, timeout=60)
            can[name] = True
        except MatrixError as exc:
            can[name] = False if getattr(exc, "code", "") == "closed" else str(exc)[:80]
    ok = any(v is True for v in can.values())
    return {"ok": ok, "installed": True, "signed_in": True, "me": st["me"], "can": can,
            **({} if ok else {"error": "钉钉登录了，但聊天、听记、日程都读不了：可能要管理员在开发者后台开通「CLI 访问」。"})}

"""企业微信 → 会议、日程（和企业开放了的话，群聊）。Pure code, no model.

Read through the `wecom-cli` command (npm: @wecom/cli), signed in once by scanning a QR code with 企业微信. What
it can read depends on what the company opened; on many the chat records are closed (errcode 853006). Each part is
tried on its own, so what is open is used and what is closed is said once:

    会议    meetings the owner created or attended that ended in the last days, with the words said in them
            (「会议转写原文」), go to the same meeting queue as Feishu's: the AI picks the owner's todos out of them
    日程    appointments and booked meetings of the next two weeks show in 日程
    群聊    when open: the group chats of the last days, only lines that @ or name the owner

    collect(config, state, now)   talks to the command (slow, no lock, no writes)
    store(config, root, state, now, read)   files it (quick, under the lock)
    check(config)                 what can be read right now, for the settings page
"""
from datetime import datetime, timedelta
import json
import re
import subprocess

from ..models import MatrixError
from . import outside

SOURCE = "wecom"
CLOSED = "853006"           # 「this tool is not available for your corporation」
NOT_OPEN = "你们公司的企业微信没开放这项"
AGENDA_DAYS = 14
CHAT_DAYS = 2               # the command reads at most 7 days back; a first read takes the last two
CHATS_PER_ROUND = 6
TRANSCRIPT_PAGES = 20


def binary(config):
    return outside.find(config, "wecom_binary", "wecom-cli")


def _fmt(at):
    return at.strftime("%Y-%m-%d %H:%M:%S")


def call(cli, *args, body=None, timeout=60):
    """One `wecom-cli` call. The answer without the command's notices; MatrixError with what went wrong
    (「没开放」 for a part the company closed)."""
    argv = [cli, *args] + (["--json", json.dumps(body, ensure_ascii=False)] if body is not None else [])
    data = outside.run(argv, timeout=timeout, what="企业微信命令行")
    if not isinstance(data, dict):
        raise MatrixError("企业微信命令行返回的不是预期的格式。")
    code = str(data.get("errcode", 0))
    if code not in ("0", "None"):
        err = MatrixError(NOT_OPEN if code == CLOSED else f"企业微信返回错误 {code}：{str(data.get('errmsg') or '')[:80]}")
        err.code = "closed" if code == CLOSED else code
        raise err
    result = data.get("results_json")
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            result = None
    if isinstance(result, dict):
        data = result
    return {k: v for k, v in data.items() if k not in ("security_notice", "extra_identity_context", "errcode", "errmsg")}


def who(cli):
    """The name of the person who signed the command in (「授权真人用户身份：名字：…」), or ""."""
    try:
        data = outside.run([cli, "meeting", "list", "--json", "{\"limit\": 1}"], timeout=40, what="企业微信命令行")
    except MatrixError:
        return ""
    text = str((data or {}).get("extra_identity_context") or "") if isinstance(data, dict) else ""
    found = re.search(r"授权真人用户身份[：:]\s*\n?\s*名字[：:]\s*(\S+)", text)
    return found.group(1).strip() if found else ""


def signed_in(cli):
    """True / False, or None when the command could not say."""
    try:
        done = subprocess.run([cli, "auth", "show", "--status"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30, creationflags=outside.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    said = (done.stdout or "").strip().lower()
    return True if said.startswith("authorized") else False if "unauthorized" in said else None


# ---- reading ------------------------------------------------------------------------------------------------

def _meetings(cli, start, end):
    """Meetings starting between start and end: created and attended, each once."""
    seen, out, cursor = set(), [], ""
    for _ in range(10):
        body = {"begin_time": _fmt(start), "end_time": _fmt(end), "limit": 100, **({"cursor": cursor} if cursor else {})}
        data = call(cli, "meeting", "list", body=body)
        for m in (data.get("created_meetings") or []) + (data.get("attended_meetings") or []):
            key = f"{m.get('meeting_id')}|{m.get('sub_meeting_id') or ''}"
            if m.get("meeting_id") and key not in seen:
                seen.add(key)
                out.append(m)
        cursor = data.get("next_cursor") or ""
        if not data.get("has_more") or not cursor:
            break
    return out


def _words(original):
    """The transcript text of one page: plain text as it is; a list of paragraphs as 「说话人：话」 lines."""
    if not original:
        return ""
    try:
        data = json.loads(original)
    except (TypeError, ValueError):
        return str(original)
    rows = data if isinstance(data, list) else (data.get("paragraphs") or data.get("sentences") or data.get("list") or []) if isinstance(data, dict) else []
    lines = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        said = r.get("text") or r.get("content") or r.get("sentence") or ""
        if said:
            speaker = r.get("speaker_name") or r.get("speaker") or r.get("user_name") or r.get("name") or ""
            lines.append(f"{speaker}：{said}" if speaker else str(said))
    return "\n".join(lines) if lines else str(original)


def transcript(cli, meeting):
    """Everything said in one meeting (every recording, every page), or "" when there is none (yet)."""
    parts = []
    for index in range(5):
        cursor, text = "", []
        for _ in range(TRANSCRIPT_PAGES):
            body = {"meeting_id": meeting["meeting_id"], "media_index": index, "limit": 500,
                    **({"sub_meeting_id": meeting["sub_meeting_id"]} if meeting.get("sub_meeting_id") else {}),
                    **({"cursor": cursor} if cursor else {})}
            try:
                data = call(cli, "meeting", "original", "get", body=body, timeout=90)
            except MatrixError:
                data = {}
            text.append(_words(data.get("original_data")))
            cursor = data.get("next_cursor") or ""
            if not data.get("has_more") or not cursor:
                break
        got = "\n".join(t for t in text if t).strip()
        if not got:
            break
        parts.append(got)
    return "\n\n".join(parts).strip()


def _when(text):
    try:
        return datetime.strptime(str(text)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _agenda(cli, now):
    """Appointments and booked meetings of the next two weeks, as Feishu's agenda keeps them."""
    end = now + timedelta(days=AGENDA_DAYS)
    events = []
    try:
        for s in call(cli, "calendar", "schedules", "list", body={"begin_time": _fmt(now), "end_time": _fmt(end)}).get("schedule_list") or []:
            if s.get("begin_time") and s.get("end_time"):
                events.append({"event_id": "wecom-s-" + str(s.get("schedule_id") or s.get("begin_time")), "summary": s.get("subject") or "企业微信日程",
                               "start_time": _iso(s["begin_time"], now), "end_time": _iso(s["end_time"], now)})
    except MatrixError:
        pass
    try:
        for m in _meetings(cli, now, end):
            if m.get("begin_time") and m.get("end_time"):
                events.append({"event_id": "wecom-m-" + str(m["meeting_id"]) + str(m.get("sub_meeting_id") or ""),
                               "summary": m.get("subject") or "企业微信会议",
                               "start_time": _iso(m["begin_time"], now), "end_time": _iso(m["end_time"], now)})
    except MatrixError:
        pass
    return events


def _iso(text, now):
    at = _when(text)
    return at.replace(tzinfo=now.tzinfo).isoformat() if at else str(text)


def _chats(cli, since, now, me):
    """The group chats with new lines since then (only groups can be listed), each with its lines."""
    data = call(cli, "chat", "groups", "list", body={"begin_time": _fmt(since), "end_time": _fmt(now)})
    chats = []
    for c in (data.get("chats") or [])[:CHATS_PER_ROUND]:
        cid = c.get("chat_id")
        if not cid:
            continue
        try:
            got = call(cli, "chat", "messages", "list", body={"chat_id": cid, "begin_time": _fmt(since), "end_time": _fmt(now)})
        except MatrixError:
            continue
        lines = []
        for m in got.get("messages") or []:
            text = ((m.get("text") or {}).get("content") if isinstance(m.get("text"), dict) else m.get("text")) or ""
            if m.get("msg_type") not in (None, "text", "mixed") or not text:
                continue
            sender = str(m.get("user_name") or "")
            lines.append({"id": str(m.get("send_time")) + sender, "at": str(m.get("send_time") or "")[:16], "sender": sender,
                          "reply_source": {"identity_known": bool(me), "sender_id": m.get("userid"), "direct_user": m.get("userid"),
                                           "route": {"kind": "wecom", "chat_id": cid, "group": True}},
                          "text": text, "mine": bool(me) and sender == me})
        chats.append({"id": cid, "name": c.get("chat_name") or c.get("name") or "群聊", "group": True, "lines": lines})
    return chats


def collect(config, state, now, *, days=outside.MEETING_DAYS):
    """What there is to read: the finished meetings not seen yet with their words, the agenda, and (when open)
    the chats. Slow; no lock; no writes. MatrixError when the command cannot be used at all."""
    cli = binary(config)
    if not cli:
        raise MatrixError("这台电脑上没有装企业微信命令行（wecom-cli）。")
    if signed_in(cli) is False:
        raise MatrixError("企业微信还没登录：在设置里点「连接企业微信」扫一下码。")
    naive = now.replace(tzinfo=None)
    read = {"meetings": [], "waiting": [], "agenda": _agenda(cli, naive), "chats": [], "closed": [], "me": state.get("wecom:me") or ""}
    if not read["me"]:
        read["me"] = who(cli)
    try:
        for m in _meetings(cli, naive - timedelta(days=days), naive):
            end = _when(m.get("end_time"))
            key = f"{m['meeting_id']}|{m.get('sub_meeting_id') or ''}"
            if not end or end > naive or outside.known_meeting(state, outside.meeting_id(SOURCE, key)) or outside.gave_up(state, SOURCE, key, now):
                continue
            text = transcript(cli, m)
            (read["meetings"] if text else read["waiting"]).append({**m, "key": key, "text": text})
    except MatrixError as exc:
        if getattr(exc, "code", "") != "closed":
            raise
        read["closed"].append("会议")
    since = max(now - timedelta(days=CHAT_DAYS), datetime.fromisoformat(state.get("wecom:chats-upto") or (now - timedelta(days=CHAT_DAYS)).isoformat()))
    try:
        read["chats"] = _chats(cli, since.replace(tzinfo=None), naive, read["me"])
        read["chats_upto"] = now.isoformat()
    except MatrixError as exc:
        if getattr(exc, "code", "") != "closed":
            raise
        read["closed"].append("聊天")
    return read


def store(config, root, state, now, read):
    """File what collect() read. Quick; call under the project lock."""
    added = []
    for m in read["meetings"]:
        start, end = _iso(m.get("begin_time"), now), _iso(m.get("end_time"), now)
        attendees = [a.get("name") or a.get("display_name") for a in m.get("attendees") or [] if isinstance(a, dict)]
        meta = {"topic": m.get("subject") or "企业微信会议", "start_time": start, "end_time": end, "source_url": "",
                "creator": m.get("creator_name") or "", "attendees": [a for a in attendees if a][:40]}
        mid = outside.put_meeting(root, state, SOURCE, m["key"], meta, m["text"], now)
        outside.done_waiting(state, SOURCE, m["key"])
        if mid:
            added.append(meta["topic"])
    for m in read["waiting"]:
        outside.wait_for(state, SOURCE, m["key"], now)
    outside.put_agenda(state, SOURCE, read["agenda"], now)
    if read.get("me"):
        state.set("wecom:me", read["me"])
    chat = {"scanned": 0, "candidates": 0}
    if read["chats"]:
        chat = outside.file_lines(config, root, state, now, SOURCE, read["chats"], me=[read["me"]] if read.get("me") else [])
    if read.get("chats_upto"):
        state.set("wecom:chats-upto", read["chats_upto"])
    if added:
        from .. import activity
        activity.log(root, "detect", f"企业微信会议：{'、'.join(added[:3])}" + (f" 等 {len(added)} 场" if len(added) > 3 else "") + "，很快提取里面给你的事")
    out = {"meetings": len(added), "waiting": len(read["waiting"]), "agenda": len(read["agenda"]), **chat}
    outside.set_status(state, SOURCE, now, ok=True, closed=read["closed"], me=read.get("me") or "", **out)
    return out


def check(config):
    """What can be read right now: {"ok", "installed", "signed_in", "me", "can": {会议, 日程, 聊天, …}, "error"}."""
    cli = binary(config)
    if not cli:
        return {"ok": False, "installed": False, "error": "这台电脑上没有装企业微信命令行。"}
    signed = signed_in(cli)
    if not signed:
        return {"ok": False, "installed": True, "signed_in": False,
                "error": "企业微信还没登录。" if signed is False else "企业微信命令行没有回应。"}
    now = datetime.now().replace(microsecond=0)
    probes = {"会议": ("meeting", "list", {"begin_time": _fmt(now - timedelta(days=7)), "end_time": _fmt(now), "limit": 1}),
              "日程": ("calendar", "schedules", "list", {"begin_time": _fmt(now), "end_time": _fmt(now + timedelta(days=7))}),
              "聊天": ("chat", "groups", "list", {"begin_time": _fmt(now - timedelta(days=1)), "end_time": _fmt(now)})}
    can = {}
    for name, (*args, body) in probes.items():
        try:
            call(cli, *args, body=body, timeout=40)
            can[name] = True
        except MatrixError as exc:
            can[name] = False if getattr(exc, "code", "") == "closed" else str(exc)[:80]
    ok = any(v is True for v in can.values())
    return {"ok": ok, "installed": True, "signed_in": True, "me": who(cli), "can": can,
            **({} if ok else {"error": "企业微信能登录，但会议、日程都读不了。"})}

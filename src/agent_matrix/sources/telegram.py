"""电报（Telegram）：用本人自己建的机器人（@BotFather 给的 token）只读地收消息，和微信、企业微信走同一条路。

What a bot is given (Telegram's own rules, nothing scraped):
  - groups the bot was added to (with privacy mode on, only lines that @ the bot or reply to it; turn it off in
    @BotFather → /setprivacy, or make the bot an admin, to get every line)
  - what people write to the bot itself
  - with Telegram Business (Premium), the owner can connect the bot to their own account
    (设置 → Telegram Business → 聊天机器人): then the owner's own private chats come in as business_message,
    both sides of them. This is the only official way to read one's personal Telegram chats.

    collect(config, state, now)        new updates since the last offset (getUpdates); slow-ish, no lock, no writes
    store(config, root, state, now, read)   lines into chat_candidates through outside.file_lines; quick, under the lock
    check(config)                      can the token be used: the bot's name, privacy mode, a webhook in the way

Pure code, no model. Read only: nothing is ever sent. Goes through the system proxy (urllib reads it).
"""
from datetime import datetime, timedelta
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..models import MatrixError
from . import outside

SOURCE = "telegram"
API = "https://api.telegram.org"
OFFSET, ME = "telegram:offset", "telegram:me"
OLDEST = timedelta(days=2)   # lines older than this are not dug up (a bot that sat unread for long)
KINDS = ("message", "edited_message", "channel_post", "business_message", "business_connection")


def token(config):
    return str(getattr(config, "telegram_token", "") or "").strip()


def _call(tok, method, params=None, *, timeout=30):
    """One Bot API call, its result. Errors say what Telegram said, never the token."""
    url = f"{API}/bot{tok}/{method}"
    data = urlencode({k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in (params or {}).items()}).encode()
    try:
        with urlopen(Request(url, data=data), timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except (ValueError, OSError):
            body = {"description": f"HTTP {exc.code}"}
        raise MatrixError(_say(exc.code, str(body.get("description") or ""))) from None
    except (URLError, OSError, TimeoutError) as exc:
        raise MatrixError(f"连不上电报（{type(getattr(exc, 'reason', exc)).__name__}）：国内要开代理，并让这台电脑的系统代理生效。") from None
    except ValueError:
        raise MatrixError("电报返回的不是正常结果。") from None
    if not body.get("ok"):
        raise MatrixError(_say(body.get("error_code"), str(body.get("description") or "")))
    return body.get("result")


def _say(code, text):
    low = text.lower()
    if code == 401 or "unauthorized" in low:
        return "机器人 token 不对或已作废：到 @BotFather 用 /token 重新拿一个。"
    if code == 409 or "webhook" in low:
        return "这个机器人设了 webhook，收不了消息：到 @BotFather 换一个机器人，或先把 webhook 删掉（deleteWebhook）。"
    if code == 429:
        return "电报说请求太频繁，下一轮再读。"
    return f"电报返回错误：{text[:120] or code}"


def _name(user):
    if not isinstance(user, dict):
        return ""
    full = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
    return full or (f"@{user['username']}" if user.get("username") else "") or str(user.get("title") or "")


def _line(msg, owner_id, bot, now):
    """One message as file_lines wants it; None when there is no text."""
    text = str(msg.get("text") or msg.get("caption") or "").strip()
    if not text:
        return None
    sender = msg.get("from") or msg.get("sender_chat") or {}
    mine = bool(owner_id) and str(sender.get("id") or "") == str(owner_id)
    ents = msg.get("entities") or msg.get("caption_entities") or []
    at_me = any(e.get("type") == "text_mention" and str((e.get("user") or {}).get("id") or "") == str(owner_id) for e in ents)
    if bot.get("username") and f"@{bot['username']}".lower() in text.lower():
        at_me = True   # @ the bot in a group = asking the owner's assistant, i.e. the owner
    sent = datetime.fromtimestamp(int(msg.get("date") or 0), now.tzinfo)
    if now - sent > OLDEST:
        return None
    when = sent.strftime("%Y-%m-%d %H:%M")
    return {"id": f"{(msg.get('chat') or {}).get('id')}:{msg.get('message_id')}", "at": when,
            "reply_source": {"identity_known": bool(owner_id), "sender_id": str(sender.get("id") or ""),
                             "route": {"kind": "telegram", "chat_id": (msg.get("chat") or {}).get("id"),
                                       "message_id": msg.get("message_id"), "business": msg.get("business_connection_id")}},
            "sender": _name(sender) or "对方", "text": text, "mine": mine, "at_me": at_me}


def collect(config, state, now):
    """What is new since the last offset: {"chats", "offset", "owner"}. MatrixError when the bot cannot be used."""
    tok = token(config)
    if not tok:
        raise MatrixError("还没填电报机器人的 token。")
    bot = state.get(ME) or {}
    if not bot:
        bot = _call(tok, "getMe") or {}
    offset = state.get(OFFSET)
    params = {"timeout": 0, "limit": 100, "allowed_updates": list(KINDS)}
    if offset is not None:
        params["offset"] = int(offset)
    updates, first = _call(tok, "getUpdates", params) or [], offset is None
    owner = str(getattr(config, "telegram_owner_id", "") or state.get("telegram:owner") or "")
    chats, last = {}, offset
    for u in updates:
        last = int(u["update_id"]) + 1
        conn = u.get("business_connection")
        if conn:   # the owner connected the bot to their account: they are its user
            owner = str((conn.get("user") or {}).get("id") or owner)
            continue
        msg = next((u[k] for k in KINDS if k != "business_connection" and isinstance(u.get(k), dict)), None)
        if not msg or first:
            continue   # the first read only takes the place: old updates are not dug up
        chat = msg.get("chat") or {}
        line = _line(msg, owner, bot, now)
        if not line:
            continue
        group = chat.get("type") in ("group", "supergroup", "channel")
        cid = f"tg:{chat.get('id')}"
        entry = chats.setdefault(cid, {"id": cid, "name": _name(chat) or "会话", "group": group, "lines": []})
        entry["lines"].append(line)
    return {"chats": list(chats.values()), "offset": last, "owner": owner, "bot": bot, "count": len(updates)}


def store(config, root, state, now, read):
    out = outside.file_lines(config, root, state, now, SOURCE, read["chats"], me=[])
    if read.get("offset") is not None:
        state.set(OFFSET, read["offset"])
    if read.get("owner"):
        state.set("telegram:owner", read["owner"])
    if read.get("bot"):
        state.set(ME, {k: read["bot"].get(k) for k in ("id", "username", "first_name", "can_read_all_group_messages")})
    outside.set_status(state, SOURCE, now, ok=True, bot=(read.get("bot") or {}).get("username") or "",
                       owner=bool(read.get("owner")))
    return {"updates": read.get("count", 0), **out}


def check(config):
    """Can this token be used: {"ok", "bot", "privacy", "error"?}."""
    tok = token(config)
    if not tok:
        return {"ok": False, "error": "还没填电报机器人的 token。"}
    try:
        me = _call(tok, "getMe", timeout=30) or {}
        hook = _call(tok, "getWebhookInfo", timeout=30) or {}
    except MatrixError as exc:
        return {"ok": False, "error": str(exc)}
    if hook.get("url"):
        return {"ok": False, "bot": me.get("username"), "error": _say(409, "webhook")}
    out = {"ok": True, "bot": me.get("username") or "", "privacy": not me.get("can_read_all_group_messages")}
    if out["privacy"]:
        out["note"] = "群里只收到 @机器人 的话：到 @BotFather 发 /setprivacy 选 Disable，或把机器人设成群管理员，才能看到所有消息。"
    return out

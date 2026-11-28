"""Discord：用本人自己建的机器人（开发者后台给的 Bot Token）只读地读它加入的服务器文字频道，和其它聊天走同一条路。

Discord's own rules: a bot reads only the servers it was invited to, and only the channels it may see; message text
needs the 「Message Content Intent」 switched on in the developer portal (Bot → Privileged Gateway Intents). Bots
cannot read anyone's private messages, so only server channels come in (all treated as groups: what @-s or names
the owner, or the owner's own promise).

    collect(config, state, now)        new messages per channel since the last one read; slow, no lock, no writes
    store(config, root, state, now, read)   lines into chat_candidates (outside.file_lines); quick, under the lock
    check(config)                      can the token be used: the bot's name, servers, whether text can be read

Pure code, no model. Read only: nothing is ever sent. Goes through the system proxy (urllib reads it).
"""
from datetime import datetime, timedelta, timezone
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..models import MatrixError
from . import outside

SOURCE = "discord"
API = "https://discord.com/api/v10"
EPOCH_MS = 1420070400000          # Discord's ids count milliseconds from 2015-01-01
FIRST = timedelta(hours=24)       # a channel read for the first time: only the last day
MAX_CHANNELS = 60                 # per round, the channels with the newest messages first
TEXT_TYPES = {0, 5}               # text and announcement channels
CONTENT_INTENT = (1 << 18) | (1 << 19)   # application flags: message content (limited or full)
PLACE = "discord:place"


def token(config):
    return str(getattr(config, "discord_token", "") or "").strip()


def _get(tok, path, *, timeout=30):
    """One REST call. A rate limit waits once as Discord says; errors never carry the token."""
    for attempt in (0, 1):
        req = Request(API + path, headers={"Authorization": f"Bot {tok}", "User-Agent": "DiscordBot (superlist, 1.0)"})
        try:
            with urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 429 and attempt == 0:
                try:
                    wait = float(json.loads(exc.read().decode("utf-8")).get("retry_after") or 1)
                except (ValueError, OSError):
                    wait = 1.0
                time.sleep(min(wait, 10))
                continue
            raise MatrixError(_say(exc.code)) from None
        except (URLError, OSError, TimeoutError) as exc:
            raise MatrixError(f"连不上 Discord（{type(getattr(exc, 'reason', exc)).__name__}）：国内要开代理，并让这台电脑的系统代理生效。") from None
        except ValueError:
            raise MatrixError("Discord 返回的不是正常结果。") from None
    raise MatrixError(_say(429))


def _say(code):
    return {401: "Bot Token 不对或已作废：到 Discord 开发者后台 → Bot → Reset Token 重新拿一个。",
            403: "机器人没有权限看这个频道。",
            429: "Discord 说请求太频繁，下一轮再读。"}.get(code, f"Discord 返回错误（HTTP {code}）。")


def snowflake_at(sid):
    return datetime.fromtimestamp(((int(sid) >> 22) + EPOCH_MS) / 1000, timezone.utc)


def snowflake_for(when):
    return str(int(when.timestamp() * 1000 - EPOCH_MS) << 22)


def _line(msg, owner_id, now):
    text = str(msg.get("content") or "").strip()
    if not text or msg.get("type") not in (0, 19):   # ordinary messages and replies; joins, pins… are not talk
        return None
    author = msg.get("author") or {}
    if author.get("bot") and str(author.get("id") or "") != str(owner_id):
        return None
    mine = bool(owner_id) and str(author.get("id") or "") == str(owner_id)
    at_me = bool(owner_id) and any(str(m.get("id") or "") == str(owner_id) for m in msg.get("mentions") or [])
    sent = snowflake_at(msg["id"]).astimezone(now.tzinfo)
    name = (msg.get("member") or {}).get("nick") or author.get("global_name") or author.get("username") or "对方"
    return {"id": str(msg["id"]), "at": sent.strftime("%Y-%m-%d %H:%M"), "sender": name, "text": text,
            "mine": mine, "at_me": at_me}


def collect(config, state, now):
    """{"chats", "places"}: what is new in every text channel the bot can see. MatrixError when it cannot be used."""
    tok = token(config)
    if not tok:
        raise MatrixError("还没填 Discord 机器人的 Bot Token。")
    owner = str(getattr(config, "discord_owner_id", "") or "")
    places = dict(state.get(PLACE) or {})
    channels = []
    for guild in _get(tok, "/users/@me/guilds?limit=200") or []:
        for ch in _get(tok, f"/guilds/{guild['id']}/channels") or []:
            if ch.get("type") in TEXT_TYPES and ch.get("last_message_id"):
                channels.append((guild, ch))
    # only channels with something after the last read, newest first
    changed = [(g, c) for g, c in channels if int(c["last_message_id"]) > int(places.get(c["id"]) or 0)]
    changed.sort(key=lambda gc: -int(gc[1]["last_message_id"]))
    chats, problems = [], {}
    for guild, ch in changed[:MAX_CHANNELS]:
        after = places.get(ch["id"]) or snowflake_for(now - FIRST)
        try:
            got = _get(tok, f"/channels/{ch['id']}/messages?after={after}&limit=100") or []
        except MatrixError as exc:
            problems[ch["id"]] = str(exc)
            places[ch["id"]] = ch["last_message_id"]   # a channel it may not read is not asked again for the same messages
            continue
        got.sort(key=lambda m: int(m["id"]))
        lines = [ln for ln in (_line(m, owner, now) for m in got) if ln]
        if got:
            places[ch["id"]] = got[-1]["id"]
        if lines:
            chats.append({"id": f"dc:{ch['id']}", "name": f"{guild.get('name') or '服务器'} #{ch.get('name') or ''}",
                          "group": True, "lines": lines})
    return {"chats": chats, "places": places, "channels": len(channels), "problems": problems}


def store(config, root, state, now, read):
    out = outside.file_lines(config, root, state, now, SOURCE, read["chats"], me=[])
    state.set(PLACE, read["places"])
    outside.set_status(state, SOURCE, now, ok=True, channels=read.get("channels", 0),
                       **({"note": f"{len(read['problems'])} 个频道没有权限看"} if read.get("problems") else {}))
    return {"channels": read.get("channels", 0), **out}


def check(config):
    """Can this token be used: {"ok", "bot", "servers", "content", "error"?}."""
    tok = token(config)
    if not tok:
        return {"ok": False, "error": "还没填 Discord 机器人的 Bot Token。"}
    try:
        me = _get(tok, "/users/@me", timeout=30) or {}
        guilds = _get(tok, "/users/@me/guilds?limit=200", timeout=30) or []
        app = _get(tok, "/applications/@me", timeout=30) or {}
    except MatrixError as exc:
        return {"ok": False, "error": str(exc)}
    content = bool(int(app.get("flags") or 0) & CONTENT_INTENT)
    out = {"ok": content, "bot": me.get("username") or "", "servers": len(guilds), "content": content}
    if not content:
        out["error"] = "读不到消息内容：到 Discord 开发者后台 → Bot → Privileged Gateway Intents，打开「Message Content Intent」。"
    elif not guilds:
        out["note"] = "机器人还没加入任何服务器：在开发者后台 → OAuth2 生成邀请链接（勾 bot 和「Read Message History」），把它拉进服务器。"
    return out

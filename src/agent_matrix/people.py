"""Where each item came from and who it is about, for the page: 「新进来」 groups new items by the meeting, chat or
task list they came from, and 「事项 → 按人」 lists them by person, clients apart from colleagues.

    origin(...)   {"kind": "会议"/"聊天"/"飞书任务"/…, "group": the meeting topic or chat name, "person": the other
                  person or None, "client": a guess, "friend": a guess, "at": when it was said}
    set_kind      the owner says a person (or a group) is a client, a colleague or a friend; that wins over the guess

A WeChat contact may default to friend. Mail domains and external chat membership are source evidence,
not customer or private-life classification. Customer roles require an explicit saved tag.
"""
from pathlib import Path
import json
import re

from . import db as database

WORK_CHATS = ("企业微信 · ", "钉钉 · ", "邮箱 · ")   # chats read through a command, named so; work, not WeChat
QUOTE = re.compile(r"^\[(?P<chat>.*?)\s+(?P<at>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?\S*)\s+(?P<who>[^\]]*)\]")
KINDS = ("客户", "同事", "好友")
SETTING = "people:kind"
ALIASES = "people:aliases"


PUBLIC_MAIL = {"gmail.com", "googlemail.com", "qq.com", "foxmail.com", "vip.qq.com", "163.com", "126.com", "yeah.net", "vip.163.com",
               "vip.126.com", "188.com", "icloud.com", "me.com", "mac.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
               "outlook.cn", "live.cn", "yahoo.com", "aol.com", "proton.me", "protonmail.com", "sina.com", "sohu.com", "aliyun.com",
               "139.com", "189.cn", "yandex.com", "mail.ru", "gmx.com"}   # personal mailboxes: whoever is mailed from one is outside


def mail_external(chat_id):
    """A mail conversation (chat id 「my address|their address」) with someone outside the owner's company."""
    me, _, peer = str(chat_id or "").partition("|")
    if "@" not in me:
        return True
    mine = me.rsplit("@", 1)[1].strip().lower()
    if mine in PUBLIC_MAIL:
        return True
    return "@" not in peer or peer.rsplit("@", 1)[1].strip().lower() != mine   # a name only (older mail): outside


def _one(value):
    return (value[0] if value else "") if isinstance(value, list) else (value or "")


def source_message_id(row):
    key = str(row.get("去重键") or "")
    return key[5:].rpartition(":")[0] if key.startswith("chat:") else ""


def known(root, rows=()):
    """What the page needs from the local records, read once per page load: meeting topics by meeting id, and what
    小清 learned about each chat (its name, p2p or group, external) by chat id."""
    meetings, chats, external = {}, {}, set()
    try:
        db = database.read(Path(root) / "state/state.db")
    except Exception:
        return meetings, chats
    try:
        for mid, meta in db.execute("SELECT meeting_id, metadata FROM meeting_queue"):
            try:
                m = json.loads(meta or "{}")
            except ValueError:
                continue
            topic = re.sub(r"^\d{1,2}-\d{1,2}\s*\|\s*", "", str(m.get("topic") or "")).strip()   # "11-25 | 周会" → "周会"
            meetings[str(mid)] = {"topic": topic, "at": str(m.get("start_time") or "")[:16]}
        for cid, name, mode in db.execute("SELECT chat_id, chat_name, chat_mode FROM chat_candidates GROUP BY chat_id"):
            chats[cid] = {"name": name or "", "mode": mode or ""}
            if str(name or "").startswith(WORK_CHATS):   # no link to find them by: by their name
                chats["name:" + name] = chats[cid]
        ids = list({mid for row in rows if (mid := source_message_id(row))})
        for start in range(0, len(ids), 400):
            chunk = ids[start:start + 400]
            query = ("SELECT message_id,chat_id,chat_name,chat_mode,kind,sender_name,context FROM chat_candidates "
                     "WHERE message_id IN (" + ",".join("?" for _ in chunk) + ")")
            for mid, cid, name, mode, kind, who, context in db.execute(query, chunk):
                unknown = mid.startswith("wechat:") and "微信未标发送人" in str(context)
                sender = "发送人未确定" if unknown else ("我" if kind == "我说的" else who or "发送人未确定")
                chats["message:" + mid] = {"id": cid, "name": name, "mode": mode, "sender": sender,
                                            "mine": kind == "我说的" and not unknown}
        row = db.execute("SELECT value FROM kv WHERE key='chats:external'").fetchone()
        external = set(json.loads(row[0])) if row else set()
    except Exception:
        pass
    finally:
        db.close()
    for cid in external:
        chats.setdefault(cid, {"name": "", "mode": ""})["external"] = True
    return meetings, chats


def _param(url, key):
    m = re.search(rf"[?&]{key}=([^&#\s]+)", str(url or ""))
    return m.group(1) if m else ""


def origin(row, url, meetings, chats, self_names, tags=None, aliases=None):
    """Where one item came from (row: the item record, url: its source link already cleaned)."""
    kind = _one(row.get("来源")) or "手动"
    tags = tags or {}
    out = {"kind": kind, "group": kind, "person": None, "client": False, "at": str(row.get("创建时间") or "")[:16].replace("T", " ")}
    if kind == "会议":
        made = re.match(r"meeting:([^:]+):", str(row.get("去重键") or ""))   # 企业微信 / 钉钉 meetings have no Feishu link
        m = meetings.get(_param(url, "meetingId")) or (meetings.get(made.group(1)) if made else None) or {}
        if m.get("topic"):
            out.update(group=m["topic"], at=m.get("at") or out["at"])
    elif kind == "聊天":
        q = QUOTE.match(str(row.get("原话引用") or ""))
        mid = source_message_id(row)
        chat = chats.get("message:" + mid) or chats.get(_param(url, "openChatId")) or {}
        name = chat.get("name") or (q.group("chat") if q else "") or ""
        chat = chat or chats.get("name:" + name) or {}
        who = chat.get("sender") or (q.group("who").strip() if q else "")
        channel = mid.partition(":")[0]
        if channel not in ("wechat", "wecom", "dingtalk", "mail", "telegram"):
            if _param(url, "openChatId") or mid.startswith("om_"):
                channel = "feishu"
            elif "slack.com/" in str(url or mid):
                channel = "slack"
            else:
                channel = {"企业微信": "wecom", "钉钉": "dingtalk", "邮箱": "mail", "电报": "telegram",
                           "Slack": "slack", "微信": "wechat"}.get(name.partition(" · ")[0], "")
        peer = name.split(" · ", 1)[-1]
        mine = chat.get("mine", who in self_names)
        p2p = chat.get("mode") == "p2p" or (not chat.get("mode") and peer == who and bool(who))
        sender = "我" if mine else who or "发送人未确定"
        recipient = (peer if mine else "我") if p2p and sender != "发送人未确定" else None
        person = peer if p2p else (None if mine or sender == "发送人未确定" else who)
        out.update(group=name or "聊天", person=person or None, sender=sender, recipient=recipient, channel=channel,
                   client=False, friend=channel == "wechat" or (not channel and not url),
                   at=(q.group("at")[:16].replace("T", " ") if q else out["at"]))
    if aliases and out["person"]:
        out["person"] = canonical(out["person"], aliases)
    for key in (out["person"], out["group"]):   # the owner's word beats the guess
        if key and tags.get(key) in KINDS:
            out["client"], out["friend"] = tags[key] == "客户", tags[key] == "好友"
            break
    return out


def aliases(root):
    """{alias_name: canonical_name}: user-confirmed role merges (reversible via unmerge_person)."""
    from .thread import setting
    value = setting(Path(root), ALIASES, {}) or {}
    return {str(k): str(v) for k, v in value.items() if k and v and k != v} if isinstance(value, dict) else {}


def canonical(name, alias_map):
    """Resolve `name` through `alias_map`, guarding against cycles."""
    cur = " ".join(str(name or "").split())[:60]
    if not cur or not alias_map:
        return cur
    seen = set()
    while cur in alias_map and cur not in seen:
        seen.add(cur)
        cur = str(alias_map[cur]).strip()
    return cur


def _audit_log(root, title, detail):
    """Leave a permanent audit trace in activity.db, inbox system messages, and logs/listen.log."""
    from datetime import datetime
    from . import activity, inbox
    from .timeutil import TZ
    now = datetime.now(TZ)
    activity.log(root, "person", title, detail=detail)
    try:
        inbox.add(root, f"person:{now.isoformat(timespec='microseconds')}", f"{title}\n{detail}", kind="system")
    except Exception:
        pass
    try:
        log_path = Path(root) / "logs/listen.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{now:%m-%d %H:%M:%S} person {title} — {detail}\n")
    except OSError:
        pass


def merge_person(root, alias, target):
    """Merge `alias` into `target` (non-destructive & reversible), logging the operation."""
    from .thread import set_setting
    alias = " ".join(str(alias or "").split())[:60]
    target = " ".join(str(target or "").split())[:60]
    if not alias or not target:
        raise ValueError("请选择要合并的两个联系人。")
    cur = aliases(root)
    target = canonical(target, cur)
    if alias == target:
        raise ValueError("不能将同一个联系人合并到自己。")
    # Flatten any existing aliases that pointed to `alias` so they now point to `target`
    for k, v in list(cur.items()):
        if v == alias:
            cur[k] = target
    cur[alias] = target
    cur.pop(target, None)
    set_setting(Path(root), ALIASES, cur)
    _audit_log(root, f"角色合并：「{alias}」→「{target}」",
               f"已将「{alias}」的聊天、事项与渠道来源合并至「{target}」，可随时在「{target}」的联系人详情中拆分恢复。")
    return cur, target


def unmerge_person(root, alias):
    """Split a previously merged `alias` back into an independent contact, logging the operation."""
    from .thread import set_setting
    alias = " ".join(str(alias or "").split())[:60]
    cur = aliases(root)
    if alias not in cur:
        raise ValueError(f"「{alias}」当前未合并到其他联系人。")
    old_target = cur.pop(alias)
    set_setting(Path(root), ALIASES, cur)
    _audit_log(root, f"角色拆分：「{alias}」已从「{old_target}」独立分开",
               f"「{alias}」已恢复为独立联系人，原渠道记录与事项已自动分开展示。")
    return cur, old_target


def tags(root):
    from .thread import setting
    value = setting(Path(root), SETTING, {}) or {}
    return value if isinstance(value, dict) else {}


def set_kind(root, name, kind):
    """The owner says who this is: 客户, 同事 or 好友. Empty kind forgets it and the guess applies again."""
    from .thread import set_setting
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise ValueError("要写是谁。")
    if kind not in (*KINDS, ""):
        raise ValueError("只能标成客户、同事或好友。")
    value = tags(root)
    if kind:
        value[name] = kind
    else:
        value.pop(name, None)
    set_setting(Path(root), SETTING, value)
    return value

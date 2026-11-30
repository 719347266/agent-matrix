"""各来源最近读到了多少条消息、最后什么时候读的：新手引导里「读到了 N 条最近消息」的数据，只读、来自本机真实记录。

    snapshot(root, hours=24)   {"hours", "at", "sources": [{"kind", "name", "count", "latest_message_at", "last_read_at"}], "total"}

count 数的是这段时间里本机真的读进来的聊天消息（含被代码过滤掉的）；latest_message_at 是其中最新一条的发送时间；
last_read_at 是这个来源最近一次成功读取的时间。没读过就是 0 / null，绝不补数。会议、飞书任务、Jira 不在聊天消息里，只给最近读取时间。
"""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import re
import sqlite3

from . import db as database
from .timeutil import TZ

NAMES = {"feishu": "飞书", "wechat": "微信", "wecom": "企业微信", "dingtalk": "钉钉", "mail": "邮箱", "slack": "Slack",
         "telegram": "电报", "jira": "Jira"}
ORDER = list(NAMES)
LAST_READ_KEYS = {"feishu": "chats:last-poll", "wechat": "wechat:last-poll", "slack": "slack:last-poll", "jira": "jira:last-sync"}


def source_of(message_id):
    mid = str(message_id or "")
    head = mid.split(":", 1)[0]
    if head in ("wechat", "wecom", "dingtalk", "mail"):
        return head
    if "slack.com" in mid:
        return "slack"
    if mid.startswith("om_") or "feishu" in mid or "larksuite" in mid or mid.startswith("https://"):
        return "feishu"
    if re.fullmatch(r"-?\d+:\d+", mid):
        return "telegram"
    return "feishu" if mid.startswith("oc_") else "other"


def _when(value):
    """A sent_at as written by the different sources (ms digits, ISO, "YYYY-MM-DD HH:MM", "MM-DD HH:MM") → aware datetime."""
    v = str(value or "").strip()
    if not v:
        return None
    try:
        if v.isdigit():
            return datetime.fromtimestamp(int(v) / (1000 if len(v) > 10 else 1), TZ)
        if re.fullmatch(r"\d\d-\d\d \d\d:\d\d", v):
            return datetime.strptime(f"{datetime.now(TZ).year}-{v}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
        d = datetime.fromisoformat(v.replace("Z", "+00:00")[:32])
        return d if d.tzinfo else d.replace(tzinfo=TZ)
    except ValueError:
        return None


def _iso(d):
    return d.astimezone(TZ).isoformat(timespec="seconds") if d else None


def snapshot(root, hours=24, now=None):
    now = now or datetime.now(TZ)
    hours = max(1, min(168, int(hours or 24)))
    since = now - timedelta(hours=hours)
    root = Path(root)
    count, latest, last_read = {}, {}, {}
    path = root / "state/state.db"
    try:
        with closing(database.read(path)) as db:
            for mid, sent in db.execute("SELECT message_id, sent_at FROM chat_candidates"):
                at = _when(sent)
                if not at or at < since or at > now + timedelta(hours=1):
                    continue
                kind = source_of(mid)
                count[kind] = count.get(kind, 0) + 1
                if kind not in latest or at > latest[kind]:
                    latest[kind] = at
            import json
            for kind, key in LAST_READ_KEYS.items():
                row = db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
                if row:
                    last_read[kind] = _when(json.loads(row[0]))
            for kind in ("wecom", "dingtalk"):
                row = db.execute("SELECT value FROM kv WHERE key=?", (f"{kind}:status",)).fetchone()
                st = json.loads(row[0]) if row else {}
                if isinstance(st, dict) and st.get("ok", True) and st.get("at"):
                    last_read[kind] = _when(st["at"])
            row = db.execute("SELECT value FROM kv WHERE key='mail:status'").fetchone()
            ok = [_when(v.get("at")) for v in (json.loads(row[0]) if row else {}).values() if isinstance(v, dict) and v.get("ok")]
            if [x for x in ok if x]:
                last_read["mail"] = max(x for x in ok if x)
    except (sqlite3.Error, ValueError, OSError):
        pass
    rows = [{"kind": k, "name": NAMES[k], "count": count.get(k, 0), "latest_message_at": _iso(latest.get(k)),
             "last_read_at": _iso(last_read.get(k))} for k in ORDER if k in count or k in last_read]
    return {"hours": hours, "at": _iso(now), "sources": rows, "total": sum(r["count"] for r in rows)}

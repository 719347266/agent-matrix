"""Local activity log for the monitor: every message sent (or failed), every error, and
when each part last ran. Separate small SQLite file so it never contends with state.db.

Best effort by design: logging must never break the real work.
"""
from datetime import datetime, timedelta
import json
import re
from pathlib import Path

from . import db as database
from .timeutil import TZ


def _db(root):
    return database.open(root, "activity", timeout=5)


REPEAT_QUIET_MINUTES = 30


def log(root, kind, title, *, detail="", status="ok", ref=""):
    try:
        from .redact import user_text
        title, detail = user_text(title, fallback="出了点问题", root=root), user_text(detail, root=root)
        db = _db(root)
        with db:
            if kind == "error":   # the same failure again and again (every minute): one line, its time moved on
                since = (datetime.now(TZ) - timedelta(minutes=REPEAT_QUIET_MINUTES)).isoformat(timespec="seconds")
                same = db.execute("SELECT id FROM events WHERE kind='error' AND title=? AND detail=? AND status=? AND at>=? "
                                  "ORDER BY id DESC LIMIT 1", (str(title)[:120], str(detail)[:500], status, since)).fetchone()
                if same:
                    db.execute("UPDATE events SET at=? WHERE id=?", (datetime.now(TZ).isoformat(timespec="seconds"), same[0]))
                    db.close()
                    return
            db.execute("INSERT INTO events(at,kind,title,detail,status,ref) VALUES (?,?,?,?,?,?)",
                       (datetime.now(TZ).isoformat(timespec="seconds"), kind, str(title)[:120],
                        str(detail)[:500], status, str(ref)[:120]))
        db.close()
    except Exception:
        pass


def swallowed(root, where, exc):
    """Something optional failed and the caller carries on. Leave a trace instead of nothing: it shows in the
    activity log as kind "error", status "swallowed" (not "failed", so it raises no alert)."""
    log(root, "error", "已跳过的错误：" + where, detail=f"{type(exc).__name__}: {exc}", status="swallowed")


def resolve(root, ref):
    """A later success settles earlier failures of the same thing; they stop showing as problems."""
    try:
        db = _db(root)
        with db:
            db.execute("UPDATE events SET status='resolved' WHERE ref=? AND status='failed'", (ref,))
        db.close()
    except Exception:
        pass


def beat(root, component, summary=""):
    try:
        from .redact import user_text
        summary = user_text(summary, fallback="", root=root)
        db = _db(root)
        with db:
            db.execute("INSERT OR REPLACE INTO beats VALUES (?,?,?)",
                       (component, datetime.now(TZ).isoformat(timespec="seconds"), str(summary)[:200]))
        db.close()
    except Exception:
        pass


def preview(text_or_card):
    """A one-line description of what was sent."""
    if isinstance(text_or_card, dict):
        header = text_or_card.get("header", {}).get("title", {}).get("content")
        summary = text_or_card.get("config", {}).get("summary", {}).get("content")
        return header or summary or "卡片"
    first = next((line for line in str(text_or_card).splitlines() if line.strip()), "")
    return first.strip()


def recent(root, *, since=None, limit=200):
    db = _db(root)
    try:
        rows = db.execute("SELECT id,at,kind,title,detail,status,ref FROM events "
                          + ("WHERE at >= ? " if since else "") + "ORDER BY id DESC LIMIT ?",
                          ((since, limit) if since else (limit,))).fetchall()
        beats = db.execute("SELECT component,at,summary FROM beats").fetchall()
    finally:
        db.close()
    keys = ("id", "at", "kind", "title", "detail", "status", "ref")
    return [dict(zip(keys, r)) for r in rows], {c: {"at": a, "summary": s} for c, a, s in beats}


TRANSIENT_RE = re.compile(r"（(?:timeout|transport|network|storage|429|500|502|503|504)）|网络不稳|bad gateway|service unavailable", re.I)


def is_transient(text):
    """Temporary server/network/keychain lock blip that auto-recovers on retry (never actionable by the user)."""
    s = str(text or "")
    return bool(TRANSIENT_RE.search(s)) and "代理" not in s and "少了权限" not in s


def failures(root, hours=3):
    """What failed lately, for the owner to see as it is: each kind of failure once, with its latest reason, how many
    times, when last, and whether it worked again since (then it is not listed). Newest first."""
    since = (datetime.now(TZ) - timedelta(hours=hours)).isoformat(timespec="seconds")
    try:
        db = _db(root)
        try:
            rows = db.execute("SELECT at,kind,title,detail,status,ref FROM events WHERE at>=? ORDER BY id", (since,)).fetchall()
            beats = dict(db.execute("SELECT component,at FROM beats").fetchall())
        finally:
            db.close()
    except Exception:
        return []
    out = {}
    for at, kind, title, detail, status, ref in rows:
        orig = str(title or "")
        for word in ("：没做成", "出错", "没成功"):   # 「提取聊天待办：没做成」 → the step that failed
            orig = orig.split(word)[0] if word in orig else orig
        orig = orig.strip()
        key = orig
        if is_transient(detail):
            key = "飞书暂时连不上"   # a network/5xx/storage blip in any step is one thing for the owner, not one line per step
            detail = "网络或飞书服务临时波动，后台会自动重试，恢复后自动清除。"
        if status == "failed":
            e = out.setdefault(key, {"what": key, "count": 0, "_src": set()})
            e["_src"].add(orig)
            e.update(why=str(detail or "")[:300], last=at, count=e["count"] + 1, title=str(title or "") if key != "飞书暂时连不上" else key,
                     ref=ref or "")
        elif status == "ok" and key in out and kind != "error":
            out.pop(key, None)   # it worked again since
    # Auto-clear any component whose heartbeat succeeded after the failure
    feishu_ok_at = max((beats.get(c, "") for c in ("会议检查", "飞书监听", "飞书")), default="")
    for k, e in list(out.items()):
        srcs = e.pop("_src", set())
        beat_at = beats.get(k, "")
        if beat_at and beat_at > e["last"]:
            out.pop(k, None)
        elif srcs and all(beats.get(s, "") > e["last"] for s in srcs):
            out.pop(k, None)
        elif k == "飞书暂时连不上" and feishu_ok_at and feishu_ok_at > e["last"]:
            out.pop(k, None)
    return [{**e, **explain(e)} for e in sorted(out.values(), key=lambda e: e["last"], reverse=True)[:8]]


# What a failure means to the owner and what to press, by its step: what it stops, and where to fix it. A fix is
# "tab:<settings tab>" (that page of 设置), "item:<record id>" (the item it was about) or None (it mends by itself).
TROUBLE = [
    (r"^飞书暂时连不上", "飞书里的新消息晚一点进来，恢复后自动补上", None),
    (r"^会议逐字稿没拿到", "这场会分给你的事还提不出来，拿到逐字稿后自动接着提取", "tab:tool"),
    (r"领活|AI 员工停下了", "AI 暂时没在做事项", "tab:ai"),
    (r"待办入表", "新事项没写进多维表格，本机的事项列表照常", "tab:data"),
    (r"端口 .* 被别的程序占用", "超级清单的页面打不开", "tab:runlog"),
    (r"会议经历没存进记忆", "这场会的结论没存进记忆，事项不受影响", "tab:runlog"),
    (r"^(?:会议|聊天|代做|回复处理)", "这一类消息暂时没在自动处理，后台会自动再试", "tab:runlog"),
    (r"实时事件|会议检查|定时任务|主动层|面板", "后台这一项暂停了，其他功能照常", "tab:runlog"),
]


def explain(failure):
    """{impact, fix} for one failure: what stops because of it, and where the owner fixes it."""
    import re
    what, ref = str(failure.get("what") or ""), str(failure.get("ref") or "")
    if ref.startswith("rec"):   # about one item: open it, its conversation says what happened
        return {"impact": "这件事没有往下做，30 分钟后自动再试", "fix": "item:" + ref}
    for pattern, impact, fix in TROUBLE:
        if re.search(pattern, what):
            return {"impact": impact, "fix": fix}
    return {"impact": "后台这一项暂停了，其他功能照常", "fix": "tab:runlog"}


def problems(root, minutes=20):
    """What keeps failing right now, read from the recent errors, for the setup check to turn into steps:
    {"proxy": "127.0.0.1:7890"} a local proxy that is not running, {"scopes": [...]} permissions Feishu refuses,
    {"fields": "预做凭据、…"} columns the item table lacks. A problem not seen for `minutes` is over."""
    import re
    since = (datetime.now(TZ) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    try:
        db = _db(root)
        rows = [r[0] for r in db.execute("SELECT detail FROM events WHERE kind='error' AND status='failed' AND at>=?", (since,))]
        db.close()
    except Exception:
        return {}
    out, scopes = {}, set()
    for text in rows:
        if m := re.search(r"代理 ((?:127\.0\.0\.1|localhost):\d+) 没开", text or ""):
            out["proxy"] = m.group(1)
        if m := re.search(r"少了权限：([^）)]+)", text or ""):
            scopes.update(s for s in m.group(1).split("、") if s)
        elif "missing_scope" in (text or ""):
            out.setdefault("scopes", [])
        if m := re.search(r"事项表缺少必要字段：([^；;\n]+)", text or ""):
            out["fields"] = m.group(1).strip()
    if scopes:
        out["scopes"] = sorted(scopes)
    return out

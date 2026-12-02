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
        try:
            with db:
                same = None
                if kind == "error":   # the same failure again and again (every minute): one line, its time moved on, counted
                    since = (datetime.now(TZ) - timedelta(minutes=REPEAT_QUIET_MINUTES)).isoformat(timespec="seconds")
                    same = db.execute("SELECT id FROM events e WHERE kind='error' AND title=? AND detail=? AND status=? AND at>=? "
                                      # something worked since: a new line, so that the order of failing and working stays
                                      "AND NOT EXISTS (SELECT 1 FROM events o WHERE o.id>e.id AND o.status='ok') "
                                      "ORDER BY id DESC LIMIT 1", (str(title)[:120], str(detail)[:500], status, since)).fetchone()
                if same:
                    db.execute("UPDATE events SET at=?, times=times+1 WHERE id=?", (datetime.now(TZ).isoformat(timespec="seconds"), same[0]))
                else:
                    db.execute("INSERT INTO events(at,kind,title,detail,status,ref) VALUES (?,?,?,?,?,?)",
                               (datetime.now(TZ).isoformat(timespec="seconds"), kind, str(title)[:120],
                                str(detail)[:500], status, str(ref)[:120]))
        finally:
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
            rows = db.execute("SELECT at,kind,title,detail,status,ref,times FROM events WHERE at>=? ORDER BY id", (since,)).fetchall()
            beats = dict(db.execute("SELECT component,at FROM beats").fetchall())
        finally:
            db.close()
    except Exception:
        return []
    out = {}
    for at, kind, title, detail, status, ref, times in rows:
        raw, orig = detail, str(title or "")
        for word in ("：没做成", "出错", "没成功"):   # 「提取聊天待办：没做成」 → the step that failed
            orig = orig.split(word)[0] if word in orig else orig
        orig = orig.strip()
        key = orig
        if re.search(AUTH_GONE, str(detail or "")):
            key = "飞书授权失效"   # one cause behind many steps: one entry, fixed in one place
        elif is_transient(detail):
            key = "飞书暂时连不上"   # a network/5xx/storage blip in any step is one thing for the owner, not one line per step
            detail = "网络或飞书服务临时波动，后台会自动重试，恢复后自动清除。"
        if status == "failed":
            e = out.setdefault(key, {"what": key, "count": 0, "_src": set(), "log": []})
            e["_src"].add(orig)
            e["log"] = (e["log"] + [f"{str(at)[5:16].replace('T', ' ')} {title}：{str(raw or '')[:200]}"])[-3:]
            e.update(why=str(detail or "")[:300], last=at, count=e["count"] + (times or 1),
                     title=key if key in ("飞书暂时连不上", "飞书授权失效") else str(title or ""),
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
        elif k in ("飞书暂时连不上", "飞书授权失效") and feishu_ok_at and feishu_ok_at > e["last"]:
            out.pop(k, None)
    return [{**e, **explain(e)} for e in sorted(out.values(), key=lambda e: e["last"], reverse=True)[:8]]


# What a failure means to the owner and what to press, by its step: what it stops, and where to fix it. A fix is
# "tab:<settings tab>" (that page of 设置), "item:<record id>" (the item it was about) or None (it mends by itself).
AUTH_GONE = r"飞书机器人授权不可用|user_needs_refresh|need_user_authorization|飞书.{0,6}授权.{0,6}(?:失效|过期|不可用)"
TROUBLE = [
    (r"^飞书授权失效", "会议、聊天和飞书任务都读不到，AI 也领不到事项", "tab:tool"),
    (r"^飞书暂时连不上", "飞书里的新消息晚一点进来，恢复后自动补上", None),
    (r"^会议逐字稿没拿到", "这场会分给你的事还提不出来，拿到逐字稿后自动接着提取", "tab:tool"),
    (r"领活|AI 员工停下了", "AI 暂时没在做事项", "tab:ai"),
    (r"待办入表", "新事项没写进多维表格，本机的事项列表照常", "tab:data"),
    (r"端口 .* 被别的程序占用", "超级清单的页面打不开", "tab:runlog"),
    (r"会议经历没存进记忆", "这场会的结论没存进记忆，事项不受影响", "tab:runlog"),
    (r"^(?:会议|聊天|代做|回复处理)", "这一类消息暂时没在自动处理，后台会自动再试", "tab:runlog"),
    (r"实时事件|会议检查|定时任务|主动层|面板", "后台这一项暂停了，其他功能照常", "tab:runlog"),
]


# Only what stays broken until the owner acts: what mends by itself (a blip, a document skipped and the next round fine)
# is not shown unless it keeps failing. Shown at once: what only the owner can mend.
NEEDS_OWNER = (r"没有权限|无权限|权限不足|授权|no_permission|permission denied|missing_scope|forbidden|unauthorized|额度|quota|余额|"
               r"insufficient|没登录|未登录|重新登录|login required|invalid.?api.?key|key 失效|token.{0,20}(?:过期|expired|invalid)|"
               r"没开通|未开通|被别的程序占用")
JOB_NAMES = {"docmentions": "读取文档里 @ 你的提醒", "chats": "读取飞书聊天", "minute": "每分钟的例行检查", "tasks": "读取飞书任务",
             "snapshot": "同步事项列表", "slack": "读取 Slack", "jira": "读取 Jira", "meeting_check": "检查会议"}
STEP_NAMES = [(r"^飞书授权失效$", "飞书授权失效，需要重新授权"), (r"^代做 (\w+) 出错", "检查要提前准备的事项失败"), (r"^会议 (\w+) 出错", "整理会议失败"), (r"^聊天 (\w+) 出错", "整理聊天里的待办失败"),
              (r"^回复处理（\w+）出错", "读取你的回复失败"), (r"^会议待办入表没成功", "会议待办没写进表格"), (r"^(.+?) ?领活出错", "\\1领取任务失败"),
              (r"^会议检查出错", "检查会议失败"), (r"^面板(.+?)时?出错", "页面\\1失败"), (r"^(.+?)：没做成$", "「\\1」这一步没做完"), (r"^主动层出错", "主动提醒失败"), (r"^实时事件处理出错", "处理飞书推送失败")]
# Where in this program each kind of failure comes from, for the AI that is asked to look into it (files next to this one)
CODE = [(r"docmentions", "docmentions.py"), (r"chats|聊天", "sources/chats.py chat_review.py"), (r"会议", "meeting_watch.py meeting_review.py"),
        (r"代做", "prework.py"), (r"回复", "reply.py"), (r"领活|AI 员工", "worker.py"), (r"入表|没做成", "drive.py"),
        (r"tasks|任务", "sources/feishu_tasks.py"), (r"slack", "sources/slack.py"), (r"jira", "sources/jira.py"), (r"授权|飞书", "feishu.py"),
        (r"snapshot|minute|定时任务", "listen.py")]


def plain_title(title, ref=""):
    """What failed, in the owner's words: no job or command names (those stay in the details)."""
    title = str(title or "")
    job = re.match(r"^(?:后台|监听)定时任务出错：(\w+)", title) or re.match(r"^job:(\w+)", str(ref or ""))
    if job and re.match(r"^(?:后台|监听)定时任务出错", title):
        return f"{JOB_NAMES.get(job.group(1), '后台的一项检查')}失败"
    for pattern, said in STEP_NAMES:
        if re.search(pattern, title):
            return re.sub(pattern, said, title).strip()
    return title


def troubles(root, hours=3):
    """The failures worth the owner's attention, each with a plain title, what it stops, where to fix it, and what the AI
    needs to look into it (the reason as logged, the last few lines, where in the code)."""
    out = []
    for e in failures(root, hours):
        owner = bool(re.search(NEEDS_OWNER, f"{e.get('why')} {e.get('what')}", re.I))
        if not owner and e.get("count", 0) < (3 if e.get("what") == "飞书暂时连不上" else 2):
            continue   # mends by itself: tried again and fine, or not yet tried again
        raw = f"{e.get('title') or e.get('what')} {e.get('ref') or ''}"
        here = Path(__file__).resolve().parent
        where = [str(here / f) for f in next((code for pattern, code in CODE if re.search(pattern, raw, re.I)), "").split()]
        out.append({**e, "plain": plain_title(e.get("title") or e.get("what"), e.get("ref")), "owner": owner, "code": where})
    return out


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

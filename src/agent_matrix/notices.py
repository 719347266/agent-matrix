"""系统通知：事项上发生了什么值得叫本人一声，合并成几条，夜里攒着，点了去哪。

通知只走系统的（Mac：外壳用 UNUserNotificationCenter 发；Windows：系统 toast），超级清单自己不画弹窗。
这里只决定「发什么」：后台每隔一会儿 collect()，外壳和托盘读 alerts() 里还没发过的，照原样交给系统。

    什么时候叫你   新事项加入 · 状态变了 · AI 交付、等你验收 · AI 在问你 · 计划出来了、等你确认 · 卡住了、要你处理；
                  另外几件本来就会提醒的（等的事有了结果、客户重要日期、出了问题…）也走这里
    怎么合并       同一件事一小会儿里的几次变化合成一条（只说最后的样子）；同一批新事项合成「新增 5 件事项」；
                  同一句话半小时内不说第二遍；一次攒下太多（比如一夜）合成一条
    什么时候不叫   本人关了通知（设置里的总开关）；夜里安静时段（默认 23:00–8:00，可改）和会议中：只攒着，过了再发
    写成什么样     标题是「#编号 事项名」，正文一句话说发生了什么（新事项再说来源：「新事项 · 来自飞书任务」）；
                  几件新事项一起时标题「新增 N 件事项」、正文列前几件的名字；点了打开那件事，几件一起的打开清单

    collect(root)        比上次多了什么，排进待发；到点的合并成通知
    alerts(root)         给外壳和托盘：{enabled, quiet, why, items: [{id, title, body, n, target}]}，id 只增不减
    settings / set_enabled / set_quiet   总开关、安静时段
"""
from datetime import datetime, timedelta
import re

from .timeutil import TZ

SNAP, PENDING, OUTBOX, LAST_ID, INBOX_SEEN = "notices:snapshot", "notices:pending", "notices:outbox", "notices:last_id", "notices:inbox_seen"
ENABLED, QUIET = "notify_enabled", "notify_quiet"
QUIET_DEFAULT = {"on": True, "from": "23:00", "to": "08:00"}
MERGE_SECONDS = 90         # changes of one item closer than this become one notification
MAX_WAIT = 300             # but nothing waits longer than this for things to settle
SAME_TEXT_MINUTES = 30     # the same sentence about the same item is not said twice within this
AT_ONCE = 4                # more than this at one time (after the night, after a meeting): one notification for all
KEEP = 60                  # notifications kept for the shells to catch up on
TITLE_MAX, BODY_MAX = 30, 80
OPEN = ("完成", "取消")
INBOX_KINDS = {"pending", "waited", "recall", "date", "dates", "system"}   # the inbox's own reminders that are not about one item's state


def _setting(root, key, default=None):
    from .thread import setting
    return setting(root, key, default)


def _set(root, key, value):
    from .thread import set_setting
    set_setting(root, key, value)


# ---- the owner's switches ---------------------------------------------------------------------------------------------

def _hhmm(value):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(value or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError("时间写成 23:00 这样")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def settings(root):
    quiet = _setting(root, QUIET, None)
    quiet = {**QUIET_DEFAULT, **quiet} if isinstance(quiet, dict) else dict(QUIET_DEFAULT)
    return {"enabled": _setting(root, ENABLED, True) is not False, "quiet": quiet}


def set_enabled(root, on):
    _set(root, ENABLED, bool(on))
    if not on:
        _set(root, PENDING, [])   # turned off: nothing saved up pops out when it is turned on again
    return settings(root)


def set_quiet(root, on=True, start=None, end=None):
    q = settings(root)["quiet"]
    q = {"on": bool(on), "from": _hhmm(start) if start else q["from"], "to": _hhmm(end) if end else q["to"]}
    _set(root, QUIET, q)
    return settings(root)


def in_quiet(quiet, now):
    """Inside the night's quiet hours (they may run past midnight)."""
    if not quiet or not quiet.get("on"):
        return False
    start, end, t = quiet["from"], quiet["to"], now.strftime("%H:%M")
    if start == end:
        return False
    return start <= t < end if start < end else (t >= start or t < end)


def held(root, now):
    """(True, why) while notifications wait: quiet hours, or a meeting by the calendar."""
    q = settings(root)["quiet"]
    if in_quiet(q, now):
        return True, f"安静时段 {q['from']}–{q['to']}，通知攒着，过了再发"
    try:
        from . import proactive
        meeting, why, _ = proactive.quiet(root, now)
    except Exception:
        meeting, why = False, ""
    return (True, f"{why}，通知攒着，散会再发") if meeting else (False, "")


# ---- what each item looks like now ------------------------------------------------------------------------------------

def _one(v):
    return v[0] if isinstance(v, list) and v else (None if isinstance(v, list) else v)


def snapshot(root):
    """{rid: {n, title, status, who, blocker, again, plan, question}} for every item, as the owner would see it."""
    from . import itemstore
    try:
        from . import xiaobo
    except Exception:
        xiaobo = None
    out = {}
    for r in itemstore.rows(root, ["编号", "标题", "状态", "执行方", "卡点", "验收结果", "退回意见", "来源"]):
        status = _one(r.get("状态")) or "未开始"
        try:
            n = int(str(r.get("编号") or "").strip())
        except ValueError:
            n = None
        plan, question = "", ""
        if xiaobo and status not in OPEN:
            p = xiaobo.plan_of(root, r["record_id"]) or {}
            if p.get("state") == "waiting":
                plan, question = "waiting", str(((p.get("plan") or {}).get("question")) or "")
        out[r["record_id"]] = {"n": n, "title": str(r.get("标题") or "").strip(), "status": status, "who": _one(r.get("执行方")) or "",
                               "blocker": str(r.get("卡点") or "").strip(), "again": _one(r.get("验收结果")) == "退回" or bool(r.get("退回意见")),
                               "plan": plan, "question": question, "source": _one(r.get("来源")) or ""}
    return out


def _cut(text, size):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= size else text[:size - 1] + "…"


def _arrived(b):
    """新事项, and where it came from."""
    src = str(b.get("source") or "").strip()
    return "新事项 · " + ("你手动加的" if src == "手动" else f"来自{src}") if src else "新事项"


def _status_event(b):
    st, who = b["status"], b["who"]
    if st == "待验收":
        return "delivered", "按你的意见改好了，等你复查" if b["again"] else ("AI 交付了，等你验收" if who == "AI" else "做完了，等你验收")
    if st == "卡住":
        if who == "AI":
            return "ask", "AI 在问你：" + _cut(b["blocker"] or "缺材料，等你补", 40)
        return "stuck", "卡住了，要你处理" + ("：" + _cut(b["blocker"], 36) if b["blocker"] else "")
    if st == "待确认":
        return "decide", "等你定谁来做、什么时候做完"
    if st == "完成":
        return "done", "已完成"
    if st == "取消":
        return "cancel", "已取消"
    if st == "进行中":
        return "status", "AI 开始做了" if who == "AI" else "开始做了"
    return "status", f"状态变为「{st}」"


def events(old, new):
    """What happened between two looks: [{rid, n, title, kind, text}]."""
    out = []
    for rid, b in new.items():
        a = old.get(rid)
        base = {"rid": rid, "n": b["n"], "title": b["title"]}
        if a is None:
            if b["status"] not in OPEN:
                out.append({**base, "kind": "new", "text": _arrived(b)})
            continue
        if a["status"] != b["status"] or (b["status"] == "卡住" and b["blocker"] and a["blocker"] != b["blocker"]) \
                or (b["status"] == "待验收" and b["again"] and not a["again"]):
            kind, text = _status_event(b)
            out.append({**base, "kind": kind, "text": text})
        if b["plan"] == "waiting" and (a["plan"] != "waiting" or a["question"] != b["question"]):
            out.append({**base, "kind": "plan", "text": "计划等你定：" + _cut(b["question"], 40) if b["question"] else "计划已出，等你确认"})
    return out


def _inbox_events(root):
    """The inbox's own reminders (等的事有了结果、客户重要日期、出了问题…), once each."""
    from . import inbox, proactive
    seen = _setting(root, INBOX_SEEN, None)
    messages = inbox.messages(root, 100, unread_only=True)
    newest = max((m["id"] for m in messages), default=0)
    if seen is None:   # first look: what is already there is not news
        _set(root, INBOX_SEEN, newest)
        return []
    out = []
    for m in sorted((m for m in messages if m["id"] > seen and m.get("kind") in INBOX_KINDS and proactive.important(m)), key=lambda m: m["id"]):
        a = proactive.alert_of(m)
        out.append({"rid": f"inbox:{m['id']}", "n": a["n"], "title": a["title"], "kind": m.get("kind"), "text": a["body"] or a["title"]})
    if newest > seen:
        _set(root, INBOX_SEEN, newest)
    return out


# ---- turning events into notifications --------------------------------------------------------------------------------

def collect(root, now=None):
    """Look again; queue what changed; send what is due. Returns the notifications made this time."""
    now = now or datetime.now(TZ)
    new = snapshot(root)
    old = _setting(root, SNAP, None)
    _set(root, SNAP, new)
    found = [] if old is None else events(old, new)   # the first look only learns what is there
    found += _inbox_events(root)
    if not settings(root)["enabled"]:
        return []
    pending = _setting(root, PENDING, []) or []
    pending += [{**e, "at": now.isoformat(timespec="seconds")} for e in found]
    _set(root, PENDING, pending)
    return flush(root, now)


STATE_KINDS = ("delivered", "ask", "stuck", "decide", "done", "cancel", "status")


def _say(evs):
    """One sentence for one item's events: it is new, its plan, and how it stands now (only the last state)."""
    parts = []
    arrived = next((e for e in evs if e["kind"] == "new"), None)
    if arrived:
        parts.append(arrived["text"])
    last_state = next((e for e in reversed(evs) if e["kind"] in STATE_KINDS), None)
    plan = next((e for e in reversed(evs) if e["kind"] == "plan"), None)
    other = [e for e in evs if e["kind"] not in STATE_KINDS + ("new", "plan")]
    if last_state and not (last_state["kind"] == "status" and parts):
        parts.append(last_state["text"])
    if plan:
        parts.append(plan["text"])
    parts += [e["text"] for e in other]
    return _cut("；".join(dict.fromkeys(parts)), BODY_MAX)


def flush(root, now=None):
    """Merge what is due into notifications (nothing while held); returns the new ones."""
    now = now or datetime.now(TZ)
    pending = _setting(root, PENDING, []) or []
    if not pending or held(root, now)[0]:
        return []
    by_rid = {}
    for e in pending:
        by_rid.setdefault(e["rid"], []).append(e)
    due, wait = {}, []
    age = lambda evs, pick: (now - pick(datetime.fromisoformat(e["at"]) for e in evs)).total_seconds()
    for rid, evs in by_rid.items():
        if age(evs, max) >= MERGE_SECONDS or age(evs, min) >= MAX_WAIT:
            due[rid] = evs
        else:
            wait += evs
    only_new = lambda evs: all(e["kind"] == "new" for e in evs)   # new and nothing else yet: can go into a batch
    fresh_items = sorted((rid for rid, evs in due.items() if only_new(evs) and not rid.startswith("inbox:")),
                         key=lambda rid: due[rid][0].get("n") or 0)
    oldest_new = max((age(due[rid], min) for rid in fresh_items), default=0)
    if fresh_items and oldest_new < MAX_WAIT and any(only_new(evs) for rid, evs in by_rid.items() if rid not in due):
        # a batch of new items still coming in: the whole batch waits, so it becomes one notification
        for rid in fresh_items:
            wait += due.pop(rid)
        fresh_items = []
    notes = []
    if len(fresh_items) > 1:
        titles = [due[rid][0]["title"] for rid in fresh_items]
        notes.append({"title": f"新增 {len(titles)} 件事项", "body": _cut("、".join(titles[:3]) + (" 等" if len(titles) > 3 else ""), BODY_MAX),
                      "n": None, "target": "list", "kind": "new", "keys": [f"{rid}|new" for rid in fresh_items]})
        for rid in fresh_items:
            due.pop(rid)
    recent = _recent_keys(root, now)
    for rid, evs in due.items():
        body = _say(evs)
        key = f"{rid}|{body}"
        if key in recent:
            continue
        first = evs[-1]
        name = first["title"] or "超级清单"
        if first.get("n") and not str(first["rid"]).startswith("inbox:"):
            name = f"#{first['n']} {name}"
        notes.append({"title": _cut(name, TITLE_MAX), "body": body, "n": first.get("n"),
                      "target": f"item-{first['n']}" if first.get("n") else ("inbox" if first.get("n") == 0 else "list"),
                      "kind": first["kind"], "keys": [key]})
    if len(notes) > AT_ONCE:   # a night's worth at once: one notification for all of it
        names = [re.sub(r"^#\d+ ", "", x["title"]) for x in notes if not x["title"].startswith("新增 ")]
        count = sum(int(re.match(r"新增 (\d+)", x["title"]).group(1)) if x["title"].startswith("新增 ") else 1 for x in notes)
        notes = [{"title": f"有 {count} 件事项有新动静", "body": _cut("、".join(names[:3]) + (" 等" if count > 3 else ""), BODY_MAX),
                  "n": None, "target": "list", "kind": "summary", "keys": [k for x in notes for k in x["keys"]]}]
    _set(root, PENDING, wait)
    if not notes:
        return []
    box = _setting(root, OUTBOX, []) or []
    last = int(_setting(root, LAST_ID, 0) or 0)
    made = []
    for x in notes:
        last += 1
        made.append({"id": last, "at": now.isoformat(timespec="seconds"), **x})
    _set(root, LAST_ID, last)
    _set(root, OUTBOX, (box + made)[-KEEP:])
    return made


def _recent_keys(root, now):
    since = now - timedelta(minutes=SAME_TEXT_MINUTES)
    return {k for x in _setting(root, OUTBOX, []) or [] if datetime.fromisoformat(x["at"]) >= since for k in x.get("keys") or []}


def alerts(root, now=None, limit=20):
    """For the Mac shell and the Windows tray: the latest notifications (they send the ones with a new id)."""
    now = now or datetime.now(TZ)
    s = settings(root)
    waiting, why = held(root, now)
    box = _setting(root, OUTBOX, []) or []
    items = [{"id": x["id"], "title": x["title"], "body": x["body"], "n": x.get("n"), "target": x.get("target") or "list",
              "kind": x.get("kind"), "time": x["at"]} for x in box[-limit:]] if s["enabled"] else []
    return {"enabled": s["enabled"], "quiet": waiting, "why": why, "quiet_hours": s["quiet"],
            "waiting": len(_setting(root, PENDING, []) or []), "items": items}

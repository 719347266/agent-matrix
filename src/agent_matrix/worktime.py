"""When 小清 runs: the owner chooses.

    always   一直运行: around the clock
    work     跟着上班时间: on the chosen weekdays from a little before work starts until work ends; outside that nothing
             is read and no AI is woken, and what came in overnight is caught up on at the start
    urgent   上班时间 + 下班后只盯急事: like work, but after hours lines that @ the owner or chase them are still handled

Whatever the choice, when the owner is using 小清 (asked it to do something, talked with it) it runs for a while.

    get(root)            the choice
    choose(root, ...)    change it (checked)
    state(root, now)     {"on", "mode", "text", "until", "next", "why"}: what the page says at the top
    running(root, now)   on or not (the background program and the AI work ask this)
    urgent_only(root, now)  after hours in 「urgent」: only what @-s or chases the owner
    touch(root)          the owner just did something
"""
from datetime import datetime, timedelta
from pathlib import Path
import re

from . import thread as conversation
from .timeutil import TZ

KEY = "run_schedule"
TOUCH = "run_owner_at"
MODES = ("always", "work", "urgent")
DEFAULT = {"mode": "always", "days": [0, 1, 2, 3, 4], "start": "09:00", "end": "18:30", "lead": 30}
OWNER_MINUTES = 30   # after the owner does something, 小清 keeps running this long even after hours
DAY = "一二三四五六日"


def _now(now=None):
    return now or datetime.now(TZ)


def _hm(value, fallback):
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(value or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else fallback


def get(root):
    saved = conversation.setting(Path(root), KEY, None) or {}
    out = {**DEFAULT, **{k: v for k, v in saved.items() if k in DEFAULT}, "chosen": bool(saved)}
    out["mode"] = out["mode"] if out["mode"] in MODES else "always"
    out["days"] = sorted({int(d) for d in out.get("days") or [] if str(d).isdigit() and 0 <= int(d) <= 6}) or DEFAULT["days"]
    out["start"], out["end"] = _hm(out["start"], DEFAULT["start"]), _hm(out["end"], DEFAULT["end"])
    out["lead"] = max(0, min(180, int(out.get("lead") or 0)))
    return out


def choose(root, *, mode=None, days=None, start=None, end=None, lead=None):
    cur = {k: v for k, v in get(root).items() if k in DEFAULT}
    if mode is not None:
        if mode not in MODES:
            raise ValueError("只能选：一直运行、跟着上班时间、下班后只盯急事。")
        cur["mode"] = mode
    if days is not None:
        days = sorted({int(d) for d in days if str(d).lstrip("-").isdigit() and 0 <= int(d) <= 6})
        if not days:
            raise ValueError("至少选一天上班。")
        cur["days"] = days
    if start is not None:
        if not _hm(start, None):
            raise ValueError("上班时间写成 09:00 这样。")
        cur["start"] = _hm(start, None)
    if end is not None:
        if not _hm(end, None):
            raise ValueError("下班时间写成 18:30 这样。")
        cur["end"] = _hm(end, None)
    if cur["end"] <= cur["start"]:
        raise ValueError("下班时间要晚于上班时间。")
    if lead is not None:
        cur["lead"] = max(0, min(180, int(lead)))
    conversation.set_setting(Path(root), KEY, cur)
    return get(root)


def touch(root, now=None):
    conversation.set_setting(Path(root), TOUCH, _now(now).isoformat(timespec="seconds"))


def _owner_here(root, now):
    try:
        at = datetime.fromisoformat(str(conversation.setting(Path(root), TOUCH, "") or ""))
    except ValueError:
        return False
    return timedelta(0) <= now - at < timedelta(minutes=OWNER_MINUTES)


def _window(s, day):
    """(from, to) of one working day: from a little before work starts until work ends."""
    h, m = map(int, s["start"].split(":"))
    eh, em = map(int, s["end"].split(":"))
    start = day.replace(hour=h, minute=m, second=0, microsecond=0) - timedelta(minutes=s["lead"])
    return start, day.replace(hour=eh, minute=em, second=0, microsecond=0)


def _next_start(s, now):
    for k in range(0, 8):
        day = now + timedelta(days=k)
        if day.weekday() in s["days"]:
            start, _ = _window(s, day)
            if start > now:
                return start
    return None


def _when(at, now):
    if not at:
        return ""
    if at.date() == now.date():
        return at.strftime("%H:%M")
    if at.date() == (now + timedelta(days=1)).date():
        return "明天 " + at.strftime("%H:%M")
    return f"周{DAY[at.weekday()]} " + at.strftime("%H:%M")


def state(root, now=None):
    """text: a few words for the status line (运行中 · 18:30 下班 / 已停 · 周一 08:00 开始); detail: the whole sentence."""
    now, s = _now(now), get(root)
    if s["mode"] == "always":
        return {"on": True, "mode": "always", "chosen": s["chosen"], "until": "", "next": "",
                "text": "运行中" if s["chosen"] else "运行中 · 没设上班时间",
                "detail": "一直运行：24 小时都在收消息、做事。" if s["chosen"] else "还没设上班时间，现在 24 小时都在运行。", "why": ""}
    today_on = now.weekday() in s["days"]
    start, end = _window(s, now)
    if today_on and start <= now < end:
        after = "下班后停" if s["mode"] == "work" else "下班后只盯急事"
        return {"on": True, "mode": s["mode"], "chosen": True, "until": end.isoformat(timespec="minutes"), "next": "",
                "text": f"运行中 · {s['end']} 下班", "detail": f"上班时间，正常运行；{s['end']} {after}。", "why": ""}
    nxt = _next_start(s, now)
    when = _when(nxt, now)
    base = {"mode": s["mode"], "chosen": True, "until": "", "next": nxt.isoformat(timespec="minutes") if nxt else "", "when": when}
    if _owner_here(root, now):
        return {**base, "on": True, "text": "运行中 · 你在用", "detail": "下班时间，但你在用小清，先照常做。", "why": "owner"}
    if s["mode"] == "urgent":
        return {**base, "on": False, "urgent": True, "text": "下班 · 只盯急事",
                "detail": f"下班了，只处理 @你、私聊和催你的；{when} 正常开始。", "why": "after_hours"}
    return {**base, "on": False, "text": f"已停 · {when} 开始", "detail": f"非工作时段，已暂停同步新消息；{when} 自动恢复并处理期间遗漏的消息。", "why": "after_hours"}


def running(root, now=None):
    return state(root, now)["on"]


def urgent_only(root, now=None):
    st = state(root, now)
    return not st["on"] and bool(st.get("urgent"))

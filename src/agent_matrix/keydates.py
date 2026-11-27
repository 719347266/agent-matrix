"""客户要记住的日子：生日、合同到期、续费……一个客户一张小表，到点前提醒本人。

Where they come from: the AI that writes about a client finds them in what was said (with where it was said), the
owner tells 小清 in the conversation, or writes them in. Nothing is guessed in code. Each one can be switched off;
by default the owner is told REMIND days before (the AI can change that when the owner asks).

    of(root, name) / everyone(root)     the dates kept for one client / for all
    put(root, name, ...)                add one or change one (by id, else by what it is)
    remove(root, name, id)              take one away; a date the AI found and the owner removed is not found again
    found(root, name, dates, now)       what the AI found this round: new ones are kept, the owner's word stays
    next_day(entry, today)              the next time it comes (None when a one-off date has passed)
    remind(root, now)                   tell the owner, once per date and lead, in the inbox
"""
from datetime import date, datetime
import hashlib
from pathlib import Path
import re

from .timeutil import TZ

KEY, GONE, TOLD = "people:dates", "people:dates-removed", "people:dates-told"
REMIND = (7,)
MAX_LEAD = 90
FROM_HOUR = 9          # reminders go out from this hour of the day, not at midnight
YEARLY_WORDS = ("生日", "纪念日", "周年")
_WEEK = "一二三四五六日"


def _name(value):
    return " ".join(str(value or "").split())[:60]


def _what(value):
    return " ".join(str(value or "").split())[:16]


def _get(root, key):
    from .thread import setting
    value = setting(Path(root), key, {}) or {}
    return value if isinstance(value, dict) else {}


def _put(root, key, value):
    from .thread import set_setting
    set_setting(Path(root), key, value)


def parse(text, yearly=None):
    """「03-12」「3月12日」「2027-01-31」「2027/1/31」「2027年1月31日」 → ("MM-DD", True) or ("YYYY-MM-DD", False).
    A date without a year comes back every year. None when it is not a date."""
    s = str(text or "").strip()
    m = re.fullmatch(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", s)
    if m:
        y, mo, d = map(int, m.groups())
        try:
            day = date(y, mo, d)
        except ValueError:
            return None
        return (day.strftime("%m-%d"), True) if yearly else (day.isoformat(), False)
    m = re.fullmatch(r"(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", s)
    if m:
        mo, d = map(int, m.groups())
        try:
            date(2000, mo, d)   # a leap year: 02-29 is a real birthday
        except ValueError:
            return None
        return f"{mo:02d}-{d:02d}", True
    return None


def _on(day, year):
    """「MM-DD」 in that year (02-29 falls on 02-28 when there is none)."""
    mo, d = map(int, day.split("-"))
    try:
        return date(year, mo, d)
    except ValueError:
        return date(year, mo, 28)


def next_day(entry, today):
    day = str(entry.get("date") or "")
    if len(day) == 5:
        this = _on(day, today.year)
        return this if this >= today else _on(day, today.year + 1)
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return None
    return when if when >= today else None


def days_in(entry, first, last):
    """Every day it falls on between first and last (for the calendar)."""
    day = str(entry.get("date") or "")
    if len(day) == 5:
        return [d for d in (_on(day, y) for y in range(first.year, last.year + 1)) if first <= d <= last]
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return []
    return [when] if first <= when <= last else []


def _leads(value):
    if value in (None, ""):
        return list(REMIND)
    if isinstance(value, (int, float, str)):
        value = [value]
    out = []
    for v in value if isinstance(value, (list, tuple)) else []:
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if 0 <= n <= MAX_LEAD and n not in out:
            out.append(n)
    return sorted(out, reverse=True) or list(REMIND)


def _id(name, what, day):
    return hashlib.sha1(f"{name}|{what}|{day}".encode()).hexdigest()[:8]


def everyone(root):
    data = _get(root, KEY)
    return {k: v for k, v in data.items() if isinstance(v, list)}


def of(root, name):
    return list(everyone(root).get(_name(name)) or [])


def _yearly(repeat, what):
    """每年 / 一次 as said; when not said, a birthday or an anniversary comes every year, anything else is not known."""
    if repeat not in (None, ""):
        return str(repeat) in ("每年", "yearly", "True", "true", "1")
    return True if any(w in str(what or "") for w in YEARLY_WORDS) else None


def put(root, name, what=None, day=None, *, id=None, repeat=None, remind=None, on=None, source=None, by="本人", now=None):
    """Add a date for a client, or change one (found by id, else by what it is). Returns the kept entry."""
    name = _name(name)
    if not name:
        raise ValueError("要写是哪位客户。")
    now = now or datetime.now(TZ)
    data = everyone(root)
    dates = data.get(name) or []
    old = next((e for e in dates if id and e.get("id") == id), None)
    if id and not old:
        raise ValueError("没找到这个日子，可能已经删掉了。")
    what = _what(what) or (old or {}).get("what") or ""
    if not what:
        raise ValueError("要写是什么日子，比如生日、合同到期。")
    if not old:
        old = next((e for e in dates if e.get("what") == what), None)
    yearly = _yearly(repeat, what)
    if day not in (None, ""):
        got = parse(day, yearly)
        if not got:
            raise ValueError(f"「{day}」不是日期，写成 03-12 或 2027-01-31。")
        day = got[0]
    elif old:
        day = old["date"]
        if yearly is True and len(day) == 10:
            day = day[5:]
        elif yearly is False and len(day) == 5:
            day = next_day({"date": day}, now.date()).isoformat()
    else:
        raise ValueError("要写是哪一天。")
    entry = dict(old or {})
    entry.update(what=what, date=day, yearly=len(day) == 5, by=by if by in ("本人", "AI") else "本人")
    entry.setdefault("id", _id(name, what, day))
    entry.setdefault("added", now.isoformat(timespec="seconds"))
    entry["remind"] = _leads(remind) if remind is not None else entry.get("remind") or list(REMIND)
    entry["on"] = bool(on) if on is not None else entry.get("on", True)
    if source is not None:
        entry["source"] = " ".join(str(source).split())[:80]
    data[name] = [entry if e is old else e for e in dates] if old else [entry, *dates]
    _put(root, KEY, data)
    return entry


def remove(root, name, id):
    name = _name(name)
    data = everyone(root)
    dates = data.get(name) or []
    gone = [e for e in dates if e.get("id") == id]
    if not gone:
        raise ValueError("没找到这个日子，可能已经删掉了。")
    rest = [e for e in dates if e.get("id") != id]
    if rest:
        data[name] = rest
    else:
        data.pop(name, None)
    _put(root, KEY, data)
    removed = _get(root, GONE)
    removed.setdefault(name, [])
    removed[name] = (removed[name] + [f"{gone[0].get('what')}|{gone[0].get('date')}"])[-40:]
    _put(root, GONE, removed)
    return gone[0]


def found(root, name, dates, now):
    """What the AI found about one client this round. A new date is kept (on, told REMIND days before); one the owner
    set or removed stays as the owner left it; one the AI found before is updated. Returns the new ones."""
    name = _name(name)
    removed = set(_get(root, GONE).get(name) or [])
    have = {e.get("what"): e for e in of(root, name)}
    added = []
    for d in dates if isinstance(dates, list) else []:
        if not isinstance(d, dict):
            continue
        what = _what(d.get("what"))
        got = parse(d.get("date"), _yearly(d.get("repeat"), what))
        if not what or not got:
            continue
        day = got[0]
        if f"{what}|{day}" in removed:
            continue
        old = have.get(what)
        if old and (old.get("by") == "本人" or old.get("date") == day):
            continue
        if not old and len(day) == 10 and day < now.date().isoformat():
            continue   # already past: nothing to remind
        entry = put(root, name, what, day, id=old.get("id") if old else None, repeat="每年" if len(day) == 5 else "一次",
                    source=d.get("source") or "", by="AI", now=now)
        if not old:
            added.append(entry)
    return added


def _when(day, today):
    n = (day - today).days
    word = "今天" if n == 0 else "明天" if n == 1 else "后天" if n == 2 else f"还有 {n} 天"
    return f"{day.month:02d}-{day.day:02d}（周{_WEEK[day.weekday()]}，{word}）"


def remind(root, now):
    """Tell the owner about the dates coming up: once per date and per lead (the nearest lead already reached)."""
    from . import inbox
    if now.hour < FROM_HOUR:
        return []
    today, told, done = now.date(), [], _get(root, TOLD)
    for name, dates in everyone(root).items():
        for e in dates:
            day = next_day(e, today) if e.get("on", True) else None
            if not day:
                continue
            left = (day - today).days
            reached = [n for n in _leads(e.get("remind")) if left <= n]
            if not reached:
                continue
            key = f"date:{name}:{e.get('id')}:{day.isoformat()}:{min(reached)}"
            if key in done:
                continue
            text = f"{name} · {e.get('what')} · {_when(day, today)}" + (f"\n出处：{e['source']}" if e.get("source") else "")
            inbox.add(root, key, text, kind="date")
            done[key] = today.isoformat()
            told.append(key)
    if told:
        keep = sorted(done.items(), key=lambda kv: kv[1])[-400:]
        _put(root, TOLD, dict(keep))
    return told


def view(root, today):
    """For the page: each client's dates with when they next come, the soonest first."""
    out = {}
    for name, dates in everyone(root).items():
        rows = []
        for e in dates:
            day = next_day(e, today)
            rows.append({**e, "next": day.isoformat() if day else "", "left": (day - today).days if day else None})
        out[name] = sorted(rows, key=lambda r: (r["left"] is None, r["left"] if r["left"] is not None else 0))
    return out


def summary(root, today):
    """For 小清's conversation: the dates kept, one line each, with ids (so it can change one)."""
    lines = []
    for name, rows in view(root, today).items():
        for r in rows:
            when = r["date"] + ("（每年）" if r.get("yearly") else "") + (f"，下次 {r['next']}" if r["next"] else "，已过")
            lines.append(f"- {name} · {r['what']} · {when} · 提前 {'、'.join(map(str, r.get('remind') or REMIND))} 天提醒"
                         + ("" if r.get("on", True) else " · 已关提醒") + f" · id `{r['id']}`")
    return lines

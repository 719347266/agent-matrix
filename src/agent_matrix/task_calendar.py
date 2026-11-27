"""Project dated work and cached calendar appointments into the desktop calendar."""
from datetime import date, datetime, time, timedelta
import re

from .timeutil import TZ

POINT = re.compile(r"^(阶段交付|会前准备|建议时间)（(\d{4}-\d{2}-\d{2})）：(.+)$")


def iso_day(value):
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def item_dates(item):
    """Only explicit dates schedule work. Changing the item's due date supersedes meeting deadlines."""
    points, seen = [], set()
    scene, action, meeting_due = "", "", None
    for raw in str(item.get("extra") or "").splitlines():
        line = raw.strip()
        if re.match(r"^\d{2}-\d{2} 并入（", line):
            scene = line.partition("并入（")[2].partition("）：")[0]
            action = ""
        elif line.startswith("要做什么："):
            action = line.removeprefix("要做什么：")
        elif line.startswith("会上约定的日期："):
            day = iso_day(line.removeprefix("会上约定的日期："))
            if day:
                meeting_due = {"day": day, "kind": "会议约定", "text": action, "source": scene}
        else:
            point = POINT.fullmatch(line)
            if point and iso_day(point[2]) and point.groups() not in seen:
                seen.add(point.groups())
                points.append({"day": point[2], "kind": point[1], "text": point[3], "source": scene})
    due = iso_day(item.get("due"))
    if due:
        same = meeting_due if meeting_due and meeting_due["day"] == due else {}
        points.append({"day": due, "kind": "截止", "text": same.get("text") or item.get("next") or item.get("criterion") or "",
                       "source": same.get("source") or ""})
    elif meeting_due:
        points.append(meeting_due)
    return sorted(points, key=lambda p: (p["day"], p["kind"] == "建议时间"))


def _event_time(value):
    from .proactive import _when
    v = value.get("date") if isinstance(value, dict) else None
    if v and iso_day(v):
        return datetime.combine(date.fromisoformat(iso_day(v)), time.min, TZ), True
    at = _when(value)
    return (at.astimezone(TZ), False) if at else (None, False)


def appointments(root):
    from .proactive import _agenda
    events, seen = [], set()
    for e in _agenda(root):
        start, all_day = _event_time(e.get("start_time"))
        end, _ = _event_time(e.get("end_time"))
        if not start or not end or end <= start:
            continue
        key = (e.get("event_id"), start)
        if key in seen or e.get("self_rsvp_status") == "decline" or e.get("status") == "cancelled":
            continue
        seen.add(key)
        events.append({"title": e.get("summary") or "日历安排", "start": start.date().isoformat(),
                       "last": (end-timedelta(microseconds=1)).date().isoformat(),
                       "from": "" if all_day else start.strftime("%H:%M"),
                       "to": "" if all_day else end.strftime("%H:%M"), "end_day": end.date().isoformat()})
    return sorted(events, key=lambda e: (e["start"], e["from"], e["title"]))

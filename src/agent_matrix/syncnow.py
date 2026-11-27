"""立即同步: the owner already knows there is something new and does not want to wait for the next round.

One click reads every source now (Feishu chats, tasks and meetings, WeChat, 企业微信, 钉钉, the mailboxes, Slack,
Jira) and hands what is new to the AI at once, also after hours (the owner asked) and before the chat pace
(chat_review_every_minutes) comes round.

    ask(root)        start one: {"ok", "at"} or {"ok": False, "wait": seconds} while the last one is under a minute
                     old (each round reads Feishu's API; a quick double click must not read it twice)
    active(state)    a sync asked in the last few minutes: the chat round runs now, chat polling ignores the hours
    view(root)       {"at", "new": items added since then} for the page
    ASKED            set when asked; the listener's loop takes it (same process as the page's service)

Pure code, no model.
"""
from datetime import datetime, timedelta
from pathlib import Path
import threading

from .timeutil import TZ

KEY = "sync:now"
GAP = 60                       # seconds between two syncs
WINDOW = timedelta(minutes=10)  # how long after the click its reads and the AI round count as asked for
ASKED = threading.Event()


def _state(root):
    from .state import State
    return State(Path(root) / "state/state.db")


def _at(value):
    try:
        at = datetime.fromisoformat(str((value or {}).get("at") or ""))
        return at if at.tzinfo else at.replace(tzinfo=TZ)
    except ValueError:
        return None


def ask(root, now=None):
    now = now or datetime.now(TZ)
    from . import worktime
    st = _state(root)
    try:
        last = _at(st.get(KEY))
        if last and timedelta(0) <= now - last < timedelta(seconds=GAP):
            return {"ok": False, "wait": GAP - int((now - last).total_seconds()), "at": last.isoformat(timespec="seconds")}
        from .itemstore import rows as local_rows
        try:
            count = len(local_rows(root))
        except Exception:
            count = None
        st.set(KEY, {"at": now.isoformat(timespec="seconds"), "items": count})
        st.set("meeting_watch:last_search", None)   # meetings: look for finished ones now, not on their own pace
    finally:
        st.close()
    worktime.touch(root, now)   # the owner is here: after hours too, everything runs for a while
    ASKED.set()
    return {"ok": True, "at": now.isoformat(timespec="seconds")}


def active(state, now=None):
    at = _at(state.get(KEY))
    now = now or datetime.now(TZ)
    return bool(at) and timedelta(0) <= now - at < WINDOW


def view(root):
    st = _state(root)
    try:
        saved = st.get(KEY) or {}
    finally:
        st.close()
    out = {"at": saved.get("at") or ""}
    if saved.get("items") is not None:
        from .itemstore import rows as local_rows
        try:
            out["new"] = max(0, len(local_rows(root)) - int(saved["items"]))
        except Exception:
            pass
    return out

"""Errors the desktop page ran into, reported by the page itself: one line each in logs/debug.log, for whoever debugs
this computer. Where it broke, the message, the stack, the page version and the view; never an item's content.

The same error is written once per 10 minutes, and at most 30 lines a minute in all, so a page stuck in a loop cannot
fill the log."""
import threading
import time

from . import redact

_LOCK = threading.Lock()
_SEEN = {}
_TIMES = []
SAME_GAP = 600
PER_MINUTE = 30


def _one_line(value, limit):
    return " ".join(str(value or "").split())[:limit]


def record(root, body, now=None):
    """Write one report to logs/debug.log; returns False when it was a repeat, rate-limited or empty."""
    now = time.time() if now is None else now
    b = body if isinstance(body, dict) else {}
    where, message = _one_line(b.get("where"), 80), _one_line(b.get("message"), 300)
    frames = [line.strip() for line in str(b.get("stack") or "")[:3000].splitlines() if line.strip()][:12]
    if not (message or frames):
        return False
    key = (where, message, frames[0] if frames else "")
    with _LOCK:
        if key in _SEEN and now - _SEEN[key] < SAME_GAP:
            return False
        _TIMES[:] = [t for t in _TIMES if now - t < 60]
        if len(_TIMES) >= PER_MINUTE:
            return False
        _TIMES.append(now)
        _SEEN[key] = now
        if len(_SEEN) > 500:
            for old in sorted(_SEEN, key=_SEEN.get)[:250]:
                del _SEEN[old]
    tab = _one_line(b.get("tab"), 20)
    redact.debug(
        f"[client-error] where={where or '-'} page={_one_line(b.get('page'), 40) or '-'} view={_one_line(b.get('view'), 20) or '-'}"
        f"{' tab=' + tab if tab else ''} item_open={'yes' if b.get('detail') else 'no'} message={message or '-'}"
        f" stack={' | '.join(frames) or '-'} agent={_one_line(b.get('agent'), 160) or '-'}",
        root,
    )
    return True

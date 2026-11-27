"""Which AI on this computer cannot be used right now, why, and until when.

A run that fails because the subscription's limit is used up, the sign-in expired or the key is wrong says so in what
the program printed (engines.diagnose). That is kept here per AI, so that:
- the owner is told plainly (「本机 Claude 的额度用完了，21:30 恢复」), not 「自动修复中」;
- nothing more is sent to that AI until the limit is over (it would only fail again), and it goes on by itself then;
- the next answer from that AI clears it.
"""
from datetime import datetime, timedelta
from pathlib import Path

from . import thread as conversation
from .timeutil import TZ

KEY = "engine_down"
BLOCKING = {"quota", "rate", "login", "key", "balance"}   # nothing goes through this AI until it is over or fixed


class Down(Exception):
    """This AI cannot be used now (its limit is used up, its sign-in expired …): stop sending it work."""
WAIT_UNKNOWN = timedelta(minutes=30)   # a limit that does not say when it is over: try again after this
WAIT_RATE = timedelta(minutes=5)


def _now():
    return datetime.now(TZ)


def _all(root):
    return dict(conversation.setting(Path(root), KEY, None) or {})


def mark(root, name, diag):
    """Remember that this AI failed for a reason that stops everything sent to it. Other failures are not kept."""
    if not name or diag.get("kind") not in BLOCKING:
        return None
    until = diag.get("until") or ""
    if not until and diag["kind"] in ("quota", "rate"):
        until = (_now() + (WAIT_RATE if diag["kind"] == "rate" else WAIT_UNKNOWN)).isoformat(timespec="minutes")
    entry = {"kind": diag["kind"], "text": diag["text"], "until": until, "at": _now().isoformat(timespec="seconds")}
    data = _all(root)
    data[name] = entry
    conversation.set_setting(Path(root), KEY, data)
    return entry


def clear(root, name):
    data = _all(root)
    if data.pop(name, None) is not None:
        conversation.set_setting(Path(root), KEY, data)


def active(root):
    """{name: entry} for the AIs that cannot be used now. A limit whose time has come is over (the next run tries)."""
    out = {}
    for name, entry in _all(root).items():
        until = entry.get("until")
        if until:
            try:
                if datetime.fromisoformat(until) <= _now():
                    continue
            except ValueError:
                pass
        out[name] = entry
    return out


def down(root, name):
    return active(root).get(name)

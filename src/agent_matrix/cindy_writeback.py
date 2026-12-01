"""「待写回 Cindy」for the daily tidy-up: the scheduler calls flush(root) every few minutes while the tidy-up is on.

What the owner said about a project goes into Cindy's memory for that folder by a 「记到 memory:」 message in their own
Cindy conversation there (nativemem). Those notes wait here, so nothing lands in the middle of the owner's work: each
flush sends, per folder, the waiting notes as one message, only when that conversation is idle; the rest waits for the
next call. Claude's memory files are written at once elsewhere and never wait here.
"""


def flush(root) -> int:
    """Send what waits for Cindy, one message per folder, to conversations that are idle now; never waits for one.
    Returns how many notes are still waiting (0: all sent, or none were waiting)."""
    from . import nativemem
    report = nativemem.flush_cindy(root)
    return sum(int(r.get("count") or 0) for r in report if r.get("waiting"))

"""整理时段：复盘整理类的后台作业每天集中做一轮，白天不做。

单次复盘看不出什么，也费额度、打扰人。所以从你的反馈里学规矩（learn）、提炼记忆模板（catalog）、认识身边的人（people）、
整理记忆（tidy）这些自动整理，以及本机各 AI 资料的索引刷新、待写回 Cindy 的项目记忆，平时都不做：新东西照旧记着
（各自的 due 判断看得到），留到整理时段一起处理。

    每天一轮   到了整理时间（默认跟着「运行时间」的下班时间），小清空闲时开始：你这会儿没在用小清，也没有你的事正在做。
              电脑关着错过了，下次开机后第一次空闲时补做；一轮开始后一直做完，不再看空不空闲。
    每周一轮   一周里的一天（默认周五）的这一轮顺带深度整理：记忆模板（catalog）在这一轮重新提炼；没做成的，之后每一轮再试。
    立即整理   记忆页的按钮：现在就做一轮，不等时间、不看空闲。

马上生效、不等整理时段的：你明确说的规矩、在记忆页亲手改的、对某一类交付写法的明确纠正（这些按句精准修改的路径不经过这里），
以及你明确要 AI 去做的（认识你、整理项目和版本、写某一个人、重新整理某类模板）。急事（会后提取待办、消息监听、事项执行）不受影响。

一轮做完后，第二天第一次打开小清，小清在对话里说一次这一轮改了哪些记忆，每条都能撤销；什么都没改就不说。
立即整理的一轮，做完就说。

    get(root) / choose(root, at=, deep_day=)   设置 → 运行时间 里的整理时间
    slot(root, now)                最近一次到点的整理时间（≤ now）
    due(root, now)                 这一轮还没做（或点了立即整理）
    on(root, now, busy)            现在可以做整理：一轮已经开始，或该做了而且空闲
    started(root, now) / start(root, now) / finish(root, now)
    ask(root)                      立即整理
    hooks(root, now)               这一轮里还要做的其它事：本机 AI 资料的索引、待写回 Cindy（后台监听程序每 5 分钟调一次）
    summary_message(root, now)     第二天第一次打开时小清要说的话（取出就清掉），没有就 None
    mark_undone(root, messages)    对话里那几条，已经撤销的标上
"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import threading

from . import thread as conversation, worktime
from .timeutil import TZ

KEY = "tidy_schedule"
DEFAULT = {"at": "", "deep_day": 4}                # 整理时间 "" = 跟着下班时间；周五深度整理
QUIET = ("learn", "catalog", "people", "tidy")     # 平时不做、留到整理时段的作业（drive 的作业种类）
IDLE_MINUTES = 10                                  # 你在这么久之内用过小清：还不算空闲
LONGEST = timedelta(hours=6)                       # 一直没说做完的一轮，过了这么久就算结束
SETTLE = timedelta(hours=1)                        # 开始这么久后，没有作业还开着就算做完（没有 AI 接的那几种不拖着它）
SHOWN = 12                                         # 小清在对话里最多列出几条
MORNING = 5                                        # 「第二天」从早上 5 点算起
DAY = "一二三四五六日"

STARTED, DONE, DEEP_DONE, LAST, LAST_AT = "tidy:started", "tidy:done", "tidy:deep_done", "tidy:last_round", "tidy:last_at"
ASKED, ASKED_DONE, SUMMARY, HOOKS = "tidy:asked", "tidy:asked_done", "tidy:summary", "tidy:hooks"


def _now(now=None):
    return now or datetime.now(TZ)


def _iso(at):
    return at.isoformat(timespec="seconds")


def _when(value):
    try:
        at = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=TZ)


def _get(root, key, default=None):
    return conversation.setting(Path(root), key, default)


# ---- 整理时间（设置 → 运行时间） ---------------------------------------------------------------------------------

def get(root):
    """{"at": 自己选的整理时间（"" = 跟着下班时间）, "time": 实际用的, "follows_end", "deep_day", "deep_label", "text"}"""
    saved = _get(root, KEY, None) or {}
    at = worktime._hm(saved.get("at"), "") if saved.get("at") else ""
    deep = saved.get("deep_day", DEFAULT["deep_day"])
    deep = int(deep) if str(deep).isdigit() and 0 <= int(deep) <= 6 else DEFAULT["deep_day"]
    time = at or worktime.get(root)["end"]
    return {"at": at, "time": time, "follows_end": not at, "deep_day": deep, "deep_label": "周" + DAY[deep],
            "text": f"每天 {time}{'（下班后）' if not at else ''}整理一次，周{DAY[deep]}深度整理"}


def choose(root, *, at=None, deep_day=None):
    cur = {k: v for k, v in (_get(root, KEY, None) or {}).items() if k in DEFAULT}
    if at is not None:
        if str(at).strip() in ("", "end"):
            cur["at"] = ""
        elif not worktime._hm(at, None):
            raise ValueError("整理时间写成 19:00 这样。")
        else:
            cur["at"] = worktime._hm(at, None)
    if deep_day is not None:
        if not (str(deep_day).isdigit() and 0 <= int(deep_day) <= 6):
            raise ValueError("深度整理要选一周里的一天。")
        cur["deep_day"] = int(deep_day)
    conversation.set_setting(Path(root), KEY, cur)
    return get(root)


def slot(root, now=None):
    """最近一次到点的整理时间（≤ now）。"""
    now = _now(now)
    h, m = map(int, get(root)["time"].split(":"))
    today = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return today if now >= today else today - timedelta(days=1)


def deep_slot(root, now=None):
    """最近一次深度整理日的整理时间（≤ now）。"""
    s = slot(root, now)
    return s - timedelta(days=(s.weekday() - get(root)["deep_day"]) % 7)


def next_slot(root, now=None):
    return slot(root, now) + timedelta(days=1)


# ---- 一轮 ------------------------------------------------------------------------------------------------------

def asked(root):
    """点了立即整理、还没做完。"""
    a, d = _when(_get(root, ASKED, "")), _when(_get(root, ASKED_DONE, ""))
    return bool(a) and (not d or a > d)


def ask(root, now=None):
    """立即整理：现在就做一轮（不等整理时间，也不看空不空闲）。"""
    conversation.set_setting(Path(root), ASKED, _iso(_now(now)))


def due(root, now=None):
    """这一次的整理还没做：到点以后没做过（错过的晚一点补），或者点了立即整理。
    第一次（刚装好或刚升级到这一版）：今天还没到整理时间，就从今天的整理时间开始，不在白天补做；已经过了，今晚照常做。"""
    done = _when(_get(root, DONE, ""))
    latest = slot(root, now)
    if not done:
        done = latest if latest.date() < _now(now).date() else latest - timedelta(days=1)
        conversation.set_setting(Path(root), DONE, _iso(done))
    return asked(root) or done < latest


def started(root, now=None):
    """正在做的一轮，没有就 None（做了太久没说做完的，算结束）。"""
    st = _get(root, STARTED, None)
    at = _when((st or {}).get("at"))
    if not at or _now(now) - at > LONGEST:
        return None
    return st


def owner_idle(root, now=None):
    at = _when(_get(root, worktime.TOUCH, ""))
    return not at or _now(now) - at >= timedelta(minutes=IDLE_MINUTES)


def on(root, now=None, busy=False):
    """现在可以做整理吗：一轮已经开始；或者该做了，而且小清空闲（你这会儿没在用它，也没有你的事在做——busy 由调用方
    说）；点了立即整理就不看空闲。"""
    if started(root, now):
        return True
    if not due(root, now):
        return False
    return asked(root) or (owner_idle(root, now) and not busy)


def start(root, now=None):
    """开始一轮（已经开始就原样返回）：这一轮对应哪一次整理时间、是不是包括每周的深度整理、从什么时候开始。"""
    st = started(root, now)
    if st:
        return st
    now = _now(now)
    ds, deep_done = deep_slot(root, now), _when(_get(root, DEEP_DONE, ""))
    manual = asked(root)
    st = {"slot": _iso(slot(root, now)), "at": _iso(now), "deep": not deep_done or deep_done < ds, "deep_slot": _iso(ds),
          "manual": manual, "id": ("manual:" + _iso(now)) if manual else _iso(slot(root, now)), "from_id": _last_change(root)}
    conversation.set_setting(Path(root), STARTED, st)
    return st


def checked(root, kinds):
    """这一轮里这几种作业已经没有要做的了（drive 说）。"""
    st = _get(root, STARTED, None)
    if not st or not kinds:
        return
    got = sorted({*(st.get("checked") or ()), *kinds} & set(QUIET))
    if got != sorted(st.get("checked") or ()):
        conversation.set_setting(Path(root), STARTED, {**st, "checked": got})


def finish(root, now=None):
    """这一轮做完了：记下做过了；这一轮改了记忆就留给小清明天说（还没说的上一轮一起说）。返回改了几条。"""
    st = _get(root, STARTED, None)
    if not st:
        return 0
    now = _now(now)
    values = {STARTED: None, LAST: st.get("id") or st["slot"], LAST_AT: _iso(now), DONE: max(st["slot"], _get(root, DONE, "") or "", key=lambda v: _when(v) or datetime.min.replace(tzinfo=TZ))}
    if st.get("deep"):
        values[DEEP_DONE] = st["deep_slot"]
    if st.get("manual"):
        values[ASKED_DONE] = _iso(now)
    ids = [c["id"] for c in changes(root, after=st.get("from_id", 0))]
    if ids:
        old = _get(root, SUMMARY, None) or {}
        values[SUMMARY] = {"from": old.get("from") or st["at"], "to": _iso(now), "ids": sorted({*old.get("ids", []), *ids}),
                           "manual": bool(st.get("manual")) and not old}
    conversation.set_settings(Path(root), values)
    return len(ids)


def _last_change(root):
    from . import db as database
    con = database.open(root, "xinxiang")
    try:
        return int(con.execute("SELECT COALESCE(MAX(id), 0) FROM memory_updates").fetchone()[0] or 0)
    finally:
        con.close()


def changes(root, *, after=None, ids=None):
    """AI 自己改的记忆（经验库、关于你、记忆模板），和「记忆 → 近期自动记录」是同一份，每条都能撤销：after 之后记下的
    （一轮开始时记下的位置），或指定的几条。"""
    from . import db as database
    from .tidy import LABEL
    con = database.open(root, "xinxiang")
    try:
        if ids is not None:
            marks = ",".join("?" * len(ids)) or "NULL"
            rows = con.execute(f"SELECT id, kind, content, data, status FROM memory_updates WHERE id IN ({marks}) ORDER BY id",
                               list(ids)).fetchall()
        else:
            rows = con.execute("SELECT id, kind, content, data, status FROM memory_updates WHERE id>? "
                               "AND status IN ('used','undone') AND kind IN ('memory','profile','spec','template') ORDER BY id",
                               (int(after or 0),)).fetchall()
    finally:
        con.close()
    out = []
    for i, kind, content, data, status in rows:
        try:
            auto = json.loads(data).get("_auto")
        except ValueError:
            auto = False
        if auto:
            text = " · ".join(p.strip() for p in str(content).strip().strip("|").split("|")) if kind == "profile" else str(content)
            out.append({"id": i, "label": LABEL.get(kind, kind), "text": " ".join(text.split()), "undone": status == "undone"})
    return out


# ---- 第二天第一次打开时，小清说一次 ----------------------------------------------------------------------------------

def summary_message(root, now=None):
    """要在小清对话里说的话（{text, model, actions}），说一次就清掉；还不到时候（做完的第二天）或没改什么就 None。
    立即整理的一轮做完就说。已经撤销的不再列。"""
    sm = _get(root, SUMMARY, None)
    if not sm:
        return None
    now, to = _now(now), _when(sm.get("to"))
    if not sm.get("manual") and to and now < morning_after(to):
        return None
    conversation.set_setting(Path(root), SUMMARY, None)
    live = [c for c in changes(root, ids=sm.get("ids") or []) if not c["undone"]]
    if not live:
        return None
    night = to and (to.hour >= 17 or to.hour < MORNING)
    when = ("刚才" if sm.get("manual") else "上次" if not to else
            ("昨晚" if night else "昨天") if morning_after(to).date() == now.date() else f"{to.month} 月 {to.day} 日")
    rest = len(live) - SHOWN
    text = (f"{when}整理记忆，改了 {len(live)} 条，都已经生效；哪条不对，点「撤销」就恢复原样。"
            + (f"这里列了 {SHOWN} 条，其余 {rest} 条在「记忆 → 近期自动记录」里。" if rest > 0 else ""))
    actions = [{"ok": True, "text": f"{c['label']}：{c['text'][:160]}", "undo": {"memory": c["id"]}} for c in live[:SHOWN]]
    return {"from": "xiaobo", "text": text, "model": "整理记忆", "kind": "tidy_summary", "actions": actions}


def morning_after(at):
    """第二天早上：一轮在 at 做完，从这时起打开小清就说（半夜做完的，当天早上就算第二天）。"""
    day = at if at.hour < MORNING else at + timedelta(days=1)
    return day.replace(hour=MORNING, minute=0, second=0, microsecond=0)


def mark_undone(root, messages):
    """对话里列出的记忆改动，已经撤销的标上（按钮换成「已撤销」）。"""
    ids = [a["undo"]["memory"] for m in messages for a in (m.get("actions") or [])
           if isinstance(a, dict) and isinstance(a.get("undo"), dict) and a["undo"].get("memory")]
    if not ids:
        return messages
    try:
        gone = {c["id"] for c in changes(root, ids=ids) if c["undone"]}
    except Exception:
        return messages
    for m in messages:
        for a in m.get("actions") or []:
            if isinstance(a, dict) and isinstance(a.get("undo"), dict) and a["undo"].get("memory") in gone:
                a["undone"] = True
    return messages


# ---- 这一轮里还要做的其它事 ---------------------------------------------------------------------------------------

def _aisources(root):
    from . import aisources
    aisources.start(root)
    return 0


def _cindy_writeback(root):
    """待写回 Cindy 的项目记忆（hyperlist-domain 的 cindy_writeback.flush：合成一条「记到 memory:」，目标会话空闲就发；
    返回还没发出去的条数）。还没有这个模块时什么都不做。"""
    try:
        from . import cindy_writeback
    except ImportError:
        return 0
    return int(cindy_writeback.flush(root) or 0)


HOOK_LIST = [("aisources", _aisources), ("cindy_writeback", _cindy_writeback)]   # 「量和改」（improve）由后台监听程序加进来（extra）
_RUNNING = set()
_LOCK = threading.Lock()


def index_empty(root):
    """本机 AI 资料的索引还一条都没有（第一次建）：这时不等整理时段。"""
    from . import db as database
    try:
        con = database.open(root, "aisources")
        try:
            return not con.execute("SELECT 1 FROM files LIMIT 1").fetchone()
        finally:
            con.close()
    except Exception:
        return True


def _round(root, now=None):
    """这一轮的记号：正在做的一轮；做完了就是刚做完的那轮（到下一次整理时间为止）；该做还没开始就是 ""。"""
    st = started(root, now)
    if st:
        return st.get("id") or st["slot"]
    return "" if due(root, now) else (_get(root, LAST, "") or "")


def hook_due(root, name, now=None):
    """这件事这一轮还没做完：整理时段开始后（或点了立即整理），到下一次整理时间之前，做到它说没有剩下的为止。"""
    mark = _round(root, now)
    if not mark:
        return False
    done = (_get(root, HOOKS, None) or {}).get(name) or {}
    return done.get("round") != mark or done.get("left", 0) > 0


def hooks(root, now=None, wait=False, extra=()):
    """后台监听程序每 5 分钟调一次：一轮开始后，把这一轮的其它事各做一次（还有剩下的下次再做）。各在自己的线程里，
    一件出错不影响别的。本机 AI 资料的索引还没建过时，不等整理时段先建。返回这次开始做的名字。
    extra：调用方加的 (名字, 函数)，比如「量和改」（improve.tidy_hook，它要请 AI 回放，在执行层）。"""
    began = []
    mark = _round(root, now)
    for name, fn in [*HOOK_LIST, *extra]:
        first_index = name == "aisources" and index_empty(root)
        if not first_index and not hook_due(root, name, now):
            continue
        with _LOCK:
            if name in _RUNNING:
                continue
            _RUNNING.add(name)

        def go(name=name, fn=fn, first_index=first_index):
            left = 0
            try:
                left = fn(root)
            except Exception as exc:
                left = 1
                try:
                    from . import activity
                    activity.swallowed(root, f"tidytime.{name}", exc)
                except Exception:
                    pass
            finally:
                if not first_index and mark:
                    table = dict(_get(root, HOOKS, None) or {})
                    table[name] = {"round": mark, "left": max(0, int(left or 0)), "at": _iso(_now())}
                    conversation.set_setting(Path(root), HOOKS, table)
                with _LOCK:
                    _RUNNING.discard(name)

        t = threading.Thread(target=go, daemon=True, name=f"tidy-{name}")
        t.start()
        if wait:
            t.join(30)
        began.append(name)
    return began


def view(root, now=None):
    """设置和记忆页要的：整理时间、上次什么时候做的、下一次什么时候、是不是正在做。"""
    now = _now(now)
    out = get(root)
    out.update(running=bool(started(root, now)), asked=asked(root), last=_get(root, LAST_AT, "") or "",
               next=_iso(next_slot(root, now) if not due(root, now) else slot(root, now)))
    return out

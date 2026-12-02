"""异常 is what only the owner can mend. Everything else is mended before it is ever shown.

When a step keeps failing (activity.failures; one failure followed by a retry is not even looked at):

1. A known cause (CAUSES, read from the reason it failed with) is mended the program's own way: tried again on the next
   round, the command-line tool installed again, the backup sent again, the AI that stands in when one runs out
   (wakeup.py). These need nobody.
2. An unknown cause is handed to an AI on its own — the same path as 「让 AI 去修」: a 小清 conversation is opened with
   the reason, the log lines and where in the code, the AI looks into it and mends what it can (a change to the program
   becomes an item for an AI, as usual; writes to the outside wait for approval, as always). Once per cause a day, three
   a day at most; one that did not work is not tried again that day. The owner can read it there; nothing pops up.
3. Mended (the step works again): one line in that 小清 conversation, 「刚才 X 出了问题，已经修好：…」. Not an 异常.
4. Only what the owner must do — sign in, give a permission, pay, allow something on the computer, paste a token, scan a
   code, decide — is an 异常, and each says what happened, what to do, and has one button that does it. An AI that
   looked and could not mend it says what it found and why only the owner can.

Every place that writes a failure the owner could see is registered in PRODUCERS with what is done about it;
tests/test_autofix.py fails when a new one is not.
"""
from datetime import datetime, timedelta
import re

AI_PER_CAUSE_PER_DAY = 1
AI_PER_DAY = 3
STATE = "autofix"   # state.db: {"tried": {key: at}, "ai": [{key, day, cid, at}], "mending": {key: {...}}}

# Known causes, read from the reason a step failed with (the first that matches decides, whatever step it came from).
# level: "self" — the step tries again by itself; "builtin" — the program mends it (fix); "owner" — only the owner can:
# what happened, what to do, and the button that does it ("tab:<设置页>" opens that page; "recover" restarts the background).
CAUSES = [
    {"key": "feishu-auth", "level": "owner",
     "match": r"飞书机器人授权不可用|user_needs_refresh|need_user_authorization|飞书.{0,6}授权.{0,6}(?:失效|过期|不可用)|飞书登录过期|（9999166[89]）|（99991677）",
     "what": "飞书授权失效了", "do": "重新授权一次飞书，会议、聊天和任务才读得到", "button": ("tab:tool", "去重新授权")},
    {"key": "feishu-scope", "level": "owner",
     "match": r"no_permission|missing_scope|permission denied|没有权限|无权限|权限不足|少了权限|\bforbidden\b",
     "what": "飞书少了权限", "do": "给超级清单补上缺的飞书权限（在浏览器里点同意）", "button": ("tab:tool", "去补权限")},
    {"key": "ai-login", "level": "owner",
     "match": r"没登录|未登录|重新登录|login required|not logged in|unauthori[sz]ed|invalid.?api.?key|key 失效|token.{0,20}(?:过期|expired|invalid)",
     "what": "AI 引擎要重新登录", "do": "在「AI 引擎」里重新登录，或者填一个新的 Key", "button": ("tab:ai", "去重新登录")},
    {"key": "port", "level": "owner", "match": r"被别的程序占用",
     "what": "超级清单的端口被别的程序占着", "do": "关掉占着这个端口的程序，再重启超级清单", "button": ("recover", "重启超级清单")},
    {"key": "quota", "level": "builtin", "fix": "standin", "match": r"额度|quota|余额|insufficient|usage limit",
     "what": "AI 的额度用完了", "how": "按设置换用顶班的 AI；没选顶班时，顶部的卡片让你一键换"},
    {"key": "cli", "level": "builtin", "fix": "reinstall-lark",
     "match": r"command not found|找不到.{0,6}lark-cli|lark-cli.{0,12}(?:不存在|没装|未安装|not found)|No such file or directory[^\n]{0,80}lark-cli",
     "what": "飞书命令行工具坏了", "how": "用工具箱重新装了一遍"},
    {"key": "busy", "level": "self", "match": r"已有实例正在执行|MatrixBusy",
     "what": "上一轮还没做完", "how": "这一轮跳过，下一轮接着做"},
    {"key": "transient", "level": "self", "match": r"（(?:timeout|transport|network|storage|429|500|502|503|504)）|网络不稳|bad gateway|service unavailable|timed? ?out",
     "what": "飞书或网络临时不稳", "how": "下一轮自动重试"},
]

# Every place that writes a failure (activity.log status="failed", or a ⚠ system message): the file, a piece of its title as
# written in the code, and what is done about it when no cause above says more. level as above, plus "ai" — handed to an
# AI on its own. One that is the owner's carries what to do and its button.
PRODUCERS = [
    {"file": "app.py", "marker": "被别的程序占用", "level": "owner", "what": "超级清单的端口被别的程序占着",
     "do": "关掉占着这个端口的程序，再重启超级清单", "button": ("recover", "重启超级清单")},
    {"file": "chat_review.py", "marker": "聊天 {args.command} 出错", "level": "ai"},
    {"file": "drive.py", "marker": "待办入表没成功", "level": "builtin", "fix": "next-round", "how": "跳过这条坏数据，下一轮接着入表"},
    {"file": "drive.py", "marker": "：没做成", "level": "builtin", "fix": "next-round", "how": "30 分钟后自动再做一次"},
    {"file": "feishu.py", "marker": "status=\"failed\", ref=key", "level": "builtin", "fix": "next-round", "how": "发送失败的消息下一轮再发"},
    {"file": "listen.py", "marker": "实时事件处理出错", "level": "ai"},
    {"file": "listen.py", "marker": "后台定时任务出错", "level": "ai"},
    {"file": "meeting_review.py", "marker": "会议经历没存进记忆", "level": "ai"},
    {"file": "meeting_watch.py", "marker": "会议逐字稿没拿到", "level": "self", "how": "飞书生成逐字稿后自动接着提取"},
    {"file": "meeting_watch.py", "marker": "会议 {args.command} 出错", "level": "ai"},
    {"file": "monitor.py", "marker": "主动层出错", "level": "ai"},
    {"file": "monitor.py", "marker": "面板整理事项时出错", "level": "ai"},
    {"file": "monitor.py", "marker": "面板读 AI 员工状态出错", "level": "ai"},
    {"file": "prework.py", "marker": "代做 {args.command} 出错", "level": "ai"},
    {"file": "reply.py", "marker": "回复处理（{args.command}）出错", "level": "ai"},
    {"file": "scheduled.py", "marker": "定时任务 {args.job} 出错", "level": "ai"},
    {"file": "worker.py", "marker": "领活出错", "level": "ai"},
    {"file": "worker.py", "marker": "出错\", detail=str(exc)[:300]", "level": "ai"},
    {"file": "worker.py", "marker": "AI 员工停下了", "level": "builtin", "fix": "restart", "how": "后台自动重启，Codex 先顶上"},
    # ⚠ system messages
    {"file": "drive.py", "marker": "没做成", "level": "builtin", "fix": "next-round", "how": "30 分钟后自动再做一次（和运行日志里那条是同一件）"},
    {"file": "itemstore.py", "marker": "备份有一条没写进去", "level": "builtin", "fix": "retry-backup", "how": "备份自动重试"},
    {"file": "monitor.py", "marker": "没检查会议和事项了", "level": "builtin", "fix": "restart", "how": "后台自动重启，Codex 先顶上"},
    {"file": "wakeup.py", "marker": "叫不醒", "level": "owner", "what": "交给别的 AI 的活没人接",
     "do": "选一个本机顶上的 AI，它不来时就由这个 AI 先做", "button": ("tab:work", "去选顶班的 AI")},
]

# The step a failure's title comes from → its producer (titles as logged, not as written in the code).
TITLE_TO_PRODUCER = [
    (r"被别的程序占用", "被别的程序占用"), (r"^聊天 \w+ 出错", "聊天 {args.command} 出错"), (r"待办入表没成功", "待办入表没成功"),
    (r"：没做成$", "：没做成"), (r"^实时事件处理出错", "实时事件处理出错"), (r"^后台定时任务出错", "后台定时任务出错"),
    (r"^会议经历没存进记忆", "会议经历没存进记忆"), (r"^会议逐字稿没拿到", "会议逐字稿没拿到"), (r"^会议 \w+ 出错", "会议 {args.command} 出错"),
    (r"^主动层出错", "主动层出错"), (r"^面板整理事项时出错", "面板整理事项时出错"), (r"^面板读 AI 员工状态出错", "面板读 AI 员工状态出错"),
    (r"^代做 \w+ 出错", "代做 {args.command} 出错"), (r"^回复处理（\w+）出错", "回复处理（{args.command}）出错"),
    (r"^定时任务 \S+ 出错", "定时任务 {args.job} 出错"), (r"领活出错$", "领活出错"), (r"处理「.*」出错$", "出错\", detail=str(exc)[:300]"),
    (r"^AI 员工停下了", "AI 员工停下了"),
]


def _producer(title):
    marker = next((m for pattern, m in TITLE_TO_PRODUCER if re.search(pattern, str(title or ""))), None)
    return next((p for p in PRODUCERS if p["marker"] == marker), None)


def classify(failure):
    """What is done about one failure (an activity.failures entry): {level, key, what, do, button, how, fix}."""
    from . import activity
    why = f"{failure.get('why') or ''}"
    if failure.get("what") == "飞书授权失效":
        why += " 飞书机器人授权不可用"
    if failure.get("what") == "飞书暂时连不上":
        why += " 网络不稳"
    for c in CAUSES:
        if re.search(c["match"], why, re.I) or (c["key"] == "transient" and activity.is_transient(why)):
            return {**c, "key": c["key"]}
    p = _producer(failure.get("title") or failure.get("what")) or {"level": "ai"}
    return {**p, "key": "step:" + str(failure.get("what") or failure.get("title") or "")[:40]}


# ---- what the page shows ------------------------------------------------------------------------------------------

def troubles(root, hours=3):
    """The 异常 the owner must act on: [{plain, what, do, button, why, log, ..., ai}] — nothing else. One the AI looked at and
    could not mend carries what it found."""
    from . import activity
    st = _state(root)
    out = []
    for f in activity.failures(root, hours):
        c = classify(f)
        ai = next((a for a in reversed(st["ai"]) if a["key"] == c["key"] and a.get("verdict") == "owner"), None)
        tried = [a for a in st["ai"] if a["key"] == c["key"] and a["day"] == _now().date().isoformat()]
        stuck = (c["level"] == "ai" and not ai and tried and c["key"] not in st["mending"] and f.get("count", 0) >= 4)
        if c["level"] != "owner" and not ai and not stuck:
            continue   # mended by the program or an AI, or being mended: not the owner's
        if stuck:   # the AI had its go today and it still fails: the owner can let it go again
            c = {**c, "do": "AI 今天修过一次，还是没好；可以让它再修一次", "button": ("aifix", "让 AI 再修一次")}
        button = c.get("button") or _button_for(ai.get("found") if ai else "")
        out.append({**f, "plain": c.get("what") or activity.plain_title(f.get("title") or f.get("what"), f.get("ref")),
                    "do": (ai or {}).get("do") or c.get("do") or "", "fix": button[0], "fix_label": button[1], "owner": True,
                    "ai_found": (ai or {}).get("found") or "", "ai_cid": (ai or {}).get("cid") or "", "kind": c["key"]})
    return out


def _button_for(text):
    """The button for what an AI found only the owner can do, from the words it used."""
    for c in CAUSES:
        if c["level"] == "owner" and re.search(c["match"], str(text or ""), re.I):
            return c["button"]
    return ("xiaobo", "看 AI 查到了什么")


# ---- mending, in the background --------------------------------------------------------------------------------------

def _now():
    from .timeutil import TZ
    return datetime.now(TZ)


def _state(root):
    from .state import State
    from pathlib import Path
    st = State(Path(root) / "state/state.db")
    try:
        data = st.get(STATE) or {}
    finally:
        st.close()
    return {"tried": data.get("tried") or {}, "ai": data.get("ai") or [], "mending": data.get("mending") or {}}


def _save(root, data):
    from .state import State
    from pathlib import Path
    st = State(Path(root) / "state/state.db")
    try:
        st.set(STATE, {**data, "ai": data["ai"][-60:]})
    finally:
        st.close()


def fix_builtin(root, config, fix):
    """Run one of the program's own fixes. Returns what was done, in a few words, or "" when there is nothing to run now."""
    if fix == "reinstall-lark":
        from . import toolbox
        toolbox.ensure("lark-cli", "@larksuite/cli", configured=getattr(config, "lark_binary", "") or "",
                       native_path="@larksuite/cli/bin/lark-cli", label="飞书命令行")
        return "重新装了飞书命令行工具"
    if fix == "retry-backup":
        from . import itemstore
        n = itemstore.retry_failed(root)
        return f"重新备份了 {n} 条" if n else ""
    return ""   # next-round / standin / restart: the program already does these on its own


def tick(root, config, submit=None, now=None, ask=None):
    """One round: mend what is failing, the program's way or by an AI; say in 小清 what got mended. Returns what it did."""
    from . import activity
    now = now or _now()
    today = now.date().isoformat()
    st = _state(root)
    did = {"builtin": [], "ai": [], "mended": []}
    failing = {}
    for f in activity.failures(root):
        c = classify(f)
        failing[c["key"]] = (f, c)
        if c["level"] == "builtin" and c.get("fix"):
            last = st["tried"].get(c["key"], "")
            if last and last > (now - timedelta(hours=1)).isoformat():
                continue
            try:
                how = fix_builtin(root, config, c["fix"])
            except Exception as exc:
                how = ""
                activity.swallowed(root, "autofix." + c["fix"], exc)
            st["tried"][c["key"]] = now.isoformat()
            if how:
                st["mending"][c["key"]] = {"what": c.get("what") or f.get("title"), "how": how, "since": now.isoformat(), "cid": ""}
                did["builtin"].append(c["key"])
        elif c["level"] == "ai":
            if f.get("count", 0) < 2 or c["key"] in st["mending"] or not _ai_allowed(st, c["key"], today):
                continue   # once and tried again by itself / being mended / its go today is used
            cid = _hand_to_ai(root, config, f, c, submit=submit, ask=ask)
            if cid:
                st["ai"].append({"key": c["key"], "day": today, "cid": cid, "at": now.isoformat(), "title": f.get("title")})
                st["mending"][c["key"]] = {"what": activity.plain_title(f.get("title") or f.get("what"), f.get("ref")),
                                           "how": "AI 查过并修了", "since": now.isoformat(), "cid": cid}
                did["ai"].append(c["key"])
    for key, m in list(st["mending"].items()):
        _read_ai(root, st, key, m)
        if key not in failing:   # it works again: said once, where the owner can read it
            _say_mended(root, m)
            st["mending"].pop(key)
            did["mended"].append(key)
    _save(root, st)
    return did


def _ai_allowed(st, key, today):
    todays = [a for a in st["ai"] if a["day"] == today]
    return len(todays) < AI_PER_DAY and sum(1 for a in todays if a["key"] == key) < AI_PER_CAUSE_PER_DAY


AI_ASK = ("请帮我把这个问题修好（这是超级清单自动发起的，我没在看，不用问我）。先查清原因；能自己处理的直接处理，要改程序或数据的，"
          "按你平常的做法新建一件 AI 做的事项去改。修好了在最后单独写一行「结论：已修好」；修不了、只有我能做的（授权、登录、付费、"
          "开权限、填 token、扫码、做决定），最后单独写一行「需要你：要我做的那件事，一句话」，前面用大白话说清你查到了什么、为什么只能我来。")


def brief(failure, code=()):
    """What the AI is given: the same as 「让 AI 去修」 on the page."""
    from . import activity
    lines = [f"让 AI 去修：{activity.plain_title(failure.get('title') or failure.get('what'), failure.get('ref'))}", AI_ASK, "",
             f"原因（原文）：{failure.get('why') or ''}", f"时间：{str(failure.get('last') or '')[:16].replace('T', ' ')}，近 3 小时 {failure.get('count')} 次",
             f"相关：{failure.get('ref')}" if failure.get("ref") else "", "最近的记录：\n" + "\n".join(failure.get("log") or []) if failure.get("log") else "",
             f"相关代码（只读参考）：{'、'.join(code)}" if code else ""]
    return "\n".join(x for x in lines if x)


def _hand_to_ai(root, config, failure, cause, submit=None, ask=None):
    """Open a 小清 conversation for this failure and let the AI start on it. Returns the conversation id ("" when not)."""
    import uuid
    from . import activity
    code = next((t.get("code") for t in activity.troubles(root, hours=3) if t.get("what") == failure.get("what")), []) or []
    cid = uuid.uuid4().hex[:12]
    try:
        if ask is None:
            from . import xiaobo_chat
            ask = xiaobo_chat.ask
        ask(root, config, brief(failure, code), submit=submit, cid=cid)
    except Exception as exc:
        activity.swallowed(root, "autofix.ai", exc)
        return ""
    activity.log(root, "detect", f"自动交给 AI 修：{activity.plain_title(failure.get('title') or failure.get('what'), failure.get('ref'))}",
                 detail=str(failure.get("why") or "")[:300], status="ok", ref="xiaobo:" + cid)
    return cid


def _read_ai(root, st, key, m):
    """What the AI said at the end of its conversation: 「需要你：…」 makes it the owner's (shown, with what it found)."""
    if not m.get("cid"):
        return
    try:
        from . import xiaobo_chat
        said = [x for x in xiaobo_chat.messages(root, limit=20, cid=m["cid"]) if x.get("from") != "me"]
    except Exception:
        return
    text = str((said[-1] if said else {}).get("text") or "")
    need = re.search(r"需要你[:：]\s*(.+)", text)
    if need:
        for a in reversed(st["ai"]):
            if a["key"] == key and a.get("cid") == m["cid"]:
                a.update(verdict="owner", do=need.group(1).strip()[:120], found=text[: need.start()].strip()[-300:])
                break


def _say_mended(root, m):
    """「刚才 X 出了问题，已经修好」: one line in 小清 — in the AI's conversation when one mended it."""
    from . import xiaobo_chat
    words = f"刚才「{m.get('what')}」出了问题，已经修好：{m.get('how')}。"
    try:
        xiaobo_chat._append(root, {"from": "xiaobo", "sender": "system", "text": words}, m.get("cid") or None)
    except Exception:
        pass


LOOP_SECONDS = 300


def loop(root, path, server=None, stop=None):
    """The background round (listen): every five minutes, mend what keeps failing."""
    import time
    from . import activity
    from .config import load
    while not (stop and stop.is_set()):
        time.sleep(LOOP_SECONDS)
        try:
            submit = getattr(getattr(server, "commands", None), "submit", None)
            tick(root, load(path), submit=submit)
        except Exception as exc:
            activity.swallowed(root, "autofix.loop", exc)

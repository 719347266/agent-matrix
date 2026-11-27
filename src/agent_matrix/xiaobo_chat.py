"""和小波说话：本人在心响里直接跟管家小波聊。

问它（「今天有什么要我处理的」「#118 现在怎样了」），或者让它办事（「#118 先不做原型」「帮我记一件事」
「以后给老板看的文档都先讲用途」）。小波每次都带着本人手上的事、它写的计划和档案回答；本人明确要它做的，它去做，
做了什么写在回复下面。

    messages(root)                  这段对话（本人和小波，新的在后）
    ask(root, config, text, n=...)  本人说一句；小波在后台用本机的 AI 想好再回（马上开始，不等定时任务）
    thinking(root)                  小波在想吗（页面据此显示「小波在想…」）

一次只想一件；想的时候本人又说的话，想完接着回。同一天里是同一段对话，第二天重新开始（带上新的记忆）。
"""
from datetime import datetime
import json
from pathlib import Path
import re
import threading
import uuid

from .timeutil import TZ

TURN_MINUTES = 6
KEEP = 400
_LOCK = threading.Lock()
_RUNNING = {}


def _home(root):
    from .xiaobo import home
    return home(root)


def _log(root):
    return _home(root) / "对话.jsonl"


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def messages(root, limit=80):
    try:
        lines = _log(root).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def _append(root, msg):
    msg = {"id": uuid.uuid4().hex[:12], "at": _now(), **msg}
    path = _log(root)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(msg, ensure_ascii=False) + "\n")
    try:   # keep the file small: the AI's own conversation holds the rest
        lines = path.read_text(encoding="utf-8").splitlines()
        if len(lines) > KEEP * 2:
            path.write_text("\n".join(lines[-KEEP:]) + "\n", encoding="utf-8")
    except OSError:
        pass
    return msg


def _status_file(root):
    return _home(root) / "对话-状态.json"


def thinking(root):
    try:
        data = json.loads(_status_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not data.get("thinking"):
        return None
    try:   # a run that died long ago is not still thinking
        if (datetime.now(TZ) - datetime.fromisoformat(data["since"])).total_seconds() > (TURN_MINUTES + 2) * 60:
            return None
    except (KeyError, ValueError):
        return None
    return data


def _set_status(root, **data):
    _status_file(root).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def unanswered(root):
    """The owner's words since 小波 last answered."""
    out = []
    for m in messages(root, limit=KEEP):
        if m.get("from") == "xiaobo":
            out = []
        elif m.get("from") == "me":
            out.append(m)
    return out


def ask(root, config, text, n=None, submit=None, run=None):
    """The owner says something. 小波 starts at once in the background; what it says comes as a new message."""
    text = str(text or "").strip()[:4000]
    if not text:
        raise ValueError("说点什么吧。")
    msg = _append(root, {"from": "me", "text": text, **({"n": int(n)} if n else {})})
    key = str(Path(root).resolve())
    with _LOCK:
        if _RUNNING.get(key):
            return msg   # it is thinking about the last words: it answers these right after
        _RUNNING[key] = True
    worker = threading.Thread(target=_answer_all, args=(root, config, submit, run), daemon=True, name="xiaobo-chat")
    worker.start()
    return msg


def _answer_all(root, config, submit, run):
    key = str(Path(root).resolve())
    try:
        for _ in range(5):
            said = unanswered(root)
            if not said:
                break
            _set_status(root, thinking=True, since=_now())
            try:
                answer(root, config, said, submit=submit, run=run)
            except Exception as exc:   # never leave the owner without an answer
                from . import activity
                activity.swallowed(root, "xiaobo_chat.answer", exc)
                _append(root, {"from": "xiaobo", "text": f"刚才没想好（{str(exc)[:80]}）。再说一次试试？"})
    finally:
        _set_status(root, thinking=False, since=_now())
        with _LOCK:
            _RUNNING.pop(key, None)


# ---- what 小波 knows when it answers ----------------------------------------------------------------------------

def _one(v):
    return v[0] if isinstance(v, list) and v else v


def mentioned(rows, said):
    """Items the owner named (#118, 118) or opened 「问小波」 on."""
    numbers = {int(str(r.get("编号"))) for r in rows if str(r.get("编号") or "").isdigit()}
    out = []
    for m in said:
        if m.get("n"):
            out.append(int(m["n"]))
        out += [int(x) for x in re.findall(r"#?(\d{1,5})", str(m.get("text") or "")) if int(x) in numbers]
    return list(dict.fromkeys(out))[:4]


def context(root, said):
    """What 小波 reads with the owner's words: now, the owner, the open items with their plans, what waits on the owner,
    the 档案, and the items the owner named in detail."""
    from . import xiaobo, positioning, thread
    from .snapshot import _snapshot
    rows = [r for r in _snapshot(root).get("rows") or [] if not r.get("排除本人提醒")]
    now = datetime.now(TZ)
    week = "一二三四五六日"[now.weekday()]
    pos = positioning.get(root).get("text") or "没写"
    out = [f"## 现在\n- {now.strftime('%Y-%m-%d %H:%M')}（周{week}）\n- 本人主要做：{pos}"]
    judged = thread.judgments(root)
    lines, waits = [], []
    for r in sorted(rows, key=lambda r: int(str(r.get("编号") or 0)) if str(r.get("编号") or "").isdigit() else 0, reverse=True):
        st = _one(r.get("状态"))
        if st in ("完成", "取消"):
            continue
        n, who, due = r.get("编号"), _one(r.get("执行方")) or "", str(r.get("截止日") or "")[:10]
        plan = xiaobo.plan_of(root, r["record_id"]) or {}
        p = plan.get("plan") or {}
        tag = {"waiting": "计划等本人看", "ok": "有计划", "skipped": "没写出计划"}.get(plan.get("state"), "")
        line = f"- #{n} {str(r.get('标题') or '')[:30]} · {st} · {who}" + (f" · 截止 {due}" if due else "") + (f" · {tag}" if tag else "") \
            + (f"（{(p.get('project') or {}).get('name')}）" if p.get("project") else "")
        lines.append(line)
        if st == "待验收" or plan.get("state") == "waiting" or (st == "待确认" and who != "别人") or (st == "卡住" and who == "AI"):
            waits.append(line)
    out.append("## 等本人的\n" + ("\n".join(waits[:20]) or "- 没有"))
    out.append("## 手上没做完的事（新的在前）\n" + ("\n".join(lines[:60]) or "- 没有"))
    talks = xiaobo.session_dirs(root, limit=12)
    if talks:
        out.append("## 本人和其它 AI 的会话（只读；要找以前聊过什么，就在对得上的 logs 里按关键词 grep，只看相关的几段）\n" +
                   "\n".join(f"- {t['ai']} · {t['folder']} · {t['count'] or ''} 个 · 最近 {t['latest']}　`{t['logs']}`" for t in talks))
    docs = xiaobo.dossiers(root)
    out.append("## 档案\n" + ("\n".join(f"- {d['name']}（{d['kind']}）：{d['summary'][:60]}　`{d['path']}`" for d in docs[:20]) or "- 还没有"))
    by_n = {int(str(r.get("编号"))): r for r in rows if str(r.get("编号") or "").isdigit()}
    from .eventbrief import build as brief
    history = thread.history(root)
    for n in mentioned(rows, said):
        r = by_n.get(n)
        if not r:
            continue
        part = [f"## #{n} 的详情"]
        plan = xiaobo.plan_of(root, r["record_id"]) or {}
        if isinstance(plan.get("plan"), dict):
            part.append(xiaobo.render(plan["plan"]))
        try:
            part.append(brief(root, r["record_id"], rows)[:3000])
        except Exception:
            pass
        talk = [m for m in (history.get(r["record_id"]) or {}).get("messages", []) if m.get("kind") != "step"][-6:]
        if talk:
            part.append("### 最近的对话\n" + "\n".join(f"- [{str(m.get('at') or '')[5:16]} {'本人' if m.get('from') == 'me' else m.get('driver') or 'AI'}] "
                                                   f"{str(m.get('text') or '')[:200]}" for m in talk))
        j = judged.get(r["record_id"])
        if j:
            part.append(f"- 判断：{j.get('decision')}　{j.get('reason') or ''}")
        out.append("\n\n".join(part))
    return "\n\n".join(out)


# ---- one turn --------------------------------------------------------------------------------------------------

def _folder(root):
    from .workenv import scratch
    return scratch(root, "xiaobo", "对话")   # outside the project: the code's own AGENTS.md is not 小波's


def _session(folder, Run):
    """Today's conversation goes on; a new day starts a new one (with the memory as it is now)."""
    day = folder / ".day"
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    thread_file = folder / Run.THREAD_FILE
    if not day.is_file() or day.read_text(encoding="utf-8").strip() != today:
        thread_file.unlink(missing_ok=True)
        day.write_text(today, encoding="utf-8")
        return None
    try:
        return thread_file.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def answer(root, config, said, submit=None, run=None):
    from . import promptfile
    from .engines import engine
    folder = _folder(root)
    Run = run or engine(root, "sort")
    thread = _session(folder, Run)
    reply_file = folder / "回复.json"
    reply_file.unlink(missing_ok=True)
    (folder / ".last.txt").unlink(missing_ok=True)
    words = "\n".join(f"- {m['text']}" for m in said)
    now = context(root, said)
    if thread:
        prompt = (f"本人刚说：\n{words}\n\n（下面是现在的情况，比之前的新）\n\n{now}\n\n"
                  "照之前的规矩回：写 `回复.json` 再结束。")
    else:
        from .drive import common_text
        from .library import memory_text
        from .memory import profile_text
        agents = (_home(root) / "AGENTS.md").read_text(encoding="utf-8") if (_home(root) / "AGENTS.md").is_file() else ""
        head = memory_text(root, str(folder)) + profile_text(root) + common_text(root)
        prompt = (agents + "\n\n" + head + "\n\n" + promptfile.read(root, "talk.md") +
                  f"\n\n---\n\n{now}\n\n---\n\n本人刚说：\n{words}")
    Run(config, folder, thread=thread, effort="medium", timeout_minutes=TURN_MINUTES).run(prompt)   # a conversation: quick answers
    try:
        data = json.loads(reply_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        text = (folder / ".last.txt").read_text(encoding="utf-8").strip() if (folder / ".last.txt").is_file() else ""
        data = {"say": text or "我这次没想好，再说一次？", "actions": []}
    done = apply(root, data.get("actions") or [], submit=submit, config=config)
    return _append(root, {"from": "xiaobo", "text": str(data.get("say") or "").strip()[:4000] or "好的。", "actions": done})


# ---- what 小波 does when the owner asks ------------------------------------------------------------------------

def _rid_of(root, n):
    from .snapshot import _snapshot
    return next((r["record_id"] for r in _snapshot(root).get("rows") or [] if str(r.get("编号")) == str(n)), None)


def apply(root, actions, submit=None, config=None):
    """Do what 小波 says the owner asked for; each one reports what happened, plainly. Unknown kinds are skipped."""
    out = []
    for a in actions[:6] if isinstance(actions, list) else []:
        if not isinstance(a, dict):
            continue
        kind = a.get("type")
        try:
            if kind == "command":
                text = " ".join(str(a.get("text") or "").split())[:500]
                if not re.match(r"^#?\d{1,5}\b", text):
                    raise ValueError("指令要以事项编号开头")
                if submit is None:
                    raise ValueError("现在发不了指令")
                submit({"kind": "cmd", "text": text.lstrip("#")})
                out.append({"ok": True, "text": f"已照办：{text}"})
            elif kind == "approve_plan":
                from . import xiaobo
                rid = _rid_of(root, a.get("n"))
                if not rid or not xiaobo.approve(root, rid):
                    raise ValueError(f"#{a.get('n')} 没有在等你看的计划")
                from . import thread
                from .workenv import kick
                thread.add(root, rid, "me", "feedback", "照小波的计划做（在和小波的对话里说的）")
                threading.Thread(target=kick, args=(root, config), kwargs={"force": True}, daemon=True).start()
                out.append({"ok": True, "text": f"#{a.get('n')} 照计划开工了"})
            elif kind == "new_item":
                from . import manual
                made = manual.add(root, a.get("title"), who="AI" if a.get("who") == "AI" else "我", due=str(a.get("due") or ""), note=str(a.get("note") or ""))
                out.append({"ok": True, "text": f"记成了 #{made['n']} {str(a.get('title'))[:30]}", "n": made["n"]})
            elif kind == "remember":
                from .drive import save_drafts
                draft = {k: a[k] for k in ("mode", "name", "description", "body", "why", "old_text") if a.get(k)}
                draft.setdefault("mode", "append")
                if not save_drafts(root, [draft], "xiaobo-chat"):
                    from .library import check_draft
                    check_draft(root, draft)   # says what is wrong
                    raise ValueError("没记进去")
                out.append({"ok": True, "text": f"记进经验「{draft.get('name')}」，以后照这个做"})
            elif kind == "dossier":
                from . import xiaobo
                xiaobo.write_dossier(root, a.get("name"), a.get("kind"), a.get("text"))
                out.append({"ok": True, "text": f"更新了档案「{a.get('name')}」"})
        except Exception as exc:
            out.append({"ok": False, "text": f"没办成（{kind}）：{str(exc)[:80]}"})
    return out

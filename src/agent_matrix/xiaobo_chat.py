"""和小波说话：本人在心响里直接跟管家小波聊。

问它（「今天有什么要我处理的」「#118 现在怎样了」），或者让它办事（「#118 先不做原型」「帮我记一件事」
「以后给老板看的文档都先讲用途」）。小波每次都带着本人手上的事、它写的计划和档案回答；本人明确要它做的，它去做，
做了什么写在回复下面。

    messages(root)                  这段对话（本人和小波，新的在后）
    ask(root, config, text, n=...)  本人说一句；小波在后台用本机的 AI 想好再回（马上开始，不等定时任务）
    live(root)                      小波正在回的这一轮：说到哪了、刚做了哪几步、在回哪几句（页面据此边想边出字）
    stop(root)                      本人让它停下：这一轮到此为止，排着的话先不发（paused），等本人点「继续发送」或再说一句
    withdraw(root, id) / edit(...)  还没轮到的那句不要了 / 改一改
    save_file(root, name, data)     本人附的文件或图片，存在小波的「附件」里，说话时带上

一次只回一轮；回的时候本人又说的话排着，这轮完了接着回。同一天里是同一段对话，第二天重新开始（带上新的记忆）。
"""
from datetime import datetime
import json
from pathlib import Path
import re
import threading
import time
import uuid

from .timeutil import TZ

TURN_MINUTES = 6
KEEP = 400
SESSION = "v2"   # bump when the way 小波 answers changes: today's old conversation is not carried on
_LOCK = threading.Lock()
_FILE = threading.Lock()
_RUNNING = {}
_LIVE = {}
_STOP = {}
_PAUSED = {}
FILE_MB = 25
IMAGE = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _home(root):
    from .xiaobo import home
    return home(root)


def _key(root):
    return str(Path(root).resolve())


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
    with _FILE:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(msg, ensure_ascii=False) + "\n")
        try:   # keep the file small: the AI's own conversation holds the rest
            lines = path.read_text(encoding="utf-8").splitlines()
            if len(lines) > KEEP * 2:
                path.write_text("\n".join(lines[-KEEP:]) + "\n", encoding="utf-8")
        except OSError:
            pass
    return msg


def withdraw(root, msg_id):
    """Take back one of the owner's words that 小波 has not started on yet. False when it is already being answered."""
    if msg_id in (_LIVE.get(_key(root)) or {}).get("answers", []) or msg_id not in {m["id"] for m in unanswered(root)}:
        return False
    path = _log(root)
    with _FILE:
        lines = path.read_text(encoding="utf-8").splitlines()
        keep = [ln for ln in lines if _id_of(ln) != msg_id]
        path.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
    return True


def edit(root, msg_id, text):
    """Change one of the owner's words that 小波 has not started on yet."""
    text = str(text or "").strip()[:4000]
    if not text or msg_id in (_LIVE.get(_key(root)) or {}).get("answers", []) or msg_id not in {m["id"] for m in unanswered(root)}:
        return False
    path = _log(root)
    with _FILE:
        out = []
        for ln in path.read_text(encoding="utf-8").splitlines():
            if _id_of(ln) == msg_id:
                ln = json.dumps({**json.loads(ln), "text": text, "edited": True}, ensure_ascii=False)
            out.append(ln)
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return True


def _files_dir(root):
    d = _home(root) / "附件"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_file(root, name, data):
    """A file or picture the owner adds to what they say. Kept under 小波's 附件 (only on this computer)."""
    if not data:
        raise ValueError("文件是空的")
    if len(data) > FILE_MB * 1024 * 1024:
        raise ValueError(f"文件太大了（超过 {FILE_MB} MB）")
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", Path(str(name or "")).name).strip(". ")[:120] or "文件"
    month = datetime.now(TZ).strftime("%Y-%m")
    folder = _files_dir(root) / month
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex[:8]}-{name}"
    path.write_bytes(data)
    return {"name": name, "path": str(path.resolve()), "size": len(data), "image": path.suffix.lower() in IMAGE}


def _files(root, files):
    """Only files 小波 itself keeps (the owner added them here), and only those still there."""
    base = _files_dir(root).resolve()
    out = []
    for f in files or []:
        path = Path(str((f or {}).get("path") if isinstance(f, dict) else f or ""))
        try:
            real = path.resolve()
        except OSError:
            continue
        if real.is_file() and base in real.parents:
            out.append({"name": real.name.split("-", 1)[-1], "path": str(real), "size": real.stat().st_size,
                        "image": real.suffix.lower() in IMAGE})
    return out[:10]


def _id_of(line):
    try:
        return json.loads(line).get("id")
    except (ValueError, AttributeError):
        return None


def _status_file(root):
    return _home(root) / "对话-状态.json"


def thinking(root):
    if _LIVE.get(_key(root)):
        return {"thinking": True, "since": _LIVE[_key(root)]["since"]}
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
    """The owner's words 小波 has not answered yet, oldest first. A reply names the words it answered; an older one
    without names answered everything before it."""
    covered, out = set(), []
    for m in messages(root, limit=KEEP):
        if m.get("from") == "xiaobo":
            covered |= set(m["answers"]) if isinstance(m.get("answers"), list) else {x["id"] for x in out}
            out = [x for x in out if x["id"] not in covered]
        elif m.get("from") == "me" and m.get("id") not in covered:
            out.append(m)
    return out


def live(root):
    """The turn being answered now, for the page: {since, answers, blocks:[{k:"text"|"step", t}], stopping} or None."""
    turn = _LIVE.get(_key(root))
    if not turn:
        return None
    return {"since": turn["since"], "answers": list(turn["answers"]), "stopping": bool(_STOP.get(_key(root))),
            "blocks": [{"k": b["k"], "t": b["t"]} for b in turn["blocks"]]}


def stop(root):
    """Stop the turn being answered. What was said so far stays; words waiting behind it are held until the owner
    says to go on (resume) or says something new."""
    if not _LIVE.get(_key(root)):
        return False
    _STOP[_key(root)] = True
    _PAUSED[_key(root)] = True
    return True


def paused(root):
    """Stopped by the owner, with words still waiting."""
    return bool(_PAUSED.get(_key(root))) and not _LIVE.get(_key(root)) and bool(unanswered(root))


def resume(root, config, submit=None, run=None):
    """Go on with the words that wait after a stop."""
    _PAUSED.pop(_key(root), None)
    return _start(root, config, submit, run)


def feed(turn, kind, text):
    """Put one ("text+"|"text"|"step", …) from the AI into the turn's blocks."""
    blocks = turn["blocks"]
    last = blocks[-1] if blocks else None
    if kind == "text+":
        if last and last["k"] == "text" and last.get("open"):
            last["t"] += text
        else:
            blocks.append({"k": "text", "t": text, "open": True})
    elif kind == "text":
        if last and last["k"] == "text" and last.get("open"):
            last.update(t=text, open=False)
        else:
            blocks.append({"k": "text", "t": text, "open": False})
    elif kind == "step":
        if last and last["k"] == "text":
            last["open"] = False
        if ACTIONS_FILE in text:   # its own notes to 心响, not something the owner needs to read
            text = "记下要办的事"
        blocks.append({"k": "step", "t": text})


def ask(root, config, text, n=None, submit=None, run=None, files=None):
    """The owner says something. 小波 starts at once in the background; what it says comes as a new message.
    Saying something new also lets words held by a stop go on."""
    text = str(text or "").strip()[:4000]
    attached = _files(root, files)
    if not text and not attached:
        raise ValueError("说点什么吧。")
    msg = _append(root, {"from": "me", "text": text, **({"n": int(n)} if n else {}), **({"files": attached} if attached else {})})
    _PAUSED.pop(_key(root), None)
    _start(root, config, submit, run)
    return msg


def _start(root, config, submit, run):
    key = _key(root)
    with _LOCK:
        if _RUNNING.get(key):
            return False   # it is answering earlier words: these wait their turn
        _RUNNING[key] = True
    threading.Thread(target=_answer_all, args=(root, config, submit, run), daemon=True, name="xiaobo-chat").start()
    return True


def _answer_all(root, config, submit, run):
    key = _key(root)
    try:
        for _ in range(8):
            said = unanswered(root)
            if not said or _PAUSED.get(key):
                break
            _set_status(root, thinking=True, since=_now())
            _STOP.pop(key, None)
            try:
                answer(root, config, said, submit=submit, run=run)
            except Exception as exc:   # never leave the owner without an answer
                from . import activity
                activity.swallowed(root, "xiaobo_chat.answer", exc)
                _append(root, {"from": "xiaobo", "text": f"刚才没想好（{str(exc)[:80]}）。再说一次试试？",
                               "answers": [m["id"] for m in said if m.get("id")], "failed": True})
            finally:
                _LIVE.pop(key, None)
                _STOP.pop(key, None)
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
    today = f"{datetime.now(TZ).strftime('%Y-%m-%d')} {SESSION}"
    thread_file = folder / Run.THREAD_FILE
    if not day.is_file() or day.read_text(encoding="utf-8").strip() != today:
        thread_file.unlink(missing_ok=True)
        day.write_text(today, encoding="utf-8")
        return None
    try:
        return thread_file.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


ACTIONS_FILE = "动作.json"


def _actions(folder):
    """What 小波 wrote down to do: 动作.json (a list), or the older 回复.json's "actions"."""
    for name, pick in ((ACTIONS_FILE, lambda d: d.get("actions") if isinstance(d, dict) else d), ("回复.json", lambda d: d.get("actions"))):
        try:
            data = pick(json.loads((folder / name).read_text(encoding="utf-8")))
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(data, list):
            return data
    return []


def answer(root, config, said, submit=None, run=None):
    from . import promptfile
    from .engines import engine, engine_name, failure_text
    folder = _folder(root)
    Base = run or engine(root, "sort")
    thread = _session(folder, Base)
    for name in (ACTIONS_FILE, "回复.json", ".last.txt"):
        (folder / name).unlink(missing_ok=True)
    words = "\n".join(f"- {m.get('text') or '（只发了附件）'}" + "".join(
        f"\n  附{'图' if f.get('image') else '件'}：{f['name']}　`{f['path']}`" for f in m.get("files") or []) for m in said)
    if any(m.get("files") for m in said):
        words += "\n\n（附件在本机，直接读；图片用看图的工具看）"
    now = context(root, said)
    if thread:
        prompt = (f"本人刚说：\n{words}\n\n（下面是现在的情况，比之前的新）\n\n{now}\n\n"
                  f"照之前的规矩回：要办的事写进 `{ACTIONS_FILE}`，最后直接对他说。")
    else:
        from .drive import common_text
        from .library import memory_text
        from .memory import profile_text
        agents = (_home(root) / "AGENTS.md").read_text(encoding="utf-8") if (_home(root) / "AGENTS.md").is_file() else ""
        head = memory_text(root, str(folder)) + profile_text(root) + common_text(root)
        prompt = (agents + "\n\n" + head + "\n\n" + promptfile.read(root, "talk.md") +
                  f"\n\n---\n\n{now}\n\n---\n\n本人刚说：\n{words}")
    key = _key(root)
    turn = {"since": _now(), "answers": [m["id"] for m in said if m.get("id")], "blocks": []}
    _LIVE[key] = turn
    raw = []

    class Turn(Base):
        def _event(self, line, on_event):
            if not line.lstrip().startswith("{"):
                raw.append(line)   # what the program says when it fails (not logged in, no network…)
                del raw[:-20]
            super()._event(line, on_event)

    def on_event(event):
        for kind, text in Base.live(event) if hasattr(Base, "live") else []:
            feed(turn, kind, text)

    started = time.monotonic()
    done = Turn(config, folder, thread=thread, effort="medium", timeout_minutes=TURN_MINUTES, stream=True).run(
        prompt, on_event=on_event, should_stop=lambda: bool(_STOP.get(key)))   # a conversation: quick answers
    last = (folder / ".last.txt").read_text(encoding="utf-8").strip() if (folder / ".last.txt").is_file() else ""
    texts = [b["t"].strip() for b in turn["blocks"] if b["k"] == "text" and b["t"].strip()]
    old = None
    try:
        old = json.loads((folder / "回复.json").read_text(encoding="utf-8"))   # a conversation begun the old way
    except (OSError, ValueError):
        pass
    say = str(old.get("say") or "").strip() if isinstance(old, dict) else ""
    say = say or last or (texts[-1] if texts else "")
    steps = []   # what it did on the way, and what it said before the answer
    for b in turn["blocks"]:
        t = b["t"].strip()
        if t and not (b["k"] == "text" and t == say):
            steps.append(t if b["k"] == "step" else "「" + t[:120] + "」")
    steps = steps[:40]
    msg = {"from": "xiaobo", "answers": turn["answers"], "seconds": round(time.monotonic() - started)}
    if steps:
        msg["steps"] = steps
    if getattr(done, "stopped", False):
        return _append(root, {**msg, "text": say[:4000], "stopped": True})   # stopped: nothing it planned is done
    if not say:
        why = failure_text(engine_name(Base), raw, getattr(done, "timed_out", False), f"{TURN_MINUTES} 分钟")
        return _append(root, {**msg, "text": f"这次没回上来：{why}", "failed": True})
    acted = apply(root, _actions(folder), submit=submit, config=config)
    if acted:
        msg["actions"] = acted
    return _append(root, {**msg, "text": say[:4000]})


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

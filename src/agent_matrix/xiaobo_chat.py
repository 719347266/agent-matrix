"""和小清说话：本人直接跟小清聊。

问它（「今天有什么要我处理的」「#118 现在怎样了」），或者让它办事（「#118 先不做原型」「帮我记一件事」
「以后给老板看的文档都先讲用途」）。小清每次都带着本人手上的事、它写的计划和档案回答；本人明确要它做的，它去做，
做了什么写在回复下面。

    messages(root)                  这段对话（本人和小清，新的在后）
    ask(root, config, text, n=...)  本人说一句；小清在后台用本机的 AI 想好再回（马上开始，不等定时任务）
    live(root)                      小清正在回的这一轮：说到哪了、刚做了哪几步、在回哪几句（页面据此边想边出字）
    stop(root)                      本人让它停下：这一轮到此为止，排着的话先不发（paused），等本人点「继续发送」或再说一句
    withdraw(root, id) / edit(...)  还没轮到的那句不要了 / 改一改
    save_file(root, name, data)     本人附的文件或图片，存在小清的「附件」里，说话时带上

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

TURN_MINUTES = 8   # a turn may first dig out which project it is and what is known about it
KEEP = 400
SESSION = "v3"   # bump when the way 小清 answers changes: today's old conversation is not carried on
_LOCK = threading.Lock()
_FILE = threading.Lock()
_INDEX = threading.RLock()
_RUNNING = {}
_LIVE = {}
_STOP = {}
_PAUSED = {}
FILE_MB = 25
IMAGE = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _home(root):
    from .xiaobo import home
    return home(root)


# ---- several conversations: "" is the first one (对话.jsonl, from before there were more); the others have ids ------

CID = re.compile(r"^[0-9a-f]{12}$")


def _index_file(root):
    return _home(root) / "对话列表.json"


def _index(root):
    try:
        data = json.loads(_index_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("current", "")
    data.setdefault("list", [])
    return data


def _save_index(root, data):
    from .xiaobo import _write
    _write(_index_file(root), json.dumps(data, ensure_ascii=False, indent=1))


def current(root):
    return _index(root)["current"]


def _cid(root, cid=None):
    """The conversation meant: the one given, else the one open now."""
    cid = current(root) if cid is None else str(cid)
    if cid and not CID.match(cid):
        raise ValueError("没有这段对话。")
    return cid


def meta(root, cid=None):
    cid = _cid(root, cid)
    found = next((c for c in _index(root)["list"] if c.get("id") == cid), None)
    return {"id": cid, **(found or {})}


def _set_meta(root, cid, **changes):
    with _INDEX:
        data = _index(root)
        found = next((c for c in data["list"] if c.get("id") == cid), None)
        if found is None:
            found = {"id": cid, "created": _now()}
            data["list"].append(found)
        found.update({k: v for k, v in changes.items() if v is not None})
        _save_index(root, data)
        return found


def _key(root, cid=None):
    return str(Path(root).resolve()) + "#" + _cid(root, cid)


def _log(root, cid=None):
    cid = _cid(root, cid)
    if not cid:
        return _home(root) / "对话.jsonl"
    folder = _home(root) / "对话"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{cid}.jsonl"


def conversations(root):
    """Every conversation, the latest first: its title (what the owner first said), when it last moved, the AI and model
    it uses, the project 小清 put it under."""
    data = _index(root)
    ids = [c.get("id") for c in data["list"]]
    if "" not in ids and _log(root, "").is_file():
        ids.append("")
    out = []
    for cid in ids:
        if cid is None or (cid and not CID.match(str(cid))):
            continue
        ms = messages(root, limit=KEEP, cid=cid)
        m = meta(root, cid)
        if m.get("item") and not any(x.get("from") == "me" or x.get("answers") for x in ms):
            continue  # A model preference, an old empty chat or an automatic reminder is not a user conversation.
        first = next((x.get("text") for x in ms if x.get("from") == "me" and x.get("text")), "")
        out.append({"id": cid, "title": m.get("title") or " ".join(str(first).split())[:24] or "新对话",
                    "at": (ms[-1].get("at") if ms else m.get("created")) or "", "count": len(ms),
                    "engine": m.get("engine") or "", "model": m.get("model") or "", "project": m.get("project") or "",
                    "thinking": bool(_LIVE.get(_key(root, cid)))})
    out.sort(key=lambda c: c["at"], reverse=True)
    return out


def new(root):
    """Start a new conversation and open it. The one open now is kept as it is if nothing was said in it yet. A new
    one uses the AI and model of the one before it."""
    with _INDEX:
        cid = current(root)
        if not meta(root, cid).get("item") and not messages(root, limit=1, cid=cid) and (cid or not _log(root, "").is_file()):
            return meta(root, cid)
        old = meta(root, cid)
        new_id = uuid.uuid4().hex[:12]
        _set_meta(root, new_id, created=_now(), engine=old.get("engine") or "", model=old.get("model") or "", effort=old.get("effort") or "")
        data = _index(root)
        data["current"] = new_id
        _save_index(root, data)
        return meta(root, new_id)


def for_item(root, rid, n=None, title="", create=True):
    """The conversation about one item (its detail page): the same 小清, a conversation of its own, found again by the
    item. A new one uses the AI and model of the conversation open now. It does not become the open one.
    create=False only finds it: an item only looked at leaves nothing in 小清's list; the first words start it."""
    rid = str(rid or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", rid):
        raise ValueError("没有这件事。")
    with _INDEX:
        data = _index(root)
        found = next((c for c in data["list"] if c.get("item") == rid), None)
        if found:
            return found["id"]
        if not create:
            return None
        cur = meta(root, current(root))
        new_id = uuid.uuid4().hex[:12]
        label = f"#{n} {' '.join(str(title or '').split())}" if n else " ".join(str(title or "").split())
        _set_meta(root, new_id, created=_now(), item=rid, n=int(n) if str(n or "").isdigit() else None,
                  title=label[:40] or None, engine=cur.get("engine") or "", model=cur.get("model") or "", effort=cur.get("effort") or "")
        return new_id


def switch(root, cid):
    with _INDEX:
        cid = _cid(root, cid)
        if cid and not any(c.get("id") == cid for c in _index(root)["list"]):
            raise ValueError("没有这段对话。")
        data = _index(root)
        data["current"] = cid
        _save_index(root, data)
        return meta(root, cid)


def set_model(root, cid, engine_name_, model="", config=None, effort=None, account=""):
    """Which AI, model and thinking level this conversation talks with: what the owner picks is what it uses (a new
    conversation starts with the one before it). effort None keeps the level (or the nearest this model has)."""
    from .engines import ENGINES
    from .modelnames import EFFORT_DEFAULT, efforts
    cid = _cid(root, cid)
    engine_name_ = str(engine_name_ or "")
    rid = meta(root, cid).get("item")
    if rid and config is not None:
        from . import taskmodels
        choice = None if engine_name_ == "execute" else {"engine": engine_name_, "model": model, "account": account}
        if choice and effort:
            choice["effort"] = effort
        taskmodels.select(root, config, "execute", choice, rid)
        return meta(root, cid)
    if engine_name_ and engine_name_ not in (*ENGINES, "plan"):
        raise ValueError("不认识这个 AI。")
    model = re.sub(r"[^\w.\-:/\[\]]", "", str(model or ""))[:60]
    if engine_name_ in ENGINES and config is not None:   # only a model that answered when it was tried
        offered = [v for v, _ in (available(config, root).get(engine_name_) or {}).get("models", [])]
        if model not in offered:
            raise ValueError("这个型号在这台电脑上没测通，换一个。")
    if engine_name_ == "plan" and effort and config is not None:
        from . import taskmodels
        from .engines import engine_name, engine
        base, cfg = taskmodels.resolve(root, config, "plan", engine(root, "sort"))
        name = engine_name(base)
        levels = efforts(name, getattr(cfg, taskmodels.modelcheck.FIELD.get(name, ""), ""))
    else:
        levels = efforts(engine_name_, model)
    effort = str(effort if effort is not None else meta(root, cid).get("effort") or "")
    if effort and levels and effort not in levels:
        effort = EFFORT_DEFAULT if EFFORT_DEFAULT in levels else levels[0]
    if effort and not levels:
        effort = ""
    return _set_meta(root, cid, engine=engine_name_, model=model, effort=effort)


def _chat_route(root, config, cid, run=None, rid=None):
    """Resolve once per turn, including the actual model, account and supported effort."""
    from . import api_profiles, modelcheck, taskmodels
    from .engines import engine, engine_name, item_engine, run_class, run_info
    from .modelnames import EFFORT_DEFAULT, run_label
    m = meta(root, cid)
    rid = rid or m.get("item")
    chosen, model = m.get("engine"), m.get("model") or ""
    effort = m.get("effort") or EFFORT_DEFAULT
    fallback = None
    catalog = {}
    if run is not None:
        base = run
    elif rid:
        base, config = taskmodels.resolve(root, config, "execute", item_engine(root, rid), rid)
        effort = config.worker_effort
    elif chosen == "plan":
        base, config = taskmodels.resolve(root, config, "plan", engine(root, "sort"))
    else:
        base = engine(root, "sort")
        if chosen:
            catalog = available(config, root)
            entry = catalog.get(chosen) or {}
            if not entry.get("down") and any(v == model for v, _ in entry.get("models", [])):
                base = run_class(chosen)
                if model:
                    config = config.model_copy(update={modelcheck.FIELD[chosen]: model})
            else:
                key = engine_name(base)
                entry = catalog.get(key) or {}
                candidates = [v for v, _ in entry.get("models", [])]
                if entry.get("down") or not candidates:
                    raise taskmodels.ModelUnavailable("chat", {"engine": chosen, "model": model})
                default = entry.get("default")
                model_id = default if default in candidates else candidates[0]
                config = config.model_copy(update={modelcheck.FIELD[key]: model_id})
                fallback = run_label(chosen, model)
    profile = getattr(base, "PROFILE_ID", "")
    if isinstance(profile, str) and profile:
        config = api_profiles.profile_config(config, profile)
        base = run_class("api")
    info = run_info(base, config, effort)
    if info["efforts"] and effort not in info["efforts"]:
        info["effort"] = EFFORT_DEFAULT if EFFORT_DEFAULT in info["efforts"] else info["efforts"][0]
    info["label"] = next((label for val, label in (catalog.get(info["engine"]) or {}).get("models", [])
                          if val == info["model"]), info["label"])
    if fallback:
        info["fallback"] = f"{fallback} 不可用，改用 {info['name']} · {info['label']}"
    return base, config, info


def _run_for(root, config, cid, run=None):
    base, cfg, _ = _chat_route(root, config, cid, run)
    return base, cfg


NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "api": "API"}


def available(config, root=None):
    """The AIs on this computer 小清 can talk with, and the models each one really answers with (modelcheck: tried
    one by one, real names): {engine: {"name", "models": [[value, label]], "default", "checked", "checking"}}.
    Not checked yet: what settings say for now, and a check starts. Checked and nothing answered: left out."""
    from .workenv import claude_binary, codex_binary, gemini_binary
    from . import modelcheck
    from .modelnames import efforts as levels_of
    from .engines import api_target
    out = {}
    try:
        here = {"claude": bool(claude_binary(config)), "codex": bool(codex_binary(config)), "gemini": bool(gemini_binary(config)),
                "api": bool(getattr(config, "worker_api_key", ""))}
    except Exception:
        return out
    for name, there in here.items():
        if not there:
            continue
        known = modelcheck.known(root, name) if root is not None else None
        own = getattr(config, modelcheck.FIELD[name], "") or ""
        from . import aistatus
        out_now = aistatus.down(root, name) if root is not None else None
        if known and known.get("blocked") and not out_now and root is not None:
            modelcheck.check_later(root, config, name)   # it was out when last tried: try again now that it is back
        if name == "api":   # the provider's own list for this key (fetched in settings), else the model filled in
            out_name = api_target(config)[0] or NAMES[name]
            own = api_target(config)[2]
            listed = [[m["value"], m["label"]] for m in (known or {}).get("models") or []] \
                if (known or {}).get("sig") == modelcheck.api_sig(config) else []
            models = listed + ([[own, own]] if own and own not in {v for v, _ in listed} else [])
            if models:
                out[name] = {"name": out_name, "default": own, "models": models, "checked": (known or {}).get("at", ""), "checking": False,
                             "efforts": {v: [] for v, _ in models}}
            continue
        out_name = NAMES[name]
        blocked = (known or {}).get("blocked") or (out_now and {"kind": out_now["kind"], "text": out_now["text"]})
        if known:
            models = [[m["value"], modelcheck.named(name, m)] for m in known.get("models") or []]
            if not models and not blocked:
                continue   # checked: nothing answered (not signed in, key wrong …)
        else:
            models = [["", "账号默认"]] if name != "codex" else []
            if own:
                models.append([own, own])
            if root is not None:
                modelcheck.check_later(root, config, name)
        named = [m for m in models if m[0]]
        if named:   # the models by their names; 「账号默认」 is one of them under another name
            models = named
        out[name] = {"name": out_name, "default": own, "models": models, "checked": (known or {}).get("at", ""),
                     "efforts": {v: levels_of(name, v) for v, _ in models}, "checking": modelcheck.busy(name),
                     **({"down": {**blocked, "until": (out_now or {}).get("until", "")}} if blocked and (out_now or blocked.get("kind") in ("login", "key", "balance")) else {})}
    return out


def model_label(root, config, cid=None, rid=None):
    from .taskmodels import ModelUnavailable
    from .modelnames import ENGINE_NAMES, display
    try:
        return _chat_route(root, config, cid, rid=rid)[2]
    except ModelUnavailable as exc:
        c = exc.choice
        return {**c, "name": ENGINE_NAMES.get(c["engine"], "AI"),
                "label": (display(c["model"]) or c["model"]) + " · 暂不可用", "efforts": [], "effort": ""}


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def _template_notes(root, cid):
    """小清's own chat: a memory template changed with no item to say it in (habits.tell) is said here, once, with 撤销."""
    if (meta(root, cid) or {}).get("item"):
        return
    try:
        from . import habits
        for w in habits.unsaid(root):
            _append(root, {"from": "xiaobo", "text": w["text"], "model": "记忆模板", "undo": {"kind": w["kind"], "v": w["v"]}}, cid=cid)
    except Exception:   # the conversation still opens
        pass


def messages(root, limit=80, cid=None):
    _reminder_notes(root, cid)
    _template_notes(root, cid)
    try:
        lines = _log(root, cid).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def with_thread(root, msgs, cid=None, rid=None):
    """An item's conversation, as shown: its own words with everything said on the item itself (the working AI's
    reports and questions, the owner's answers, Jira, start/stop notes) woven in by time. Read, never copied, so
    nothing is said twice and an answer given anywhere shows here. The AI's step-by-step progress is left out: the bar
    above the box shows it. Only for the page; 小清's own context and unanswered() see its own words only."""
    rid = ((meta(root, cid) or {}).get("item") if cid else None) or rid   # rid: an item whose conversation has not started yet
    if not rid:
        return msgs
    try:
        from . import thread
        record = thread.history(root, [rid]).get(rid) or {}
        said, delivered = record.get("messages") or [], record.get("deliverables") or []
    except Exception:   # the conversation still opens
        return msgs
    who = {"ai": "执行 AI", "system": "系统", "jira": "Jira"}
    extra = [{"id": f"t{k}", "at": m["iso_at"], "from": "me" if m["from"] == "me" else "xiaobo", "kind": "thread", "note": m["kind"] == "note",
              **({"outgoing_slot": m["kind"][9:]} if m["kind"].startswith("outgoing_") else {}),
              "ask": m["kind"] == "ask", "handoff": m["kind"] == "handoff", "model": None if m["from"] == "me" else m.get("driver") or who.get(m["from"], m["from"]),
              "sender": m["from"], "driver": m.get("driver"), **({"plan_round": m["plan_round"]} if m.get("plan_round") else {}),
              "text": ("等你答复：" + m["text"]) if m["kind"] == "ask" else m["text"], "url": m.get("url") or None}
             for k, m in enumerate(said) if m.get("kind") != "step" and str(m.get("text") or "").strip()]
    from . import sessions
    for message in extra:   # a run's answer lives in the AI's own conversation: read from there, or its summary and where to open it
        url = message.get("url") or ""
        if url.startswith(sessions.NATIVE):
            got = sessions.run_answer(root, url[len(sessions.NATIVE):], until=message["at"])
            message["url"] = None
            if got:
                message.update(text=got["text"], native=got["app"])
            else:
                message.update(open=sessions.where_open(root, url[len(sessions.NATIVE):]))
    from . import habits, ownerdir
    for message in extra:   # a change to a memory template carries its 撤销; so does what a run changed in a git folder
        undo = habits.undo_link(message.get("url"))
        folder = ownerdir.undo_link(message.get("url"))
        if undo:
            message.update(undo=undo, url=None)
        elif folder:
            message.update(undo=folder if ownerdir.undoable(root, folder["rid"], folder["round"]) else None, url=None)
    from . import xiaobo
    saved = xiaobo.plan_of(root, rid) or {}
    plan = saved.get("plan") or {}
    if saved.get("state") in ("waiting", "ok") and plan.get("goal"):
        summaries = [xiaobo.plan_said(plan, waiting) for waiting in (True, False)]
        for message in reversed(extra):
            if message["sender"] != "ai" or not (message["model"] == xiaobo.NAME or message.get("plan_round")):
                continue
            stored_round = message.get("plan_round")
            if stored_round and stored_round != saved.get("rounds"):
                continue
            match = next((s for s in summaries if message["text"] in (s, s[:4000], s.splitlines()[0])), None)
            if stored_round or match:
                message["current_plan"] = True
                message["plan_round"] = saved.get("rounds") or 1
                if match:
                    message["text"] = match
                break
    # a delivery is said in the item's record itself (the AI's 「已交付 vN」 note, the owner's new link): its line gets
    # the version and the confirmation from the deliverables kept, so it opens the right document; nothing is made up here
    version = {d["url"]: d for d in delivered if d.get("url")}
    for message, m in zip(extra, [m for m in said if m.get("kind") != "step" and str(m.get("text") or "").strip()]):
        d = version.get(m.get("url") or "")
        if not d or message["from"] == "me":
            continue
        message.update(v=d["v"], model="交付", **({"confirm": d["confirm"]} if d.get("confirm") else {}))
        if m["kind"] == "deliver":
            message["text"] = f"交付 v{d['v']}：{m['text'] if m['text'] != m.get('url') else (d.get('summary') or '交付')}"
    key = lambda m: str(m.get("at") or "")[:19]   # same clock, same format (isoformat, seconds)
    from .jobstore import finished_item_turns
    turns = finished_item_turns(root, rid)
    # Legacy thread rows carried the default AI. A single overlapping execution with
    # a recorded model supplies its true sender, without rewriting the owner's history.
    for msg in extra:
        if msg["sender"] != "ai" or msg["model"] not in {"执行 AI", "Claude", "Codex", "Gemini", "API"}:
            continue
        matches = [t["model"] for t in turns if t["at"] <= msg["at"] <= t["ended"] and " · " in t["model"]]
        if len(matches) == 1:
            msg.update(model=matches[0], driver=matches[0])
    return sorted([*turns, *msgs, *extra], key=key)


def _reminder_notes(root, cid):
    """An item's conversation: what it was waiting for came (reminders.hit) is said here too, once."""
    rid = (meta(root, cid) or {}).get("item") if cid else None
    if not rid:
        return
    try:
        from . import reminders
        notes = reminders.notes_for(root, rid)
        if not notes:
            return
        said = set()
        for ln in _log(root, cid).read_text(encoding="utf-8").splitlines() if _log(root, cid).is_file() else []:
            try:
                said.add(json.loads(ln).get("reminder"))
            except ValueError:
                continue
        for key, text in notes:
            if key not in said:
                _append(root, {"from": "xiaobo", "text": text, "kind": "reminder", "reminder": key}, cid=cid)
    except Exception:   # the conversation still opens
        pass


def _append(root, msg, cid=None):
    msg = {"id": uuid.uuid4().hex[:12], "at": _now(), **msg}
    path = _log(root, cid)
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


def withdraw(root, msg_id, cid=None):
    """Take back one of the owner's words that 小清 has not started on yet. False when it is already being answered."""
    cid = _cid(root, cid)
    if msg_id in (_LIVE.get(_key(root, cid)) or {}).get("answers", []) or msg_id not in {m["id"] for m in unanswered(root, cid)}:
        return False
    path = _log(root, cid)
    with _FILE:
        lines = path.read_text(encoding="utf-8").splitlines()
        keep = [ln for ln in lines if _id_of(ln) != msg_id]
        path.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
    return True


def edit(root, msg_id, text, cid=None):
    """Change one of the owner's words that 小清 has not started on yet."""
    cid = _cid(root, cid)
    text = str(text or "").strip()[:4000]
    if not text or msg_id in (_LIVE.get(_key(root, cid)) or {}).get("answers", []) or msg_id not in {m["id"] for m in unanswered(root, cid)}:
        return False
    path = _log(root, cid)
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
    """A file or picture the owner adds to what they say. Kept under 小清's 附件 (only on this computer)."""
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
    """Only files 小清 itself keeps (the owner added them here), and only those still there."""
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


def _status_file(root, cid=None):
    cid = _cid(root, cid)
    return _home(root) / ("对话-状态.json" if not cid else f"对话/{cid}-状态.json")


def thinking(root, cid=None):
    cid = _cid(root, cid)
    turn = _LIVE.get(_key(root, cid))
    if turn:
        return {"thinking": True, "since": turn["since"]}
    try:
        data = json.loads(_status_file(root, cid).read_text(encoding="utf-8"))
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


def _set_status(root, cid, **data):
    path = _status_file(root, cid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def unanswered(root, cid=None):
    """The owner's words 小清 has not answered yet, oldest first. A reply names the words it answered; an older one
    without names answered everything before it."""
    covered, out = set(), []
    for m in messages(root, limit=KEEP, cid=cid):
        if m.get("from") == "xiaobo":
            covered |= set(m["answers"]) if isinstance(m.get("answers"), list) else {x["id"] for x in out}
            out = [x for x in out if x["id"] not in covered]
        elif m.get("from") == "me" and m.get("id") not in covered:
            out.append(m)
    return out


def live(root, cid=None):
    """The turn being answered now, for the page: {since, answers, blocks:[{k:"text"|"step", t}], stopping} or None."""
    turn = _LIVE.get(_key(root, cid))
    if not turn:
        return None
    return {"since": turn["since"], "model": turn.get("model", ""), "answers": list(turn["answers"]), "stopping": bool(_STOP.get(_key(root, cid))),
            "blocks": [{"k": b["k"], "t": b["t"]} for b in turn["blocks"]]}


def stop(root, cid=None):
    """Stop the turn being answered. What was said so far stays; words waiting behind it are held until the owner
    says to go on (resume) or says something new."""
    key = _key(root, cid)
    if not _LIVE.get(key):
        return False
    _STOP[key] = True
    _PAUSED[key] = True
    return True


def pause_space(root):
    """Hold queued turns as well as the active model when this account signs out."""
    prefix = str(Path(root).resolve()) + "#"
    with _LOCK:
        for key in _RUNNING:
            if key.startswith(prefix):
                _PAUSED[key] = _STOP[key] = True


def paused(root, cid=None):
    """Stopped by the owner, with words still waiting."""
    key = _key(root, cid)
    return bool(_PAUSED.get(key)) and not _LIVE.get(key) and bool(unanswered(root, cid))


def resume(root, config, submit=None, run=None, cid=None):
    """Go on with the words that wait after a stop."""
    cid = _cid(root, cid)
    _PAUSED.pop(_key(root, cid), None)
    return _start(root, config, submit, run, cid)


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
        if ACTIONS_FILE in text:   # its own notes to 小清, not something the owner needs to read
            text = "记下要办的事"
        blocks.append({"k": "step", "t": text})


def ask(root, config, text, n=None, submit=None, run=None, files=None, cid=None):
    """The owner says something. 小清 starts at once in the background; what it says comes as a new message.
    Saying something new also lets words held by a stop go on."""
    cid = _cid(root, cid)
    text = str(text or "").strip()[:4000]
    attached = _files(root, files)
    if not text and not attached:
        raise ValueError("说点什么吧。")
    if cid and not any(c.get("id") == cid for c in _index(root)["list"]):
        _set_meta(root, cid, created=_now())
    msg = _append(root, {"from": "me", "text": text, **({"n": int(n)} if n else {}), **({"files": attached} if attached else {})}, cid)
    _PAUSED.pop(_key(root, cid), None)
    _start(root, config, submit, run, cid)
    return msg


def _start(root, config, submit, run, cid=None):
    cid = _cid(root, cid)
    key = _key(root, cid)
    with _LOCK:
        if _RUNNING.get(key):
            return False   # it is answering earlier words: these wait their turn
        _RUNNING[key] = True
    # mark 「思考中」 before the thread starts, so the reply to `say` already shows it: otherwise the owner sees the
    # spinner flash and vanish (the thread had not set it yet), and it looks like the message was not sent
    _set_status(root, cid, thinking=True, since=_now())
    threading.Thread(target=_answer_all, args=(root, config, submit, run, cid), daemon=True, name="xiaobo-chat").start()
    return True


def _answer_all(root, config, submit, run, cid=""):
    key = _key(root, cid)
    try:
        for _ in range(8):
            said = unanswered(root, cid)
            if not said or _PAUSED.get(key):
                break
            _set_status(root, cid, thinking=True, since=_now())
            _STOP.pop(key, None)
            try:
                answer(root, config, said, submit=submit, run=run, cid=cid)
            except Exception as exc:   # never leave the owner without an answer
                from . import activity
                activity.swallowed(root, "xiaobo_chat.answer", exc)
                _append(root, {"from": "xiaobo", "text": f"刚才没想好（{str(exc)[:80]}）。再说一次试试？",
                               "answers": [m["id"] for m in said if m.get("id")], "failed": True}, cid)
            finally:
                _LIVE.pop(key, None)
                _STOP.pop(key, None)
    finally:
        _set_status(root, cid, thinking=False, since=_now())
        with _LOCK:
            _RUNNING.pop(key, None)


# ---- what 小清 knows when it answers ----------------------------------------------------------------------------

def _one(v):
    return v[0] if isinstance(v, list) and v else v


def mentioned(rows, said):
    """Items the owner named (#118, 118) or opened 「问小清」 on."""
    numbers = {int(str(r.get("编号"))) for r in rows if str(r.get("编号") or "").isdigit()}
    out = []
    for m in said:
        if m.get("n"):
            out.append(int(m["n"]))
        out += [int(x) for x in re.findall(r"#?(\d{1,5})", str(m.get("text") or "")) if int(x) in numbers]
    return list(dict.fromkeys(out))[:4]


def where_to_look(root, focus=None):
    """Where the background of a task is on this computer: the projects, the folders the owner allowed (with their rule
    files), and what the other AIs here remember (their memory files). 小清 picks what fits the task and reads that."""
    from . import xiaobo
    out = []
    if focus and focus.get("project"):
        out.append(f"- 这段对话一直在说：「{focus['project']}」" + (f"，读过 {'、'.join(focus.get('sources') or [])[:300]}" if focus.get("sources") else ""))
    try:
        from . import projects
        names = [p.get("name") for p in projects.all(root) if p.get("name")]
        if names:
            out.append("- 本人建的项目：" + "、".join(names[:20]))
    except Exception:
        pass
    try:
        for f in xiaobo.folder_index(root)[:20]:
            out.append(f"- 文件夹 {f['name']}　`{f['path']}`" + (f"（先读 {'、'.join(f['rules'])}）" if f["rules"] else "") + (f" · {f['changed']} 改过" if f["changed"] else ""))
    except Exception:
        pass
    try:
        from .discover import _tools
        mem = []
        for t in _tools():
            if t.get("cloud") or not t.get("found") or not t.get("files"):
                continue
            files = t["files"]()
            if files:
                mem.append(f"- {t['name']}：" + "；".join(f"`{f}`" for f in files[:12]) + (f" 等 {len(files)} 个" if len(files) > 12 else ""))
        if mem:
            out.append("### 其它 AI 记着的东西（只读；按项目名、关键词 grep，挑相关的读）\n" + "\n".join(mem[:12]))
    except Exception:
        pass
    return "## 找背景的地方\n" + ("\n".join(out) or "- 本人还没允许读本机文件夹")


def _call_line(root, config=None):
    """How 小清 should address the owner: prefer colleague nicknames (owner_aliases) when set."""
    cfg = config
    if cfg is None:
        try:
            from . import config as _cfg
            cfg = _cfg.load(Path(root) / "config.yaml")
        except Exception:
            cfg = None
    if cfg is None:
        return ""
    name = " ".join(str(getattr(cfg, "owner_name", "") or "").split())
    aliases = [a for a in (" ".join(str(x or "").split()) for x in (getattr(cfg, "owner_aliases", None) or [])) if a]
    if aliases:
        extra = f"，本名 {name}" if name and name not in aliases else ""
        return f"\n- 怎么称呼本人：优先叫「{aliases[0]}」（平常同事常叫：{'、'.join(aliases)}{extra}）；聊天顺口自然地叫这个昵称，不用每句硬喊"
    if name:
        return f"\n- 怎么称呼本人：叫「{name}」，聊天自然称呼，不用每句硬喊"
    return ""


def context(root, said, focus=None, config=None):
    """What 小清 reads with the owner's words: now, the owner, the open items with their plans, what waits on the owner,
    the 档案, where the background of a task can be found, and the items the owner named in detail."""
    from . import xiaobo, positioning, thread
    from .snapshot import _snapshot
    rows = [r for r in _snapshot(root).get("rows") or [] if not r.get("排除本人提醒")]
    now = datetime.now(TZ)
    week = "一二三四五六日"[now.weekday()]
    pos = positioning.get(root).get("text") or "没写"
    call = _call_line(root, config)
    out = [f"## 现在\n- {now.strftime('%Y-%m-%d %H:%M')}（周{week}）{call}\n- 本人主要做：{pos}"]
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
    out.append("## 档案\n" + ("\n".join(f"- {d['name']}（{d['kind']}）：{d.get('project_memory') or d['summary'][:60]}　历史档案 `{d['path']}`" for d in docs[:20]) or "- 还没有"))
    out.append(where_to_look(root, focus))
    from . import keydates
    kept = keydates.summary(root, now.date())
    out.append("## 客户要记住的日子（到点前提醒本人；本人要改就用 `date` 动作）\n" + ("\n".join(kept[:60]) or "- 还没有"))
    by_n = {int(str(r.get("编号"))): r for r in rows if str(r.get("编号") or "").isdigit()}
    from .eventbrief import build as brief
    history = thread.history(root)
    own = int(focus["n"]) if focus and str(focus.get("n") or "").isdigit() and int(focus["n"]) in by_n else None
    if own:   # 事项里的对话（和小清对话页里是同一段）：本人说「这个」「这份文档」默认就是这件事和它的参考资料
        out.append(f"## 这段对话专门在说 #{own}\n- 本人说「这个」「这件事」「这份文档」时，默认指 #{own} 和它计划里的参考文档、相关资料；不用再问是哪件事。")
    for n in list(dict.fromkeys(([own] if own else []) + mentioned(rows, said)))[:4]:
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

def _folder(root, cid=""):
    from .workenv import scratch
    # outside the project: the code's own AGENTS.md is not 小清's. One folder per conversation, each its own thread
    return scratch(root, "xiaobo", "对话" if not cid else f"对话-{cid}")


def _session(folder, Run, model=""):
    """The conversation goes on in the same thread; a new one starts when the AI or model behind it changed."""
    from .engines import engine_name
    day = folder / ".day"
    who = f"{SESSION} {engine_name(Run)} {model}".strip()
    thread_file = folder / Run.THREAD_FILE
    if not day.is_file() or day.read_text(encoding="utf-8").strip() != who:
        thread_file.unlink(missing_ok=True)
        day.write_text(who, encoding="utf-8")
        return None
    try:
        return thread_file.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


ACTIONS_FILE = "动作.json"


def _actions(folder):
    """What 小清 wrote down to do: 动作.json (a list), or the older 回复.json's "actions"."""
    for name, pick in ((ACTIONS_FILE, lambda d: d.get("actions") if isinstance(d, dict) else d), ("回复.json", lambda d: d.get("actions"))):
        try:
            data = pick(json.loads((folder / name).read_text(encoding="utf-8")))
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(data, list):
            return data
    return []


def answer(root, config, said, submit=None, run=None, cid=""):
    from . import promptfile
    from .engines import engine_name, failure_text
    folder = _folder(root, cid)
    Base, config, used = _chat_route(root, config, cid, run)
    route = [used["model"], used["account"]]
    thread = _session(folder, Base, " ".join(route).strip())
    for name in (ACTIONS_FILE, "回复.json", ".last.txt"):
        (folder / name).unlink(missing_ok=True)
    words = "\n".join(f"- {m.get('text') or '（只发了附件）'}" + "".join(
        f"\n  附{'图' if f.get('image') else '件'}：{f['name']}　`{f['path']}`" for f in m.get("files") or []) for m in said)
    if any(m.get("files") for m in said):
        words += "\n\n（附件在本机，直接读；图片用看图的工具看）"
    now = context(root, said, meta(root, cid), config=config)
    from . import assist   # 产品使用问题 / 请小清帮忙设置：带上产品说明（对所有人开放）
    asked = assist.topics(" ".join(str(m.get("text") or "") for m in said))
    extra = [assist.pending_note(meta(root, cid).get("pending_setting"))]
    if asked:
        extra.append(assist.knowledge(root, config, asked))
    now = "\n\n".join([now, *[x for x in extra if x]])
    if thread:
        from .instance_command import command
        prompt = (f"本人刚说：\n{words}\n\n（下面是现在的情况，比之前的新）\n\n{now}\n\n"
                  f"本轮调用超级清单请用 `{command(root)}`。照之前的规矩回：要办的事写进 `{ACTIONS_FILE}`，最后直接对他说。")
    else:
        from .drive import common_text
        from .library import memory_text
        from .memory import profile_text
        agents = (_home(root) / "AGENTS.md").read_text(encoding="utf-8") if (_home(root) / "AGENTS.md").is_file() else ""
        head = memory_text(root, str(folder)) + profile_text(root) + common_text(root)
        prompt = (agents + "\n\n" + head + "\n\n" + promptfile.read(root, "talk.md") +
                  f"\n\n---\n\n{now}\n\n---\n\n本人刚说：\n{words}")
    key = _key(root, cid)
    turn = {"model": used["name"] + " · " + used["label"], "since": _now(), "answers": [m["id"] for m in said if m.get("id")], "blocks": []}
    _LIVE[key] = turn
    raw = []

    class Turn(Base):
        def _event(self, line, on_event):
            if not line.lstrip().startswith("{"):
                raw.append(line)   # what the program says when it fails (not logged in, no network…)
                del raw[:-20]
            super()._event(line, on_event)

    def on_event(event):
        from .engines import reported_model
        from .modelnames import display
        actual = reported_model(event)
        if actual:
            used.update(model=actual, label=display(actual))
            turn["model"] = used["name"] + " · " + used["label"]
        for kind, text in Base.live(event) if hasattr(Base, "live") else []:
            feed(turn, kind, text)

    started = time.monotonic()
    from . import mailtool   # 「xinxiang mail …」 from inside the AI's sandbox: asked through this folder, looked up here
    relay = mailtool.relay_dir(folder)
    turn_run = Turn(config, folder, thread=thread, effort=used["effort"] or "medium", timeout_minutes=TURN_MINUTES, stream=True)
    turn_run.usage_context={"root":str(root),"feature":"小清聊天","conversation":str(cid)}
    turn_run.extra_env = {mailtool.RELAY_ENV: str(relay)}
    done = turn_run.run(prompt, on_event=on_event, on_tick=lambda: mailtool.serve(root, config, relay),
                        should_stop=lambda: bool(_STOP.get(key)))   # a conversation: quick answers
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
    msg = {"from": "xiaobo", "answers": turn["answers"], "seconds": round(time.monotonic() - started),
           "model": " · ".join(x for x in (used.get("name"), used.get("label")) if x)}
    if used.get("fallback"):
        msg["fallback"] = used["fallback"]
    if steps:
        msg["steps"] = steps
    if getattr(done, "stopped", False):
        return _append(root, {**msg, "text": say[:4000], "stopped": True}, cid)   # stopped: nothing it planned is done
    from . import aistatus
    from .engines import BLOCKING, diagnose
    failed = not say or bool(getattr(done, "error", "")) and (getattr(done, "returncode", 0) or not texts)
    diag = diagnose(engine_name(Base), (getattr(done, "tail", None) or []) + raw, getattr(done, "timed_out", False),
                    f"{TURN_MINUTES} 分钟") if failed else None
    if diag and (not say or diag["kind"] in BLOCKING):   # 「You've hit your limit」 is not 小清's answer
        aistatus.mark(root, engine_name(Base), diag)
        hint = "等不及就在输入框右下角换一个 AI 或模型。" if diag["kind"] in BLOCKING else ""
        return _append(root, {**msg, "text": f"这次没回上来：{diag['text']}。{hint}".replace("。。", "。"), "failed": True,
                              "reason": diag["kind"]}, cid)
    aistatus.clear(root, engine_name(Base))
    acted = apply(root, _actions(folder), submit=submit, config=config, cid=cid, said=str((said[-1] if said else {}).get("text") or ""))
    if acted:
        msg["actions"] = acted
    return _append(root, {**msg, "text": say[:4000]}, cid)


# ---- what 小清 does when the owner asks ------------------------------------------------------------------------

def _date_id(root, person, what):
    from . import keydates
    what = " ".join(str(what or "").split())
    hit = [e for e in keydates.of(root, person) if what and e.get("what") == what]
    if len(hit) != 1:
        raise ValueError(f"{person}没有叫「{what}」的日子")
    return hit[0]["id"]


def _rid_of(root, n):
    from .snapshot import _snapshot
    return next((r["record_id"] for r in _snapshot(root).get("rows") or [] if str(r.get("编号")) == str(n)), None)


def apply(root, actions, submit=None, config=None, cid="", said=""):
    """Do what 小清 says the owner asked for; each one reports what happened, plainly. Unknown kinds are skipped."""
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
                if xiaobo.execution_mode(root) == "confirm":
                    raise ValueError(f"请在 #{a.get('n')} 的计划卡点「开始执行」。")
                if not rid or not xiaobo.approve(root, rid):
                    raise ValueError(f"#{a.get('n')} 没有在等你看的计划")
                from . import thread
                from .workenv import kick
                thread.add(root, rid, "me", "feedback", "照小清的计划做（在和小清的对话里说的）")
                threading.Thread(target=kick, args=(root, config), kwargs={"force": True}, daemon=True).start()
                out.append({"ok": True, "text": f"#{a.get('n')} 照计划开工了"})
            elif kind == "new_item":
                from . import manual
                made = manual.add(root, a.get("title"), who="AI" if a.get("who") == "AI" else "我", due=str(a.get("due") or ""), note=str(a.get("note") or ""))
                out.append({"ok": True, "text": f"记成了 #{made['n']} {str(a.get('title'))[:30]}", "n": made["n"]})
            elif kind == "template":   # how one kind is written: one sentence of one section of its template (memories.learn)
                from . import memories
                draft = {"mode": "template", **{k: a[k] for k in ("kind", "section", "replace", "with", "why", "item", "scope") if a.get(k)}}
                got = memories.learn(root, [draft], "xiaobo-chat")
                if not got["added"]:
                    raise ValueError("；".join(got["said"]) or "没改进去")
                from . import habits
                last = habits.load(root, habits.resolve(root, draft.get("kind"))).get("history") or [{}]
                out.append({"ok": True, "text": got["said"][0], "undo": {"kind": habits.resolve(root, draft.get("kind")), "v": last[-1].get("v")}})
            elif kind == "remember":   # the same one way in as every other lesson (memories.learn)
                from . import memories
                draft = {k: a[k] for k in ("mode", "name", "description", "body", "why", "old_text", "kind") if a.get(k)}
                draft.setdefault("mode", "append")
                got = memories.learn(root, [draft], "xiaobo-chat")
                if not got["added"]:
                    if not got["said"]:
                        from .library import check_draft
                        check_draft(root, {k: v for k, v in draft.items() if k != "kind"})   # says what is wrong
                    raise ValueError("；".join(got["said"]) or "没记进去")
                out.append({"ok": True, "text": f"记进经验「{draft.get('name')}」，以后照这个做"
                            + (f"（{'；'.join(got['said'])}）" if got["said"] else "")})
            elif kind == "focus":   # which project this conversation is about and what 小清 read for it: shown at the top
                project = " ".join(str(a.get("project") or "").split())[:30]
                if not project:
                    raise ValueError("没写是哪个项目")
                sources = [str(x)[:200] for x in (a.get("sources") or []) if str(x).strip()][:8]
                _set_meta(root, cid, project=project, sources=sources)
                out.append({"ok": True, "text": f"按「{project}」来" + (f"，参考了 {len(sources)} 份资料" if sources else ""), "focus": True})
            elif kind == "date":   # 客户要记住的日子: add, change, switch off, take away
                from . import keydates
                person = " ".join(str(a.get("person") or "").split())
                if a.get("remove"):
                    gone = keydates.remove(root, person, str(a.get("id") or "") or _date_id(root, person, a.get("what")))
                    out.append({"ok": True, "text": f"删掉了{person}的「{gone.get('what')}」，不再提醒"})
                else:
                    e = keydates.put(root, person, a.get("what"), a.get("date"), id=str(a.get("id") or "") or None, repeat=a.get("repeat"),
                                     remind=a.get("remind"), on=a.get("on"), source=a.get("source"), by="本人")
                    leads = "、".join(map(str, e["remind"]))
                    out.append({"ok": True, "text": f"{person}的「{e['what']}」记为 {e['date']}" + ("（每年）" if e.get("yearly") else "")
                                + (f"，提前 {leads} 天提醒你" if e.get("on", True) else "，不提醒"), "person": person})
            elif kind == "setting":   # 产品助手代办的设置：白名单 + 要确认的先挂起（assist 里由代码判断）
                from . import assist
                result, keep = assist.setting(root, config, a, said, meta(root, cid).get("pending_setting"))
                _set_meta(root, cid, pending_setting=keep or {})
                out.append(result)
            elif kind == "dossier":
                from . import xiaobo
                xiaobo.write_dossier(root, a.get("name"), a.get("kind"), a.get("text"))
                out.append({"ok": True, "text": f"更新了档案「{a.get('name')}」"})
        except Exception as exc:
            from .redact import user_text
            out.append({"ok": False, "text": "没办成：" + user_text(str(exc)[:80], fallback="这一步出了点问题，稍后再试", root=root)})
    return out

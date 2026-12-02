"""超级清单 local client: one window for everything. Feishu is only the database.

    python -m agent_matrix.app            # serve on 127.0.0.1:<app_port> (the listener starts this for you)
    python -m agent_matrix.app --open     # and open it in the browser

The page (app/xinxiang.html) reads /api/state and acts through /api/cmd, /api/say and /api/read.
Every action runs exactly the same reply command as a typed Feishu reply ("44 过", "44 + 加上竞品"),
so clicking, typing in the app and replying on Feishu all behave the same.

Only this machine can use it: the server binds 127.0.0.1, checks the Host header (no DNS rebinding)
and requires a per-machine token that is only handed to the page it serves.
"""
import argparse
import html
from datetime import datetime, timedelta
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import gzip
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlparse
import webbrowser

from contextlib import closing
from . import activity
from . import db as database
from . import prep_cleanup
from .models import intake as _intake
from .timeutil import TZ

POLL_CHOICES = (1, 5, 10, 15, 30, 60)  # 多久读一次聊天, minutes

from . import uiassets

PAGE = Path(__file__).with_name("app") / "xinxiang.html"


OWNER_ACTS = {"/api/commands", "/api/cmd", "/api/say", "/api/plan", "/api/item/new", "/api/item/ai", "/api/session/start", "/api/item/chat-done",
              "/api/session/pickup"}   # the owner asks 小清 to do something: it runs now, whatever the hours


def _sync_work_hours(root, run):
    """The chosen hours are the work hours everywhere: the brief counts them, and chats are extracted in full within
    them (outside, only urgent lines). 一直运行 puts the chat hours back to their usual."""
    from datetime import datetime, timedelta
    from .config import load as load_config, save as save_config
    config = load_config(root / "config.yaml")
    config.work_start, config.work_end = run["start"], run["end"]
    if run["mode"] == "always":
        config.chat_extract_from, config.chat_extract_until = "08:30", "22:00"
    else:
        begin = datetime.strptime(run["start"], "%H:%M") - timedelta(minutes=run["lead"])
        config.chat_extract_from, config.chat_extract_until = begin.strftime("%H:%M"), run["end"]
    save_config(root / "config.yaml", config)


_WAITING = {"at": 0.0, "root": "", "text": ""}


def _ai_waiting(root):
    """While an AI is out: which sorting work is waiting for it (「整理聊天」, 「整理会议」…), checked at most once a
    minute (it reads the queues)."""
    import time as _time
    if _WAITING["root"] == str(root) and _time.monotonic() - _WAITING["at"] < 60:
        return _WAITING["text"]
    text = ""
    try:
        from .config import load as load_config
        from .drive import WORK_WORDS, has_sorting_for
        kind = has_sorting_for(root, load_config(root / "config.yaml"))
        text = WORK_WORDS.get(kind, "") if kind else ""
    except Exception:
        pass
    _WAITING.update(at=_time.monotonic(), root=str(root), text=text)
    return text


def _subs_with_models(root, config, subs):
    """Each subscription with the models it really answers with. Signed in (or the account changed) and not tried yet
    for this sign-in: tried now in the background; the page shows 「正在拉取可用的模型」 meanwhile."""
    from . import accounts, modelcheck
    out = []
    for x in subs:
        x = dict(x)
        name = x.get("name")
        if name in modelcheck.FIELD and x.get("installed") and x.get("state") not in ("没装", "没登录"):
            chosen = next((a.get("id") for a in x.get("accounts") or [] if a.get("chosen")), "")
            sig = f"{x.get('state')}|{x.get('who') or ''}|{chosen}"
            known = modelcheck.known(root, name) or {}
            if known.get("sig") != sig:
                modelcheck.check_later(root, config, name, sig=sig)
                known = {}
            x["models"] = [{"value": m["value"], "label": modelcheck.named(x["name"], m)} for m in known.get("models") or []]
            if known.get("at") and not x["models"]:   # tried for this sign-in, and nothing answered: say so, not 「不清楚」
                why = next(iter((known.get("failed") or {}).values()), "")
                x["state"] = "用不了"
                if name == "gemini" and "aistudio.google.com" in str(why):
                    from .engines import GEMINI_LOGIN_HELP
                    x["detail"] = GEMINI_LOGIN_HELP
                else:
                    x["detail"] = str(why)[:140] or "当前账号没有可用模型，请检查连接。"
            x["models_at"] = known.get("at", "")
            x["checking"] = modelcheck.busy(name)
        out.append(x)
    return out


def token(root):
    """The one token the page and the service share. Made once; two copies starting at the same moment get the same
    one (only one of them can create the file), so a page from one is never refused by the other."""
    from .spaces import token_path
    path = token_path(root)
    for _ in range(3):
        try:
            value = path.read_text().strip()
            if re.fullmatch(r"[0-9a-f]{32}", value):
                return value
            path.unlink()   # unreadable or cut short: make a new one below
        except FileNotFoundError:
            pass
        except OSError:
            pass
        path.parent.mkdir(parents=True, exist_ok=True)
        value = secrets.token_hex(16)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue   # the other copy made it first: read theirs
        with os.fdopen(fd, "w") as out:
            out.write(value)
        return value
    raise OSError("超级清单的访问令牌写不进去：看看数据目录 state/ 能不能写。")


# ---- the data the page shows -------------------------------------------------------------------------

def _url(value):
    if not value:
        return None
    m = re.search(r"\((https?://[^)\s]+)\)", str(value))
    if m:
        return m.group(1)
    m = re.search(r"https?://\S+", str(value))
    return m.group(0).rstrip("]") if m else None


def _clean(text):
    text = re.sub(r"<cite[^>]*>|</cite>", "", str(text or ""))
    return re.sub(r"<[^>]+>", "", text).strip()


def _first(value):
    return (value or [None])[0] if isinstance(value, list) else value


def _day(value):
    return str(value)[:10] if value else None


def _hm(value):
    v = str(value or "")
    return f"{v[5:10]} {v[11:16]}".strip() if len(v) >= 16 else v[5:10]


def _num(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _full_at(value, now=None):
    """Session times come as 'YYYY-MM-DD HH:MM[:SS]' or (local sessions) 'MM-DD HH:MM': one comparable form,
    'YYYY-MM-DD HH:MM'. A month-day without a year is this year, or last year when that would be in the future."""
    text = str(value or "").replace("T", " ").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:16]
    if re.match(r"^\d{2}-\d{2}", text):
        now = now or datetime.now(TZ)
        year = now.year - (1 if text[:5] > now.strftime("%m-%d") else 0)
        return f"{year}-{text}"[:16]
    return text[:16]


def _handed_view(root, item):
    from .itemwork import handed_of
    h = handed_of(root, item["rid"]) or {}
    if not h:
        return None
    s = next((x for x in item.get("sessions") or [] if x.get("job") == h.get("job")), None)
    return {"at": str(h.get("at") or "")[5:16].replace("T", " "), "done": h.get("done") or "", "next": h.get("next") or "",
            "choices": h.get("choices") or [], "job": h.get("job"), "returned": bool(h.get("returned")),
            "open_with": (s or {}).get("open_with") or "", "can_open": bool(s and s.get("can_open"))}


def _conversations(root, items, running, external):
    """对话中心: 小清's own chats and ALL AI sessions working (or that worked) on items (Claude / Codex / Cindy / Gemini),
    each tagged with its real unified project name, status, item number, and native open link so every task run can be
    traced by project from inside 小清's chat sidebar."""
    from . import projects as proj_store, xiaobo_chat
    by_n = {i.get("n"): i for i in items}
    proj_names = {p["id"]: p["name"] for p in proj_store.all(root)}

    def proj_of_item(it):
        if not it:
            return ""
        pid = it.get("project")
        if pid in proj_names:
            return proj_names[pid]
        if isinstance(pid, str) and pid.strip():
            return pid.strip()
        p_plan = ((it.get("plan") or {}).get("plan") or {}).get("project") or {}
        if isinstance(p_plan, dict) and p_plan.get("name"):
            return str(p_plan["name"])
        return str((it.get("origin") or {}).get("group") or "")

    def about(n, cwd=""):
        it = by_n.get(n) or {}
        origin = it.get("origin") or {}
        pname = proj_of_item(it)
        if not pname and cwd:
            hit = proj_store.find_by_folder(root, cwd)
            if hit:
                pname = hit["name"]
        return {"items": [n] if n else [], "project": pname,
                "initiator": {"会议": "会上提出", "聊天": "聊天来的", "手动": "你新建的", "飞书任务": "飞书任务"}.get(origin.get("kind"), "")}

    out = []
    for c in (xiaobo_chat.conversations(root) or []):   # 和小清的对话
        out.append({"kind": "xiaobo", "id": c.get("id"), "title": c.get("title"), "at": c.get("at"),
                    "project": c.get("project") or "", "engine": c.get("engine") or "", "who": "你和小清",
                    "status": "回复中" if c.get("thinking") else "", "items": [], "can_open": False})
    seen = set()
    # Combine running + recent external + persisted historical item sessions (newest first, sessions with real id first)
    all_sessions = list(running or []) + list(external or [])
    for it in items:
        for s in it.get("sessions") or []:
            all_sessions.append({**s, "n": it.get("n")})
    all_sessions.sort(key=lambda s: (0 if (s.get("session") or s.get("link")) else 1))
    def _norm_drv(s):
        raw = f"{s.get('driver') or ''} {s.get('engine') or ''}".lower()
        for k in ("cindy", "claude", "gpt", "codex", "gemini"):
            if k in raw:
                return "gpt" if k == "codex" else k
        return raw.strip() or "ai"

    item_convs = []
    seen_item_driver = set()
    for s in all_sessions:
        job = s.get("native_job") or s.get("job")
        dedupe = (s.get("driver") or "", s.get("session") or s.get("link") or job or "")
        n = s.get("n")
        drv_key = (n, _norm_drv(s)) if n else None
        if not job or job in seen or (dedupe[1] and dedupe in seen):
            continue
        if drv_key and not (s.get("session") or s.get("link")) and drv_key in seen_item_driver:
            continue
        seen.add(job)
        if dedupe[1]:
            seen.add(dedupe)
        if drv_key:
            seen_item_driver.add(drv_key)
        meta = about(n, cwd=s.get("cwd") or "")
        working = s.get("status") in ("open", "running", "sending", "queued") or bool(s.get("working"))
        at = _full_at(s.get("started") or s.get("at"))
        item_convs.append({
            "kind": "item", "id": job, "n": n,
            "title": (by_n.get(n) or {}).get("title") or s.get("title") or "这段对话",
            "at": at, "project": meta["project"], "initiator": meta["initiator"],
            "items": meta["items"], "engine": s.get("engine") or "", "driver": s.get("driver") or "",
            "status": "回复中" if working else "已结束",
            "working": working, "local": bool(s.get("local")), "open_with": s.get("open_with") or "",
            "can_open": bool(s.get("can_open") or s.get("native_job") or s.get("job")),
        })
    item_convs.sort(key=lambda x: x["at"], reverse=True)               # newest first,
    item_convs.sort(key=lambda x: not x["working"])                     # the ones still working on top (stable)
    return out + item_convs[:80]


def cloud_action(root, body, *, after_reply=None):
    """(status, reply) for one account action from the page. Tokens and keys never go into a reply."""
    from . import cloudaccount as ca
    from .config import load as load_config
    op, config = str(body.get("op") or ""), load_config(root / "config.yaml")
    def finish(action):
        if after_reply is None:
            action()
        else:
            after_reply.append(action)

    def landed(result, extra=None):
        """A sign-in finished. Another account's space: stop this one's AI employee and restart into that space."""
        if result.get("switch"):
            from . import spaces
            def handover():
                try:
                    spaces.stop_worker(root)
                finally:
                    spaces.restart_soon()
            finish(handover)
            return 200, {"ok": True, **result, "restarting": spaces.restartable}
        return 200, {"ok": True, **result, **(extra() if extra else {})}
    try:
        dev = _dev_login(root)
        if dev and op in dev.OPS:
            return landed(dev.login(root, config, body))
        if op not in {"methods","login","poll","cancel","email_code","email_login","apple_native_start","apple_native_complete","logout","account_deletion","cancel_deletion"}:
            from .account_gate import require
            from .models import MatrixError
            try:require(root)
            except MatrixError as exc:return 401,{"ok":False,"reply":str(exc)}
        if op == "methods":
            return 200, {"ok": True, "methods": ca.methods(root, config, str(body.get("region") or next(iter(ca.servers(config)), "global")))}
        if op == "account_deletion":
            result=ca.call(root,"POST","/v1/account/deletion",{"confirmation":"确认注销超级清单账号"})
            ca.sync(root)
            return 200, {"ok":True, **result,"cloud":ca.view(root,config)}
        if op == "cancel_deletion":
            result=ca.call(root,"DELETE","/v1/account/deletion")
            ca.sync(root)
            return 200, {"ok":True, **result,"cloud":ca.view(root,config)}
        if op == "apple_native_start":
            return 200, {"ok":True, **ca.start_apple_native(root,config,str(body.get("region") or ""),str(body.get("client_id") or ""))}
        if op == "apple_native_complete":
            return landed(ca.complete_apple_native(root,body.get("state"),body.get("id_token"),body.get("code")))
        if op == "login":
            out = ca.start_login(root, config, str(body.get("region") or ""), str(body.get("provider") or ""))
            webbrowser.open(out["url"])
            return 200, {"ok": True, **out}
        if op == "poll":
            return landed(ca.poll_login(root))
        if op == "email_code":
            return 200, {"ok": True, **ca.email_code(root, config, str(body.get("region") or ""), body.get("email"))}
        if op == "email_login":
            return landed(ca.email_login(root, config, str(body.get("region") or ""), body.get("email"), body.get("code")),
                          lambda: {"cloud": ca.view(root, config)})
        if op == "cancel":
            ca.cancel_login(root)
        elif op == "logout":
            ca.logout(root)
            from . import spaces
            def pause():
                try:
                    spaces.stop_worker(root)
                finally:
                    if spaces.pause_sources:
                        spaces.pause_sources()
            finish(pause)
        elif op == "refresh":
            ca.sync(root)
        elif op == "rename":
            ca.rename_device(root, str(body.get("id") or ""), body.get("name"))
            ca.sync(root)
        elif op == "remove":
            ca.remove_device(root, str(body.get("id") or ""))
            ca.sync(root)
        elif op == "qr":
            return 200, {"ok": True, **ca.phone_qr(root)}
        elif op == "qr_status":
            return 200, {"ok": True, **ca.phone_qr_status(root, str(body.get("id") or ""))}
        elif op == "qr_confirm":
            return 200, {"ok": True, **ca.phone_qr_confirm(root, str(body.get("id") or ""), body.get("code"))}
        elif op == "qr_cancel":
            return 200, {"ok": True, **ca.phone_qr_cancel(root, str(body.get("id") or ""))}
        elif op == "wechat":
            return 200, {"ok": True, **ca.wechat_choices(root)}
        elif op in ("sources_keep", "membership_choose"):   # 降级后超过免费版的来源种类：用户选要继续读的，其余停读（授权和数据不动）
            from . import membership
            membership.choose(root, config, list(body.get("keep") or []))
        elif op == "membership_view":   # 只读：各来源种类、哪些在读、哪些因额度暂停、可选几种
            from . import membership
            return 200, {"ok": True, "membership": membership.summary(root, config)}
        elif op == "wechat_keep":
            return 200, {"ok": True, **ca.wechat_choose(root, list(body.get("keep") or []))}
        else:
            return 400, {"ok": False, "reply": "不认识这个操作"}
    except ca.CloudError as exc:
        return (503 if isinstance(exc, ca.Unreachable) else 400), {"ok": False, "reply": exc.message, "code": exc.code}
    return 200, {"ok": True, "cloud": _cloud_view(root, config)}


def organization_action(root, body):
    from . import organization
    from .snapshot import _snapshot
    from .models import MatrixError
    nums=body.get("numbers")
    if not isinstance(nums,list) or not nums or len(nums)>300 or any(type(n) is not int for n in nums):
        raise MatrixError("请选择有效的事项编号。")
    rows=_snapshot(root).get("rows") or []
    ids={_num(r.get("编号")):r.get("record_id") for r in rows}
    if any(not ids.get(n) for n in nums):raise MatrixError("部分事项已不存在，本次没有修改。")
    return organization.edit(root,[ids[n] for n in nums],ownership=body.get("ownership"),participants=body.get("participants"),request_id=body.get("request_id"),revisions=body.get("revisions"))


def _dev_login(root):
    """The developer account's sign-in (devlogin.py): only in a source checkout, and only with its switch on.
    Packaging removes the module, so an installed app never has it."""
    try:
        from . import devlogin
    except ImportError:
        return None
    return devlogin if devlogin.enabled(root) else None


def login_state(root,gate):
    from . import cloudaccount
    from .config import load
    config=load(Path(root)/"config.yaml")
    cloud={"servers":{k:True for k in cloudaccount.servers(config)},"regions":cloudaccount.REGIONS,"methods":{},"logged_in":gate['state'] not in {"login"},"legal":cloudaccount.legal(config)}
    if _dev_login(root):
        cloud["dev_login"]=True   # 登录页据此加载 ui/devlogin.js
    return {"gate":gate,"page":page_version(),"today":datetime.now(TZ).date().isoformat(),"items":[],"threads":{},"deliverables":{},"inbox":[],"worker":{},"settings":{"cloud":cloud},"commands":[]}


def build_state(root, *, recent_commands=None):
    from . import account_gate, thread
    root = Path(root)
    gate = account_gate.status(root)
    if not gate["allowed"]:
        return login_state(root, gate)
    with thread.settings_reader(root):
        return _ready_state(root, gate, recent_commands)


def _ready_state(root, gate, recent_commands):
    from . import inbox, positioning, thread, task_calendar
    from .snapshot import _snapshot
    from .workenv import is_running, read_status
    broken = {}

    def part(name, fn, default):
        """One part of the page. If it fails the page still opens: that part is left empty and says why."""
        try:
            return fn()
        except Exception as exc:
            import traceback
            from .redact import debug
            debug(f"page part {name}: {type(exc).__name__}: {exc}", root)
            broken[name] = "这一部分暂时没能显示，详细情况已记在本机调试日志里"
            activity.swallowed(root, f"app.build_state.{name}", exc)
            print(f"超级清单页面「{name}」出错：", traceback.format_exc(), file=sys.stderr, flush=True)
            return default
    # A command may finish while items are being read. An older item snapshot must never certify it as done.
    commands = recent_commands() if recent_commands is not None else []
    snap = part("事项", lambda: _snapshot(root), {})
    rows = snap.get("rows") or []
    n_of = {r.get("record_id"): _num(r.get("编号")) for r in rows}
    history = part("对话记录", lambda: thread.history(root), {})
    from .reply_timing import measure
    timings, timing_summary = part("回复速度", lambda: measure(history, datetime.now(TZ)), ({}, {}))
    closures = part("完成记录", lambda: thread.closures(root), {})
    try:
        from . import sessions as ai_sessions
        from .local_sessions import recover_cindy
        sessions_of, running_sessions = ai_sessions.by_item(root, recover=recover_cindy), ai_sessions.running(root)
    except Exception:
        sessions_of, running_sessions = {}, []
    items, threads, deliverables = [], {}, {}
    try:  # which items the owner strung together, and which look related but are not linked yet
        from . import itemlinks
        linked = itemlinks.pairs(root)
        by_ai = {pair for pair, who in itemlinks.made_by(root).items() if who == "AI"}
    except Exception:
        linked, by_ai = [], set()
    before_of, after_of, ai_of = {}, {}, {}
    for a, b in linked:
        if n_of.get(a) is not None and n_of.get(b) is not None:
            if (a, b) in by_ai:  # the page marks these, so a wrong guess is easy to spot and undo
                ai_of.setdefault(a, []).append(n_of[b])
                ai_of.setdefault(b, []).append(n_of[a])
            after_of.setdefault(a, []).append(n_of[b])
            before_of.setdefault(b, []).append(n_of[a])
    titled = [(r["record_id"], r.get("标题") or "") for r in rows if n_of.get(r.get("record_id")) is not None and not r.get("排除本人提醒")]

    parent_of = {r.get("record_id"): _first(r.get("父事项")) for r in rows}

    from .textmatch import pairs, subject, overlap
    title_pairs = {rid: pairs(subject(title)) for rid, title in titled}

    def suggest(rid, title):
        signature = title_pairs.get(rid) or pairs(subject(title))
        joined = {x for pair in linked if rid in pair for x in pair}
        joined |= {parent_of.get(rid)} | {c for c, p in parent_of.items() if p == rid}  # its own 备材料 / parent
        scored = sorted(((overlap(signature, title_pairs[other]), other) for other, t in titled if other != rid and other not in joined), reverse=True)
        return [n_of[other] for score, other in scored[:3] if score >= 0.45]
    from .config import load as load_config
    cfg = part("本机配置", lambda: load_config(root / "config.yaml"), None)

    def add_item(r):   # one item at a time: a broken record is left out and named, the rest still shows
        n = n_of.get(r.get("record_id"))
        if n is None:
            return
        parent = _first(r.get("父事项"))
        url = _url(r.get("交付物链接"))
        item = {"n": n, "rid": r["record_id"], "title": r.get("标题") or "", "who": r.get("执行方") or "", "status": r.get("状态") or "",
                "due": _day(r.get("截止日")), "progress": r.get("进度") or "", "blocker": r.get("卡点"), "url": url,
                "summary": r.get("预做结果摘要"), "quote": _clean(r.get("原话引用")), "source": r.get("来源"),
                "source_url": _url(r.get("来源链接")), "criterion": r.get("完成标准"), "extra": r.get("补充材料"),
                "rejected": r.get("退回意见"), "parent": n_of.get(parent), "next": r.get("下一步动作"),
                "prep": prep_cleanup.is_prep(r),   # an old 备材料 left over: never a row of its own (prep_cleanup folds it in)
                "finished": _day(r.get("完成时间")), "hidden": bool(r.get("排除本人提醒")),
                "updated": str(r.get("更新时间") or "")[:19], "created": str(r.get("创建时间") or "")[:19],
                "finished_at": str(r.get("完成时间") or "")[:16].replace("T", " "),
                "reply_timing": timings.get(r["record_id"]), "closed": closures.get(r["record_id"]), "sessions": sessions_of.get(r["record_id"], []),
                "before": before_of.get(r["record_id"], []), "after": after_of.get(r["record_id"], []),
                "ai_linked": ai_of.get(r["record_id"], []),
                "related": suggest(r["record_id"], r.get("标题") or "") if linked is not None else [],
                "draft_reply": part("回复草稿", lambda: _draft_reply(root, r, cfg), None),
                "draft_notice": part("群通知草稿", lambda: _draft_notice(root, r, cfg), None)}
        item["dates"] = task_calendar.item_dates(item)
        items.append(item)
        h = history.get(r["record_id"], {})
        msgs = [{"at": _hm(r.get("创建时间")), "from": "system", "kind": "say", "text": f"从{item['source'] or '手动'}进表"}] \
            if r.get("创建时间") else []
        msgs += h.get("messages", [])
        dv = h.get("deliverables") or []
        if not dv and url:  # delivered before 小清 kept versions
            dv = [{"v": 1, "at": _hm(r.get("完成时间")), "summary": item["summary"] or "", "url": url, "confirm": "", "assumptions": [], "sources": []}]
        if dv and not any(m["kind"] == "deliver" for m in msgs):
            msgs += [{"at": v["at"], "from": "ai", "kind": "deliver", "text": v["summary"] or "交付", "url": v["url"], "driver": "AI"} for v in dv]
        threads[n], deliverables[n] = msgs, dv

    for r in rows:
        part(f"事项 #{_num(r.get('编号')) or r.get('record_id')}", lambda r=r: add_item(r), None)
    try:  # which project each item is in: where the owner put it, or a guess shown as a guess
        from . import projects
        project_list, placed = projects.all(root), projects.place(root, rows)
    except Exception:
        project_list, placed = [], {}
    for item in items:
        item["project"], item["project_by"] = placed.get(item["rid"], (None, None))
    from . import local_sessions
    external = part("本机 AI 会话", lambda: local_sessions.view(root, sessions_of, running_sessions, items), [])
    from . import cindy_pickup
    part("Cindy 已送达的原对话", lambda: cindy_pickup.delivered_sessions(root, sessions_of), None)
    pickups = part("Cindy 接手", lambda: cindy_pickup.latest(root), {})
    from . import aidrivers
    handed = part("单件交给的 AI", lambda: aidrivers.assignments(root), {})
    from . import taskmodels
    item_models = taskmodels.overrides(root)
    provider_assignments = part("单件供应商", lambda: thread.setting(root, "provider:for", {}) or {}, {})
    from . import versions as version_store
    in_version = {}
    for v in part("项目和版本", lambda: version_store.all(root), []):
        for x in v["items"]:
            in_version[x["rid"]] = {"id": v["id"], "name": f"{v['project']} · {v['name']}", "status": v["status_label"]}
    from . import xiaobo
    for item in items:
        item["version"] = in_version.get(item["rid"])
        item["plan"] = part("小清的计划", lambda: xiaobo.view(root, item["rid"]), None)
        item["carried"] = part("带给 AI 的记忆", lambda: _carried(root, item["rid"]), None)
        item["cindy_pickup"] = pickups.get(item["rid"])
        item["ai_for"] = handed.get(item["rid"])   # handed to one AI on its own; None = the AI chosen in settings
        item["provider_for"] = provider_assignments.get(item["rid"])
        item["task_model"] = item_models.get(item["rid"])
        item["sessions"] = sessions_of.get(item["rid"], [])
        if item["progress"] == "交给你接着聊":   # itemwork.HANDED: handed to the owner to talk through: what to decide, which conversation it was
            item["handed"] = part("交给你接着聊", lambda: _handed_view(root, item), None)
    part("来源和人", lambda: _origins(root, rows, items), None)
    from . import organization
    part("事项归属", lambda: organization.decorate(root, rows, items, project_list, placed), None)
    part("看起来办完了", lambda: _done_hints(root, items), None)
    part("交付规格和这一轮", lambda: _work_views(root, items), None)
    from . import drive
    ws, running = part("AI 员工状态", lambda: (read_status(root), is_running(root)), ({}, False))
    jobs = part("正在做的活", lambda: drive.open_jobs(root), [])

    def minutes(at):
        try:
            return max(0, int((datetime.now(TZ) - datetime.fromisoformat(at)).total_seconds() // 60))
        except (TypeError, ValueError):
            return 0
    doing = [{"n": j.get("n"), "kind": j["kind"], "title": j.get("title") or "", "driver": j.get("driver_label") or j.get("driver") or "AI",
              "job": j["id"], "since": j.get("created"), "steps": (j.get("ref") or {}).get("steps") or [],
              "step": j.get("step") or "", "minutes": minutes(j.get("created"))} for j in jobs]
    current = next((d for d in doing if d["kind"] == "item"), doing[0] if doing else None)
    last = ws.get("last") or None
    worker = {"running": running or bool(jobs), "current": current, "doing": doing, "drivers": part("AI 列表", lambda: drive.drivers(root), []),
              "queue": [n_of.get(q.get("record_id")) for q in (ws.get("queue") or []) if n_of.get(q.get("record_id"))] if running else [],
              "last": {"n": _num(last.get("n")), "title": last.get("title"), "outcome": last.get("outcome"), "text": last.get("text"),
                       "time": str(last.get("at", ""))[11:16]} if last else None}
    part("过去的提醒自动收起", lambda: inbox.settle(root), 0)
    box = [{"id": m["id"], "time": m["time"] if m["day"] == datetime.now(TZ).date().isoformat() else m["day"][5:] + " " + m["time"],
            "title": m["title"], "text": m["summary"], "kind": m["kind"], "n": (m["refs"] or [None])[0], "refs": m["refs"] or [],
            "blocks": m["blocks"], "at": str(m.get("at") or "")[:19], "read": m["read"]}  # blocks: the whole message, opened in place
           for m in part("动态", lambda: inbox.messages(root, 150), [])]
    judged = {n_of[rid]: j for rid, j in part("判断记录", lambda: thread.judgments(root), {}).items() if n_of.get(rid)}
    settings = {"auto_assign": bool(thread.setting(root, "auto_assign", False)),
                "builtin_driver": True if not aidrivers_external() else bool(thread.setting(root, "builtin_driver", True)),
                "engine": thread.setting(root, "engine", "codex"),
                "onboarded": bool(thread.setting(root, "onboarded", False)),
                "guide_version": int(thread.setting(root, "guide_version", 0) or 0),   # which first-run guide the owner went through
                "prework_enabled": bool(getattr(cfg, "prework_enabled", False)),
                "worker_mcp": bool(getattr(cfg, "worker_mcp_tools", False)),
                "worker_sandbox": bool(getattr(cfg, "worker_sandbox", False))}
    settings["work_root"] = part("干活的文件夹", lambda: str(__import__("agent_matrix.ownerdir", fromlist=["x"]).work_root(root)), "")
    settings["engine_sort"] = thread.setting(root, "engine_sort", settings["engine"] if settings["engine"] != "cindy" else "codex")
    from . import context_sources
    settings["context_sources"] = part("资料来源", lambda: context_sources.view(root, cfg, gate.get("user")), {}) if cfg else {}
    settings["sourcesetup"] = part("来源接入", lambda: _sourcesetup().view(root), {})   # each source that is on: how far connecting it got
    settings["pickup_buddy"] = (root / "state/cindy-pickup.json").is_file()
    settings["cindy_project"] = thread.setting(root, "cindy_project", "")
    from . import approvals
    settings["dev_mode"] = approvals.mode(root)
    settings["people"] = part("人的分组", lambda: _people_tags(root), {})   # who the owner marked as 客户 / 同事
    settings["work_mode"] = part("做事方式", lambda: _specs_module().mode(root), "auto")
    settings["work_style"] = part("做事方式的三个选择", lambda: {**_specs_module().style(root), "text": _specs_module().describe(_specs_module().style(root))}, {})
    settings["positioning"] = part("你主要做什么", lambda: positioning.get(root), {})
    settings["xiaobo"] = part("小清", lambda: _xiaobo_view(root), {})
    settings["catalog"] = part("我的交付物整理到哪了", lambda: {k: thread.setting(root, f"catalog:{k}", "") for k in ("asked", "at", "tried")}, {})
    settings["specs"] = part("交付规格", lambda: _spec_cards(root), [])
    settings["aisources"] = part("本机其他 AI 的资料", lambda: _aisources_module().overview(root), [])
    waiting = [{**a, "n": n_of.get(a.get("record_id"))} for a in approvals.pending(root)]
    try:
        from . import local_sessions
        settings["cindy"] = local_sessions.cindy_status(root)
        if settings["cindy"].get("installed"):
            settings["cindy"]["setup_text"] = local_sessions.cindy_setup_text(root)
    except Exception:
        settings["cindy"] = {}
    try:
        from . import aidrivers
        settings["drivers"] = aidrivers.known(root) if aidrivers_external() else []
    except Exception as exc:
        activity.swallowed(root, "app.drivers", exc)
        settings["drivers"] = []
    settings["engine_tests"] = {k: thread.setting(root, f"engine_test:{k}", None) for k in ("codex", "claude", "gemini", "api")}
    from .engines import fallback_engine
    settings["engine_fallback"] = fallback_engine(root) or ""   # 叫不醒时谁来顶上; "" = nobody
    try:  # waking the AIs in other apps, and whether the built-in driver stands in for one right now
        from . import wakeup
        settings["wake"] = wakeup.status(root) if aidrivers_external() else {}
    except Exception as exc:
        activity.swallowed(root, "app.wake", exc)
        settings["wake"] = {}
    try:  # where conversations open and items are picked up (设置 → AI 对话)
        from . import local_sessions
        found = local_sessions.apps(cfg)
        settings["models"] = {"codex": cfg.worker_model, "claude": cfg.worker_claude_model, "gemini": cfg.worker_gemini_model}
        from . import modelcheck, taskmodels
        settings["task_models"] = taskmodels.view(root, cfg)
        settings["model_lists"] = {n: {**(modelcheck.known(root, n) or {}), "checking": modelcheck.busy(n)} for n in ("codex", "claude", "gemini")}
        settings["want_feishu"] = bool(thread.setting(root, "want_feishu", False))
        settings["want_slack"] = bool(thread.setting(root, "want_slack", False))
        settings["want_wechat"] = bool(thread.setting(root, "want_wechat", False))
        for want in ("want_wecom", "want_dingtalk", "want_mail", "want_telegram"):
            settings[want] = bool(thread.setting(root, want, False))
        from . import setupshim
        settings["setup_prompt"] = ""   # 「AI 提示词驱动」已停用并隐藏：不再把引导词交给页面
        settings["part_prompts"] = {}
        settings["setup"] = setup_view(root)   # what the owner asked the driving AI to set up, and how far it got
        from . import cloudaccount   # 超级清单账号: what the page shows, read from this computer only (no network, no tokens)
        settings["cloud"] = _cloud_view(root, cfg)
        settings["gemini_key"] = bool(cfg.worker_gemini_api_key)   # only whether one is set; the key itself never leaves the config
        from . import worktime   # 运行时间: the owner's choice, and whether 小清 runs right now
        from . import tidytime   # 整理时间: when the day's round of sorting runs (shown with 运行时间)
        settings["run"] = {**worktime.get(root), "state": worktime.state(root), "tidy": tidytime.view(root)}
        from .engines import API_FORMATS, API_PROVIDERS, api_format, api_target
        from . import api_profiles
        settings["provider_setup"] = api_profiles.view(root, cfg)
        settings["role_profiles"] = {k: thread.setting(root, k + "_profile", "") for k in api_profiles.ROLE_KEYS}
        listed = modelcheck.known(root, "api") or {}
        settings["api"] = {"provider": cfg.worker_api_provider, "base": cfg.worker_api_base_url, "model": cfg.worker_api_model,
                           "key": bool(cfg.worker_api_key), "target": api_target(cfg), "format": api_format(cfg),
                           "formats": API_FORMATS, "providers": [{"id": k, **v} for k, v in API_PROVIDERS.items()],
                           # the provider's own list for this address and key (a list fetched for another key is not this one's)
                           "list": listed if listed.get("sig") == modelcheck.api_sig(cfg) else {}}
        from . import hymem   # 检索增强: the settings without the keys, and how far writing has got
        settings["memory_boost"] = {"enabled": cfg.memory_boost_enabled, "base_url": cfg.memory_base_url, "has_key": bool(cfg.memory_api_key),
                                    "llm": cfg.memory_llm_model, "embed_base_url": cfg.memory_embed_base_url, "has_embed_key": bool(cfg.memory_embed_api_key),
                                    "embed": cfg.memory_embed_model, "dims": cfg.memory_embed_dims, "installed": hymem.installed(),
                                    "ready": hymem.ready(cfg), "presets": hymem.PRESETS, "status": hymem.status(root)}
        settings["me"] = {"name": cfg.owner_name, "aliases": cfg.owner_aliases}
        settings.update(intake_mode=cfg.intake_mode, brief_channel=cfg.brief_channel, lark_brand=cfg.lark_brand,
                        intake={k.removeprefix("intake_"): _intake(cfg, k.removeprefix("intake_")) for k in INTAKE_KEYS},
                        sources={"meetings": cfg.meeting_watch_enabled, "chats": cfg.chat_watch_enabled, "tasks": cfg.feishu_tasks_enabled,
                                 "wecom": cfg.wecom_enabled, "dingtalk": cfg.dingtalk_enabled, "mail": cfg.mail_enabled})
        settings.update(apps=found, pickup_app=local_sessions.pickup_choice(root, found),
                        gpt_open=local_sessions.gpt_open_choice(root, found))
    except Exception as exc:
        activity.swallowed(root, "app.build_state", exc)
    from .intake_suggestions import pending as pending_suggestions
    return {"demo": False, "commands": commands, "suggestions": part("收进建议", lambda: pending_suggestions(root), []), "gate":gate, "page": page_version(), "today": datetime.now(TZ).date().isoformat(), "generated_at": datetime.now(TZ).strftime("%H:%M:%S"),
            "settings": settings, "judgments": judged, "reply_timing_summary": timing_summary,
            "guide": "",   # 同上：接入说明不再对页面公开
            **part("记忆", lambda: memory_view(root, items), {}),
            **part("通讯录", lambda: _contacts_view(root, items), {"people": [], "meetings": []}),
            "appointments": part("日程", lambda: task_calendar.appointments(root), []) if any(settings.get("sources", {}).get(k) for k in ("meetings", "wecom", "dingtalk")) or any(settings["context_sources"].get(k, {}).get("enabled") for k in ("google_workspace", "microsoft_workspace")) else [],
            "snapshot_at": str(snap.get("at") or "")[11:16], "items": items, "projects": project_list, "threads": threads, "deliverables": deliverables,
            "worker": worker, "approvals": waiting, "inbox": box, "running": running_sessions, "local_sessions": external,
            "settling_chats": part("正在沟通中", lambda: _settling_chats(root, cfg), []),
            "reminders": part("在等的事", lambda: _reminders_view(root, snap.get("rows") or []), []),
            "conversations": part("对话中心", lambda: _conversations(root, items, running_sessions, external), []),
            "permissions": part("系统权限", lambda: _permissions_module().cached(root, cfg), {}),
            "system": {**part("系统状态", lambda: system_info(root, cfg), {}), "store": part("存储", lambda: store_info(root), {}),
                       "update": part("版本更新", lambda: _update_status(root), {})}, "bugs": _bugs(root), "build": _build_info(), "broken": broken}


def _work_views(root, items):
    """item["work"]: the kind of deliverable, how settled its spec is, the 做事方式, and what the AI handed in besides the
    deliverable: the outline waiting for the owner, the review it did (自审), from the item's kept folder."""
    from . import specs, thread
    overrides = thread.setting(root, "work_mode:items", {}) or {}
    default_mode = specs.mode(root)
    for item in items:
        own = overrides.get(item["rid"], "")
        mode = own if own in specs.MODES else default_mode
        folder = Path(root) / "state/work" / item["rid"]
        p = specs.read_plan(folder) if folder.is_dir() else None
        if not p:
            item["work"] = {"mode": mode, "own_mode": own}
            continue
        def read(name):
            try:
                return (folder / name).read_text(encoding="utf-8")
            except OSError:
                return ""
        review = [ln.strip() for ln in read("自审.md").splitlines() if ln.strip() and not ln.startswith("#")]
        kind = p.get("kind") or ""
        item["work"] = {"kind": kind, "spec": specs.state(root, kind)["label"] if kind else "", "mode": mode,
                        "lessons": specs.lessons(root, kind) if kind and item.get("status") not in ("完成", "取消") else [],
                        "own_mode": own, "outline": read("提纲.md")[:6000],
                        "waiting_outline": bool(p.get("outline")) and bool(read("提纲.md")) and item.get("status") == "卡住",
                        "review": review[:30], "fixed": sum(1 for ln in review if "改" in ln[:6])}


def _xiaobo_view(root):
    """设置 → AI 做事 → 小清: the folders it may read, and the skills already on this computer (used as they are)."""
    from . import xiaobo
    skills = xiaobo.installed_skills_cached()
    return {"name": xiaobo.NAME, "access": xiaobo.access(root), "folders": xiaobo.folders(root), "skills": len(skills), "scores": xiaobo.scores(root),
            "skill_names": [s["name"] for s in skills][:300], "dossiers": [d["name"] for d in xiaobo.dossiers(root)]}


def _carried(root, rid):
    """What the last run of this item was given (briefing manifest), for its result: a summary and each memory."""
    from . import briefing
    from .itemwork import record_copy
    try:
        data = json.loads((record_copy(root, rid) / briefing.MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {"summary": briefing.summary(data), "used": data.get("used") or [],
            "items": [{k: x.get(k) for k in ("name", "tier", "chars", "path")} for x in data.get("items") or []][:40]}


def _specs_module():
    from . import specs
    return specs


def _sourcesetup():
    from . import sourcesetup
    return sourcesetup


def _permissions_module():
    from . import permissions
    return permissions


def _aisources_module():
    from . import aisources
    return aisources


def _spec_cards(root):
    """The 记忆模板 page: each kind with its text and pending revision, and for a template its sources and versions."""
    from . import habits
    specs = _specs_module()
    return [{**s, "text": specs.text(root, s["kind"]), "proposal": specs.proposed(root, s["kind"]),
             "template": habits.overview(root, s["kind"]) if s.get("template") else None} for s in specs.overview(root)]


def _contacts_view(root, items):
    """D.people: everyone the owner deals with (contacts.directory), with what 小清 understands about each; D.meetings:
    the meetings with a transcript and who spoke. Items know their chat partner even when the chat was not kept."""
    from . import contacts, keydates
    dates = keydates.view(root, datetime.now(TZ).date())
    extra = [(i.get("origin") or {}).get("person") for i in items] + list(dates)
    for item in items:
        p=item.get("participants") or {}
        extra.extend([p.get("initiator"),p.get("executor"),p.get("feedback"),*(p.get("related") or []),(item.get("ownership") or {}).get("client")])
    asked = contacts._get(root, contacts.ASKED)
    from . import reminders
    me = contacts.self_names(root)
    people = contacts.directory(root, me, [x for x in extra if x])
    now, waiting = datetime.now(TZ), reminders.listing(root)
    for p in people:
        kept = re.sub(r"^#\s+.*\n+", "", contacts.strip_live(contacts.understanding(root, p["name"])).strip())
        try:   # what is going on with them and how to follow up: worked out now, from the items and chats
            going = contacts.live(root, p, items, now, me, dates.get(p["name"]) or [], waiting)
        except Exception as exc:
            activity.swallowed(root, "app.contacts_live", exc)
            going = ""
        p["text"] = "\n\n".join(x for x in (kept, going) if x)
        p["asked"] = p["name"] in asked
        p["enough"] = contacts.enough(p)
        p["style"] = contacts.style(root, p["name"])
        p["dates"] = dates.get(p["name"]) or []
    return {"people": people, "meetings": contacts.meetings(root)[:80]}


def _people_tags(root):
    from . import people
    return people.tags(root)


def _origins(root, rows, items):
    """item["origin"]: the meeting, chat or task list it came from and who it is about (people.origin). A 备材料 made
    from another item has no source of its own: it takes its parent's."""
    from . import people
    from .config import load
    cfg = load(Path(root) / "config.yaml")
    self_names = {"我", "本人", cfg.owner_name, *cfg.owner_aliases} - {"", None}
    meetings, chats = people.known(root, rows)
    tags, alias_map = people.tags(root), people.aliases(root)
    by_rid, by_n = {r.get("record_id"): r for r in rows}, {i["n"]: i for i in items}
    from . import contacts
    for item in items:
        o = item["origin"] = people.origin(by_rid.get(item["rid"]) or {}, item.get("source_url"), meetings, chats, self_names, tags, alias_map)
        if o["kind"] == "会议":   # which meeting, and who said the words it came from (not the owner)
            made = re.match(r"meeting:([^:]+):", str((by_rid.get(item["rid"]) or {}).get("去重键") or ""))   # 企业微信 / 钉钉 meetings
            o["meeting"] = people._param(item.get("source_url"), "meetingId") or (made.group(1) if made else "")
            who = contacts.speaker_at(root, o["meeting"], item.get("quote"))
            o["person"] = people.canonical(who, alias_map) if who and who not in self_names else None
    for item in items:
        parent = by_n.get(item.get("parent"))
        if parent and item["origin"]["kind"] == "手动":
            item["origin"] = parent["origin"]
    nicks = contacts.wecom_nicks(root, self_names)
    for item in items:   # 企业微信外部联系人不显示原始 ID（来源昵称优先，否则「企业微信联系人 末4位」）
        o = item["origin"]
        for field in ("person", "sender", "recipient"):
            if contacts.wecom_id(o.get(field)):
                o[field] = nicks.get(o[field]) or contacts.wecom_label(o[field])


def _done_hints(root, items):
    """item["done_hint"]: the AI found the owner's open item already done somewhere (donecheck), with the words."""
    from . import donecheck
    hints = donecheck.hints(root)
    for item in items:
        h = hints.get(item["rid"])
        if h and not h.get("dismissed") and item.get("status") not in ("完成", "取消"):
            item["done_hint"] = {k: h.get(k) for k in ("evidence", "where", "url", "at")}


def _draft_notice(root, row, config=None):
    """The group notice the AI wrote (e.g. a PR is up), waiting for the owner's 发送 (or already sent)."""
    from . import replies
    return replies.view(root, row["record_id"], replies.NOTICE, config)


def _draft_reply(root, row, config=None):
    from . import replies
    return replies.view(root, row["record_id"], config=config)


def _build_info():
    try:
        from . import bugs
        return bugs.build_info()
    except Exception:
        return {}


def _bugs(root):
    try:
        from . import bugs
        return bugs.all(root)
    except Exception as exc:
        activity.swallowed(root, "app.bugs", exc)
        return []


def _update_status(root):
    try:
        from . import update
        update.check_soon(root)   # looks at the releases page in the background, a few times a day at most
        return update.status(root)
    except Exception as exc:
        activity.swallowed(root, "app.update_status", exc)
        return {}


INTAKE_KEYS = ("intake_tasks", "intake_chats", "intake_meetings")


def _take_waiting_tasks(root, config, commands):
    """Assigned tasks still waiting for the owner's yes are taken in: the AI judges them now when it judges new
    items, else they become the owner's own. Returns their numbers."""
    from . import thread
    from .sources import feishu_tasks
    from .snapshot import _snapshot
    waiting = feishu_tasks.waiting(root, _snapshot(root).get("rows") or [])
    if not waiting:
        return []
    for _, rid in waiting:
        thread.forget_judgment(root, rid)
    numbers = [n for n, _ in waiting]
    if feishu_tasks.judged_by_ai(root):
        from .workenv import kick
        threading.Thread(target=kick, args=(root, config), kwargs={"force": True}, daemon=True).start()
    else:
        commands.submit({"kind": "cmd", "text": " ".join(map(str, numbers)) + " 我来"})
    return numbers


def page_version():
    """Fingerprint of the shell, stylesheet and the complete module graph."""
    try:
        return uiassets.snapshot(PAGE).version
    except OSError:
        return ""


def store_info(root):
    """Where the items live, and how far the Feishu backup is behind."""
    from .monitor import _local_store
    if not _local_store(root):
        return {"local": False}
    from . import itemstore
    st = itemstore.status(root)
    return {"local": True, "pending": st["pending"], "failed": st["failed"], "ok_at": str(st.get("ok_at") or "")[5:16].replace("T", " ")}


def _reminders_view(root, rows):
    from . import reminders
    return reminders.view(root, rows)


def reminder_action(root, body):
    """(status, reply) for 在等的事 on the page: add one, change it, 已告知 / 还没好 / 不等了."""
    from . import reminders
    op = str(body.get("op") or "")
    try:
        if op == "add":
            rid = reminders.add(root, body.get("wait_for"), body.get("then_do") or "", person=str(body.get("person") or ""),
                                record_id=str(body.get("rid") or ""), n=body.get("n"), due=body.get("due") or None,
                                source="watch" if body.get("watch") else "manual", kind="watch" if body.get("watch") else "wait")
            return 200, {"ok": True, "id": rid}
        rid = int(body.get("id") or 0)
        if op == "edit":
            reminders.edit(root, rid, **{k: body[k] for k in ("wait_for", "then_do", "due") if k in body})
        elif op in {"done", "notyet", "cancel", "mine", "merge"}:
            reminders.act(root, rid, op, body.get("n"))
        else:
            return 400, {"ok": False, "reply": "不认识这个操作"}
    except (ValueError, TypeError) as exc:
        return 400, {"ok": False, "reply": str(exc) or "提醒没有保存"}
    return 200, {"ok": True}


def memory_view(root, items):
    """记忆层 for the page: the owner's rules, what waits on a condition, recent decisions, and per item what
    was said about its topic before."""
    from . import memory
    try:
        def moment(m):
            return {"id": m["id"], "kind": m["kind"], "label": memory.KIND_LABEL.get(m["kind"], ""), "text": m["text"],
                    "quote": (m.get("quote") or "")[:200], "source": m.get("source_title") or "", "at": str(m["at"])[5:16],
                    "wait_for": m.get("wait_for"), "due": (m.get("due") or "")[:10] or None, "status": m.get("status")}
        waiting = [moment(m) for m in memory.moments(root, kind="waiting", limit=40) if m["status"] in {"open", "alerted"}]
        recent = [moment(m) for m in memory.moments(root, limit=60) if m["kind"] in {"decision", "open_question"} and m["status"] != "stale"][:20]
        history = {}
        for i in items:
            if i["hidden"] or i["status"] in {"完成", "取消"}:
                continue
            lines = [moment(m) for m in memory.recall(root, f"{i['title']} {i.get('next') or ''}", limit=4)]
            if lines:
                history[i["n"]] = lines
        from .jobstore import open_jobs
        jobs = open_jobs(root)
        scanning = next(({"by": j.get("driver"), "step": j.get("step") or ""} for j in jobs if j["kind"] == "profile"), None)
        from . import tidy, versions
        tidy.quiet_once(root)   # before most changes became quiet: make the quiet ones still waiting
        from . import project_memory
        cards = project_memory.cards(root)
        for card in cards:   # what each AI keeps for this project in its own place (shown there, changed there)
            card["native"] = _native_memories(root, card["id"])
        organizing = next(({"by": j.get("driver"), "step": j.get("step") or ""} for j in jobs if j["kind"] == "organize"), None)
        since = (datetime.now(TZ) - timedelta(days=30)).isoformat(timespec="seconds")
        verdicts = memory.outcomes(root, since=since)
        from . import library
        lib = [{"name": e["name"], "description": e["description"], "sections": [t for t, _ in e["sections"]], "raw": e["raw"]}
               for e in library.entries(root)]
        return {"memory": {"library": lib, "library_problems": library.problems(root), "waiting": waiting, "recent": recent,
                           "profile": {**memory.profile(root), "draft": memory.draft(root), "asked": memory.scan_asked(root), "scanning": scanning},
                           "project_cards": cards, "project_suggestions": versions.suggestions(root), "version_count": sum(len(c["versions"]) for c in cards), "organize": {"asked": versions.organize_asked(root), "doing": organizing},
                           "verdicts": {k: sum(1 for o in verdicts if o["verdict"] == k) for k in ("通过", "退回", "要改")},
                           "effect": _effect(root),
                           "updates": [{k: u[k] for k in ("id", "type", "label", "content", "why", "created")} | {"old": u["data"].get("old") or ""}
                                       | {"detail": _draft_detail(u["data"]) if u["type"] == "memory" else ""}
                                       for u in tidy.updates(root)],
                           "changed": tidy.recent(root), "round": _tidy_round_view(root),
                           "tidying": next(({"by": j.get("driver"), "step": j.get("step") or ""} for j in jobs if j["kind"] == "tidy"), None)},
                "history": history}
    except Exception as exc:
        return {"memory": {"library": [], "waiting": [], "recent": [], "error": str(exc)[:120]}, "history": {}}


def _tidy_round_view(root):
    from . import tidytime
    try:
        return tidytime.view(root)
    except Exception:
        return {}


def _tidy_summary(root, cid):
    """The first time 小清's chat is opened the day after a round of sorting: what it changed in the memory, each with
    撤销 (tidytime.summary_message); nothing changed, nothing said."""
    from . import tidytime, xiaobo_chat
    try:
        msg = tidytime.summary_message(root)
        if msg:
            xiaobo_chat._append(root, msg, cid=cid)
    except Exception as exc:
        activity.swallowed(root, "app.tidy_summary", exc)


def _tidy_marks(root, msgs):
    from . import tidytime
    return tidytime.mark_undone(root, msgs)


def _draft_detail(d):
    """What a 经验库 draft would actually change, for the owner to read before 用."""
    parts = []
    if d.get("old_text"):
        parts.append(("挪走这一节：" if d.get("mode") == "move" else "原文：") + "\n" + d["old_text"].strip())
    if d.get("description"):
        parts.append("目录描述：" + d["description"])
    if d.get("body"):
        parts.append(("改成：" if d.get("mode") == "revise" else "加上：") + "\n" + d["body"].strip())
    return "\n\n".join(parts)


def _native_memories(root, project_id):
    """[{ai, path, how, name, description, text, full, undo}] for the memory page, [] when the project has no folder."""
    try:
        from . import nativemem, projects
        from .thread import setting
        folder = projects.folder_of(root, project_id)
        if not folder:
            return []
        edited = {e.get("path") for e in setting(root, nativemem.UNDO_KEY, []) or []}
        return [{**m, "undo": m["path"] in edited} for m in nativemem.project_memories(folder)]
    except Exception:
        return []


def _effect(root):
    """效果: how the AI's deliverables fared, week by week (stats.py, cached ~10 minutes)."""
    try:
        from . import stats
        return stats.cached(root)
    except Exception as exc:
        activity.swallowed(root, "app.effect", exc)
        return {"has": False}


def _cloud_view(root, config):
    from . import cloudaccount as ca
    view = ca.view(root, config)
    try:
        from . import membership
        view["membership"] = membership.summary(root, config)
        if membership.windows():   # Windows 版不放会员相关内容：套餐名、价格、天数、点数、微信二维码都不下发
            view["windows_edition"] = True
            for k in ("plan", "plan_name", "plan_label", "trial", "days_left", "trial_days", "trial_ends_at", "credits", "prices", "upgrade", "limits"):
                view.pop(k, None)
    except Exception as exc:
        activity.swallowed(root, "app.membership", exc)
    return view


def _source_gate(root, kind):
    """None when this source kind may be added now, else the reply that says why (免费版 2 种来源、微信仅 Pro)."""
    try:
        from . import membership
        from .config import load as load_config
        ok, code, why = membership.check_connect(root, load_config(Path(root) / "config.yaml"), kind)
    except Exception:
        return None   # a rule that cannot be read never blocks adding a source
    return None if ok else {"ok": False, "reply": why, "code": code, "upgrade": not membership.windows()}


def _mail_api(root, body):
    """{"add": {address, password, provider?, host?, port?}} tries it first and keeps it only when it can be read;
    {"test": address}; {"remove": address}; {"enabled": address, "on": bool}. The password never comes back."""
    from .config import load as load_config, save as save_config
    from .models import MatrixError
    from .sources import mail, outside
    path = Path(root) / "config.yaml"
    config = load_config(path)
    boxes = list(config.mail_accounts or [])
    find = lambda a: next((b for b in boxes if str(b.get("address", "")).strip().lower() == str(a or "").strip().lower()), None)
    from .sources import mailoauth
    if body.get("probe"):   # typed an address: can it be read at all, and where (and whether one click signs it in)
        return mail.probe(body["probe"], oauth=mailoauth.available(config))
    if body.get("oauth_start"):   # 一键授权: the provider's consent page opens in the owner's own browser
        try:
            got = mailoauth.start(root, config, str(body["oauth_start"]))
        except MatrixError as exc:
            return {"ok": False, "reply": str(exc)}
        webbrowser.open(got["url"])
        return {"ok": True, "state": got["state"], "url": got["url"]}
    if body.get("oauth_status"):
        return {"ok": True, **mailoauth.status(str(body["oauth_status"]))}
    if body.get("add"):
        blocked = _source_gate(root, "mail")
        if blocked:
            return blocked
        new = body["add"]
        address = str(new.get("address") or "").strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
            return {"ok": False, "reply": "邮箱地址不对。"}
        old = find(address) or {}
        account = {"address": address, "password": str(new.get("password") or "").strip() or old.get("password", ""),
                   "provider": new.get("provider") if new.get("provider") in mail.PRESETS else mail.preset_for(address),
                   "host": str(new.get("host") or "").strip()[:120], "port": int(new.get("port") or 993), "enabled": True}
        if not account["host"] and account["provider"] == "other" or not new.get("provider"):
            seen = mail.probe(address)   # a company domain: find its server by where its mail goes
            if seen.get("ok") is False and not account["host"]:
                return {"ok": False, "reply": seen.get("why") or "这个邮箱接不了。"}
            if seen.get("provider") and not new.get("provider"):
                account["provider"] = seen["provider"]
            if account["provider"] == "other" and not account["host"]:
                account["host"] = seen.get("host") or ""
        if not account["password"]:
            return {"ok": False, "reply": f"还没填{mail.PRESETS[account['provider']]['code']}。"}
        got = mail.check(account)
        if not got.get("ok"):
            return {"ok": False, "reply": got.get("error") or "读不到这个邮箱。"}
        boxes = [b for b in boxes if b is not old] + [account]
        config.mail_accounts, config.mail_enabled = boxes, True
        save_config(path, config)
        outside.NOW.set()   # read it now, not in five minutes
        return {"ok": True, "account": mail.public(account)}
    if body.get("test"):
        account = find(body["test"])
        if not account:
            return {"ok": False, "error": "没有这个邮箱。"}
        try:
            return mail.check(mail.with_token(root, config, account))
        except MatrixError as exc:
            return {"ok": False, "error": str(exc)}
    if body.get("remove"):
        mailoauth.forget(root, body["remove"])
        config.mail_accounts = [b for b in boxes if b is not find(body["remove"])]
        config.mail_enabled = config.mail_enabled and bool(config.mail_accounts)
        save_config(path, config)
        return {"ok": True}
    if body.get("enabled"):
        account = find(body["enabled"])
        if not account:
            return {"ok": False, "reply": "没有这个邮箱。"}
        account["enabled"] = bool(body.get("on"))
        config.mail_accounts = boxes
        save_config(path, config)
        return {"ok": True}
    return {"ok": False, "reply": "要做什么？"}


def _mail_oauth_back(root, query):
    """The browser comes back here after 「允许」: keep the tokens, read the mailbox once, add it. A small page says how it went.
    query: the request path (/oauth/mail?code=…&state=…) or its parsed query."""
    if isinstance(query, str):
        query = parse_qs(urlparse(query).query)
    from .config import load as load_config, save as save_config
    from .models import MatrixError
    from .sources import mail, mailoauth, outside
    one = lambda k: (query.get(k) or [""])[0]
    state = one("state")
    page = lambda title, text: (f'<!doctype html><meta charset="utf-8"><title>{html.escape(title)}</title>'
                                '<body style="font:16px -apple-system,system-ui,sans-serif;display:grid;place-items:center;height:90vh;color:#222">'
                                f'<div style="text-align:center"><h2>{html.escape(title)}</h2><p>{html.escape(text)}</p></div>')
    if one("error"):
        mailoauth.fail(state, "授权被取消了。")
        return page("没有授权", "你取消了授权，回到超级清单可以重新点「授权」。")
    try:
        path = Path(root) / "config.yaml"
        config = load_config(path)
        got = mailoauth.finish(root, config, state, one("code"))
        address, provider = got["address"], got["provider"]
        preset = mailoauth.PROVIDERS[provider]["preset"]
        account = {"address": address, "provider": preset, "auth": "oauth", "host": "", "port": 993, "enabled": True}
        tried = mail.check(mail.with_token(root, config, account))
        if not tried.get("ok"):
            mailoauth.forget(root, address)
            raise MatrixError(tried.get("error") or "授权成功了，但读不到这个邮箱。")
        boxes = [b for b in (config.mail_accounts or []) if str(b.get("address", "")).strip().lower() != address]
        config.mail_accounts, config.mail_enabled = boxes + [account], True
        save_config(path, config)
        outside.NOW.set()   # read it now
        mailoauth.complete(state, address)
        return page("邮箱已接入", f"{address} 已授权，可以回到超级清单了。")
    except MatrixError as exc:
        mailoauth.fail(state, str(exc))
        return page("没有接入成功", str(exc))


def _telegram_forget(root):
    from .sources import telegram
    from .workenv import State
    st = State(Path(root) / "state/state.db")
    try:
        for key in (telegram.OFFSET, telegram.ME, "telegram:owner", "telegram:status"):
            st.set(key, None)
    finally:
        st.close()


def _telegram_api(root, body):
    """{"save": {token?, owner_id?}} tries the token first and keeps it only when it works (an empty token box keeps
    the one saved); {"test": true}; {"on": bool}; {"remove": true}. The token never comes back to the page."""
    from .config import load as load_config, save as save_config
    from .sources import outside, telegram
    path = Path(root) / "config.yaml"
    config = load_config(path)
    if body.get("save") is not None:
        blocked = _source_gate(root, "telegram")
        if blocked:
            return blocked
        new = body["save"] or {}
        tok = str(new.get("token") or "").strip() or config.telegram_token
        owner = re.sub(r"\D", "", str(new.get("owner_id") if new.get("owner_id") is not None else config.telegram_owner_id))
        if not tok:
            return {"ok": False, "reply": "还没填机器人 token。"}
        if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", tok):
            return {"ok": False, "reply": "这不像电报机器人的 token（应形如 123456789:AA…，在 @BotFather 里拿）。"}
        got = telegram.check(config.model_copy(update={"telegram_token": tok}))
        if not got.get("ok"):
            return {"ok": False, "reply": got.get("error") or "这个 token 用不了。"}
        if tok != config.telegram_token:
            _telegram_forget(root)   # another bot: its place and name start over
        config.telegram_token, config.telegram_owner_id, config.telegram_enabled = tok, owner, True
        save_config(path, config)
        outside.NOW.set()   # read it now, not in five minutes
        return {"ok": True, **{k: got[k] for k in ("bot", "privacy", "note") if k in got}}
    if body.get("test"):
        return telegram.check(config)
    if body.get("on") is not None:
        if body["on"] and not config.telegram_token:
            return {"ok": False, "reply": "还没填机器人 token。"}
        config.telegram_enabled = bool(body["on"])
        save_config(path, config)
        return {"ok": True}
    if body.get("remove"):
        config.telegram_token, config.telegram_owner_id, config.telegram_enabled = "", "", False
        save_config(path, config)
        _telegram_forget(root)
        return {"ok": True}
    return {"ok": False, "reply": "不认识要做什么。"}


def outside_view(root, config):
    """{"wecom": {...}, "dingtalk": {...}, "mail": {...}, "telegram": {...}} for the 工具 page and the setup guide."""
    from .sources import connect, dingtalk, mail, mailoauth, outside, wecom
    from .workenv import State
    st = State(Path(root) / "state/state.db")
    try:
        status = {k: outside.status(st, k) for k in ("wecom", "dingtalk", "telegram")}
        mail_status = st.get("mail:status") or {}
        tg_owner = st.get("telegram:owner") or ""
    finally:
        st.close()
    out = {}
    for key, module in (("wecom", wecom), ("dingtalk", dingtalk)):
        out[key] = {"installed": bool(module.binary(config)), "enabled": bool(getattr(config, f"{key}_enabled")),
                    "status": status[key] or None, "connect": connect.view(key) or None}
    boxes = [{**mail.public(a), "status": mail_status.get(a["address"].strip().lower())} for a in mail.accounts(config)]
    out["mail"] = {"enabled": bool(config.mail_enabled), "accounts": boxes,
                   "presets": {k: {**{f: p[f] for f in ("name", "code", "help", "steps", "domains")}, "oauth": p.get("oauth", "")}
                               for k, p in mail.PRESETS.items()},
                   "oauth": mailoauth.available(config)}
    out["telegram"] = {"enabled": bool(config.telegram_enabled), "configured": bool(config.telegram_token),
                       "owner_id": config.telegram_owner_id or "", "owner_known": bool(config.telegram_owner_id or tg_owner),
                       "status": status["telegram"] or None}
    return out


def system_info(root, config=None):
    import sqlite3
    names = {"im.message.receive_v1": "飞书回复", "card.action.trigger": "卡片按钮", "task.task.update_user_access_v2": "飞书任务",
             "vc.meeting.participant_meeting_ended_v1": "会议结束", "vc.note.generated_v1": "纪要生成"}
    try:
        db = database.read(Path(root) / "state/state.db")
        status = json.loads((db.execute("SELECT value FROM kv WHERE key='listen:status'").fetchone() or ["{}"])[0])
        beat = json.loads((db.execute("SELECT value FROM kv WHERE key='listen:heartbeat'").fetchone() or ["null"])[0])
        slack = json.loads((db.execute("SELECT value FROM kv WHERE key='slack:identity'").fetchone() or ["null"])[0])
        jira = json.loads((db.execute("SELECT value FROM kv WHERE key='jira:identity'").fetchone() or ["null"])[0])
        wechat_status = json.loads((db.execute("SELECT value FROM kv WHERE key='wechat:status'").fetchone() or ["null"])[0])
        wechat_watch = json.loads((db.execute("SELECT value FROM kv WHERE key='wechat:watch'").fetchone() or ["[]"])[0])
        poll_intervals = json.loads((db.execute("SELECT value FROM kv WHERE key='sync:intervals'").fetchone() or ["{}"])[0])
        feishu_health = json.loads((db.execute("SELECT value FROM kv WHERE key='feishu:health'").fetchone() or ["null"])[0])
        notion_url = json.loads((db.execute("SELECT value FROM kv WHERE key='notion:url'").fetchone() or ["null"])[0])
        db.close()
    except Exception:
        status, beat, slack, jira, notion_url, wechat_status, wechat_watch, poll_intervals, feishu_health = {}, None, None, None, None, None, [], {}, None
    alive = False
    try:
        alive = datetime.now(TZ) - datetime.fromisoformat(beat) < timedelta(minutes=3)
    except (TypeError, ValueError):
        pass
    from .config import load
    from .workenv import claude_binary, codex_binary, gemini_binary
    try:
        config = config or load(Path(root) / "config.yaml")
        if jira:
            try:
                jira["others"], jira["unassigned"] = config.jira_others, config.jira_unassigned_projects
                jira["owner_field"] = config.jira_owner_field.get("name", "")
                jira["title_fields"] = list(dict.fromkeys(x["name"] for x in config.jira_title_fields))
            except (TypeError, AttributeError, KeyError):
                jira["others"], jira["unassigned"], jira["owner_field"], jira["title_fields"] = False, [], "", []
        found = {"codex": bool(codex_binary(config)), "claude": bool(claude_binary(config)), "gemini": bool(gemini_binary(config))}
        mode = {"local": "feishu", "feishu": "feishu"}.get(config.item_store, config.item_store)
        record = {"review_every": config.chat_review_every_minutes, "settle_minutes": getattr(config, "chat_settle_minutes", 3),
                  "poll_every": config.chat_poll_minutes, "review_times": config.chat_review_times, "mode": mode, "feishu_table": (table := bool(config.base_token and config.tables.get("事项表") not in (None, "local"))),
                  "feishu_ready": table or bool(getattr(config, "feishu_as_source", False)),   # items in the Feishu table, or Feishu only read as a source
                  "notion": bool(config.notion_database_id), "notion_url": notion_url,
                  "poll_intervals": poll_intervals if isinstance(poll_intervals, dict) else {},
                  "skip_chats": config.chat_skip_chats, "customer_chats": config.chat_customer_chats, "skip_words": config.chat_skip_words, "recent_chats": _recent_chats(root)}
    except Exception:
        found, record = {}, {}
    try:  # what the setup check needs to say "do this next" in the owner's own words and paths
        import shutil
        lark, npm = bool(shutil.which(getattr(config, "lark_binary", "") or "lark-cli")), bool(shutil.which("npm"))
    except Exception:
        lark, npm = False, False
    here = {"platform": "windows" if sys.platform.startswith("win") else "mac" if sys.platform == "darwin" else "other",
            "root": str(Path(root).resolve()), "python": re.sub(r"(?i)pythonw(\.exe)$", r"python\1", sys.executable), "lark_cli": lark, "npm": npm,
            "client": bool(os.environ.get("XINXIANG_CLIENT"))}   # started by the desktop client, which keeps the listener alive itself
    try:
        from .sources import wechat as wechat_source
        wechat = {"installed": bool(wechat_source.binary(config)), "enabled": bool(config.wechat_enabled), "status": wechat_status,
                  "watch": wechat_watch if isinstance(wechat_watch, list) else []}
        if wechat["installed"] and wechat["enabled"]:   # the reading keys older than WeChat's newest message files
            wechat["stale"] = len(wechat_source.stale_keys() or [])
            if wechat["stale"]:   # and whether this WeChat forbids reading at all, so the page shows why, not a doomed button
                wechat["blocked"] = bool(wechat_source.blocked_by_wechat())
    except Exception:
        wechat = {"installed": False, "enabled": False, "status": None}
    try:   # 企业微信 / 钉钉 (their own commands) and the mailboxes: on or not, what was read last, a connection under way
        work = outside_view(root, config)
    except Exception:
        work = {}
    # connected on paper is not enough: a few failed sign-in checks in a row mean nothing is being read
    broken = bool(feishu_health and feishu_health.get("ok") is False and feishu_health.get("count", 0) >= 3)
    record["feishu_broken"] = {"why": feishu_health.get("why") or "", "since": feishu_health.get("since") or ""} if broken and record.get("feishu_ready") else None
    try:   # what keeps failing right now (a proxy that is off, permissions Feishu refuses, columns missing)
        problems = activity.problems(root)
    except Exception:
        problems = {}
    if not problems.get("proxy") and (down := local_proxy_down()):
        problems["proxy"] = down
    try:   # which AI cannot be used now and why (額度用完 …); what failed lately, each once, with its reason and count
        from . import aistatus
        from . import autofix
        ai_down, errors = aistatus.active(root), autofix.troubles(root)   # only what the owner must do: the rest is mended
    except Exception:
        ai_down, errors = {}, []
    waiting = _ai_waiting(root) if ai_down else ""
    return {"engines": found, "slack": slack, "jira": jira, "wechat": wechat, **work, "here": here, "record": record, "problems": problems, "push": status,
            "ai_down": ai_down, "errors": errors, "ai_waiting": waiting, "listener": "运行中" if alive else "没在运行", "subs": "、".join(f"{names.get(k, k)} {'✓' if v == 'live' else '未订阅'}"
                                                                    for k, v in status.items())}


# ---- actions -----------------------------------------------------------------------------------------

def _python(root, *args, timeout=150):
    run = subprocess.run([sys.executable, "-m", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    return (run.stdout or "").strip() or (run.stderr or "").strip()[-300:]


def run_command(root, text):
    """Exactly what a typed Feishu reply does; then re-read the table so the page shows the change."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:500]
    if not text:
        return {"ok": False, "reply": "没有内容。"}
    reply = _python(root, "agent_matrix.reply", "--text", text)
    if reply == "NOT_A_COMMAND":
        return {"ok": False, "reply": "没看懂。格式是「编号 + 动作」，比如：44 过 / 44 + 加上竞品 / 44 先做"}
    # Re-read the table in the background; the page reloads a few seconds later.
    threading.Thread(target=_python, args=(root, "agent_matrix.monitor", "--refresh"), kwargs={"timeout": 120}, daemon=True).start()
    return {"ok": "✓" in reply, "reply": reply}


def _settling_chats(root, cfg=None):
    """Active conversations currently inside the quiet settle window (正在沟通中，暂缓成单)."""
    import sqlite3
    from . import chat_review
    from .config import load as load_config
    try:
        with closing(database.read(Path(root) / "state/state.db")) as db:
            rows = db.execute("SELECT message_id,chat_id,chat_name,chat_mode,sender_id,sender_name,sent_at,text,context,kind "
                              "FROM chat_candidates WHERE status='pending' ORDER BY sent_at").fetchall()
    except (sqlite3.Error, OSError, ValueError):
        return []
    if not rows:
        return []
    keys = ("message_id", "chat_id", "chat_name", "chat_mode", "sender_id", "sender_name", "sent_at", "text", "context", "kind")
    try:
        cfg = cfg or load_config(Path(root) / "config.yaml")
    except (OSError, ValueError):
        return []
    _, settling = chat_review.partition_settling(cfg, [dict(zip(keys, r)) for r in rows], datetime.now(TZ))
    return settling


def aidrivers_external():
    from . import aidrivers
    return aidrivers.external_enabled()


WORDED = {"error", "reply", "message", "why", "problem", "hint", "detail", "error_text", "headline", "summary"}


def _product_words(body, code=200, key=""):
    """The text a person reads in an /api answer, in product words: a stack, a command line, a path, an internal name is
    replaced (the original goes to logs/debug.log). A server error never shows its exception."""
    from .redact import user_text, GENERIC, leaks
    if isinstance(body, dict):
        return {k: _product_words(v, code, k) for k, v in body.items()}
    if isinstance(body, list):
        return [_product_words(v, code, key) for v in body]
    if isinstance(body, str) and key in WORDED:
        if code >= 500 and key == "error":
            user_text(body)   # kept in the debug log
            return GENERIC
        return user_text(body)
    return body


def chatlog(root, limit=500):
    """Every chat line read lately and what became of it, newest first: went to an item, folded into one, skipped by
    the AI (with its reason), dropped in code before the AI saw it (with the reason), settling, or still waiting."""
    import sqlite3
    from .snapshot import _snapshot
    n_of = {r.get("record_id"): _num(r.get("编号")) for r in _snapshot(Path(root)).get("rows") or []}
    settling_ids = {c["chat_id"] for c in _settling_chats(root)}
    try:
        with closing(database.read(Path(root) / "state/state.db")) as db:
            got = db.execute("SELECT message_id, chat_id, chat_name, chat_mode, sender_name, sent_at, text, kind, status "
                             "FROM chat_candidates ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for mid, cid, chat, mode, sender, at, text, kind, status in got:
        at = str(at or "")
        if at.isdigit():  # Lark: milliseconds
            at = datetime.fromtimestamp(int(at) / (1000 if len(at) > 10 else 1), TZ).strftime("%Y-%m-%d %H:%M")
        status = str(status or "")
        verdict, _, why = status.partition(":")
        if verdict in ("item", "merged"):
            why = n_of.get(why)
        elif verdict == "pending" and cid in settling_ids:
            verdict, why = "settling", "对话还在进行中，静默后自动合并整理"
        elif verdict == "done":  # before verdicts were kept: only known that the AI looked at it
            verdict, why = "seen", ""
        out.append({"id": mid, "chat": chat, "p2p": mode == "p2p", "who": sender, "at": at[:16], "text": text,
                    "kind": kind, "verdict": verdict, "why": why,
                    "url": mid if str(mid).startswith("https://") else None})
    return out


def _recent_chats(root, limit=30):
    """Chat names seen lately, so the filter can be picked instead of typed."""
    import sqlite3
    try:
        with closing(database.read(Path(root) / "state/state.db")) as db:
            return [r[0] for r in db.execute("SELECT chat_name, MAX(sent_at) m FROM chat_candidates GROUP BY chat_name ORDER BY m DESC LIMIT ?", (limit,))]
    except sqlite3.Error:
        return []


def say(root, n, text):
    """The owner talks to an item's AI conversation: recorded as an addition, and the AI picks it up."""
    from . import thread
    from .snapshot import _snapshot
    row = next((r for r in _snapshot(root).get("rows") or [] if _num(r.get("编号")) == _num(n)), None)
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:1000]
    if not row or not text:
        return {"ok": False, "reply": "找不到这件事，或者没有内容。"}
    if row.get("状态") in {"完成", "取消"}:
        thread.add(root, row["record_id"], "me", "feedback", text)
        return {"ok": True, "reply": f"#{n} 已记进对话（这件事已经{row.get('状态')}，没有重新打开）"}
    return run_command(root, f"{_num(n)} + {text}")


# ---- HTTP --------------------------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "xinxiang"

    def log_message(self, *args):
        pass

    def _ok_host(self):
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _send(self, code, body, kind="application/json; charset=utf-8", cache=False):
        if isinstance(body, (dict, list)):
            body = _product_words(body, code)   # nothing technical reaches the page: product words only, detail to logs/debug.log
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(code)
            if len(data) > 8192 and (self.path == "/api/state" or kind.startswith(("text/html", "text/css", "text/javascript"))):
                self.send_header("Vary", "Accept-Encoding")
                if any(v.strip().lower() == "gzip" for v in self.headers.get("Accept-Encoding", "").split(",")):
                    data = gzip.compress(data, compresslevel=1)
                    self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorized(self):
        return self._ok_host() and secrets.compare_digest(self.headers.get("X-Xinxiang-Token", ""), self.server.token)

    def do_GET(self):
        if not self._ok_host():
            return self._send(403, {"error": "forbidden"})
        path = urlparse(self.path).path
        if path == "/api/space-ready":
            if not self._authorized():
                return self._send(403, {"error": "forbidden"})
            from . import spaces
            ready = spaces.current(spaces.base_of(self.server.root)).resolve() == self.server.root.resolve()
            return self._send(200, {"ready": ready, "instance": self.server.instance})
        if path == "/api/startup":
            from hashlib import sha256
            return self._send(200, sha256(("startup:" + self.server.token).encode()).hexdigest().encode(), "text/plain")
        if path in {"/", "/index.html"}:
            page = uiassets.snapshot(PAGE)
            self.server.ui_page = page  # immutable assets pinned by this shell
            return self._send(200, page.html(self.server.token).encode(), "text/html; charset=utf-8")
        if path.startswith("/ui/"):
            page = getattr(self.server, "ui_page", None)
            asset = page.asset(path) if page else None
            if asset is None:
                asset = uiassets.snapshot(PAGE).asset(path)
            if asset is None:
                return self._send(404, {"error": "not found"})
            return self._send(200, *asset, cache=True)
        if path not in {"/api/state"} and not path.startswith(("/xiaobo/","/brands/","/icon","/favicon")):
            from .account_gate import status as account_status
            gate=account_status(self.server.root)
            if not gate['allowed']:return self._send(401,{"error":gate['message'],"code":"LOGIN_REQUIRED"})
        if path == "/oauth/context":
            from . import context_sources
            from .models import MatrixError
            try:
                message = context_sources.callback(self.server.root, self.path)
                code = 200
            except MatrixError as exc:
                code, message = 400, str(exc)
            except Exception:
                code, message = 500, "未能完成只读授权，请返回超级清单重试。"
            return self._send(code, message.encode("utf-8"), "text/plain; charset=utf-8")
        if path == "/oauth/mail":   # back from Google / Microsoft's consent page (the state ties it to the click here)
            return self._send(200, _mail_oauth_back(self.server.root, self.path).encode("utf-8"),
                              "text/html; charset=utf-8")
        if path.startswith("/doc/"):  # a deliverable kept on this computer (no Feishu): readable like any document link
            from . import localdoc
            parts = path.split("/")
            text = localdoc.read(self.server.root, *parts[2:4]) if len(parts) == 4 else None
            if text is None:
                return self._send(404, "这份交付已经不在这台电脑上了。".encode("utf-8"), "text/plain; charset=utf-8")
            return self._send(200, localdoc.page(text).encode("utf-8"), "text/html; charset=utf-8")
        art = re.fullmatch(r"/xiaobo/([a-z]+)\.(svg|png)", path)   # 小清's faces: still, and moving for the moments that matter
        if art:
            face = Path(__file__).resolve().parent / "app/xiaobo" / f"{art.group(1)}.{art.group(2)}"
            if face.is_file():
                return self._send(200, face.read_bytes(), "image/svg+xml" if art.group(2) == "svg" else "image/png", cache=False)
            return self._send(404, {"error": "no such face"})
        brand = re.fullmatch(r"/brands/([a-z0-9]+)\.(svg|png)", path)   # official brand icons for integrations and AI engines
        if brand:
            logo = Path(__file__).resolve().parent / "app/brands" / f"{brand.group(1)}.{brand.group(2)}"
            if logo.is_file():
                return self._send(200, logo.read_bytes(), "image/svg+xml" if brand.group(2) == "svg" else "image/png", cache=True)
            return self._send(404, {"error": "no such brand"})
        if path == "/upgrade/wechat-qr.jpg":   # the owner's public WeChat code for 开通 Pro (shown on the upgrade dialog)
            qr = Path(__file__).resolve().parent / "app/upgrade/wechat-qr.jpg"
            if qr.is_file():
                return self._send(200, qr.read_bytes(), "image/jpeg", cache=True)
            return self._send(404, {"error": "no such image"})
        if path == "/icon.png":  # the app icon doubles as the page logo
            icon = Path(__file__).resolve().parent / "app/icon.png"   # travels with the program, on every system
            if icon.is_file():
                return self._send(200, icon.read_bytes(), "image/png")
            return self._send(404, {"error": "no icon"})
        if path == "/api/xiaobo/file":   # a picture the owner added, shown in the conversation (only 小清's own 附件)
            from . import xiaobo_chat
            q = parse_qs(urlparse(self.path).query)
            if not secrets.compare_digest((q.get("t") or [""])[0], self.server.token):
                return self._send(403, {"error": "forbidden"})
            found = xiaobo_chat._files(self.server.root, [(q.get("p") or [""])[0]])
            if not found:
                return self._send(404, {"error": "not found"})
            import mimetypes
            return self._send(200, Path(found[0]["path"]).read_bytes(), mimetypes.guess_type(found[0]["path"])[0] or "application/octet-stream")
        if path == "/api/readstats":   # 新手引导「读到了 N 条最近消息」：各来源最近读到的条数与最后读取时间（本机真实记录，只读）
            if not self._authorized():
                return self._send(403, {"error": "forbidden"})
            from . import readstats
            q = parse_qs(urlparse(self.path).query)
            try:
                hours = int((q.get("hours") or ["24"])[0])
            except ValueError:
                hours = 24
            return self._send(200, {"ok": True, **readstats.snapshot(self.server.root, hours)})
        if path == "/api/runlog":   # 运行日志: the background program's own log file (every timer run, worker step, detection, error)
            if not self._authorized():
                return self._send(403, {"error": "forbidden"})
            q = parse_qs(urlparse(self.path).query)
            try:
                after = int((q.get("after") or ["0"])[0])
            except ValueError:
                after = 0
            log_path = Path(self.server.root) / "logs/listen.log"
            try:
                size = log_path.stat().st_size
                with open(log_path, "rb") as f:
                    if after <= 0 or after > size:   # first look, or the file was cleared / rotated: send the tail
                        start = max(0, size - 60000)
                        f.seek(start)
                        if start:
                            f.readline()   # skip a partial first line
                    else:
                        f.seek(after)
                    data = f.read(200000)   # cap one response
                    offset = f.tell()
                text = data.decode("utf-8", "replace")
                from .redact import clean_lines   # the raw log has paths, commands and stacks: those stay in the file
                lines = clean_lines([ln for ln in text.split("\n") if ln.strip()])
                return self._send(200, {"ok": True, "offset": offset, "size": size, "lines": lines[-500:]})
            except FileNotFoundError:
                return self._send(200, {"ok": True, "offset": 0, "size": 0, "lines": []})
            except OSError as exc:
                return self._send(200, {"ok": False, "error": str(exc)[:160], "offset": after})
        if path == "/api/state":
            if not self._authorized():
                return self._send(403, {"error": "forbidden"})
            try:
                return self._send(200, build_state(self.server.root, recent_commands=self.server.commands.page_receipts))
            except Exception as exc:
                import traceback
                print("超级清单页面数据出错：", traceback.format_exc(), file=sys.stderr, flush=True)   # into logs/listen.log
                return self._send(500, {"error": f"{type(exc).__name__}: {exc}"[:300]})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._authorized():
            return self._send(403, {"error": "forbidden"})
        scope = self.headers.get("X-Xinxiang-Space")
        if scope:
            from .spaces import owner_of
            if scope != owner_of(self.server.root):
                return self._send(409, {"ok": False, "reply": "账号已经切换，请刷新后重试"})
        if urlparse(self.path).path not in {"/api/cloud", "/api/client-error"}:   # a page error is reported even before sign-in
            from .account_gate import status as account_status
            gate=account_status(self.server.root)
            if not gate['allowed']:return self._send(401,{"ok":False,"reply":gate['message'],"code":"LOGIN_REQUIRED"})
        if urlparse(self.path).path == "/api/xiaobo/file":   # a file or picture added to what the owner says to 小清
            from urllib.parse import unquote
            from . import xiaobo_chat
            length = int(self.headers.get("Content-Length") or 0)
            if length > xiaobo_chat.FILE_MB * 1024 * 1024:
                return self._send(413, {"ok": False, "reply": f"文件太大了（超过 {xiaobo_chat.FILE_MB} MB）"})
            try:
                saved = xiaobo_chat.save_file(self.server.root, unquote(self.headers.get("X-Name") or ""), self.rfile.read(length))
            except ValueError as exc:
                return self._send(400, {"ok": False, "reply": str(exc)})
            return self._send(200, {"ok": True, "file": saved})
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 100_000)
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        root, path = self.server.root, urlparse(self.path).path
        if path in OWNER_ACTS or (path == "/api/xiaobo" and body.get("op") == "say"):
            try:
                from . import worktime
                worktime.touch(root)
            except Exception:
                pass
        try:
            if path == "/api/client-error":   # 页面画的时候出错了：页面自己报上来，写进 logs/debug.log，不含事项内容
                from . import client_errors
                return self._send(200, {"ok": True, "written": client_errors.record(root, body)})
            if path in {"/api/commands", "/api/cmd", "/api/say"}:
                if path == "/api/say":
                    body = {**body, "kind": "say"}
                command = self.server.commands.submit(body)
                return self._send(202, {"ok": True, "command": command, "reply": command["message"]})
            if path == "/api/commands/retry":
                command = self.server.commands.retry(str(body.get("id") or ""))
                return self._send(202, {"ok": True, "command": command})
            if path == "/api/commands/dismiss":
                self.server.commands.dismiss(str(body.get("id") or ""))
                return self._send(200, {"ok": True})
            if path == "/api/mcp":   # 允许 AI 访问（远程 MCP）：开关、连接提示词、有效授权、个人访问令牌
                from . import mcp_link
                return self._send(200, mcp_link.handle(root, body))
            if path == "/api/hymem":  # 检索增强: save the owner's endpoint and key, test them, or search (for AI jobs)
                from . import hymem
                from .config import load as load_config, save as save_config
                config = load_config(root / "config.yaml")
                if body.get("search") is not None:
                    try:
                        return self._send(200, {"ok": True, "lines": hymem.search(root, config, body["search"], int(body.get("limit") or 8))})
                    except Exception as exc:
                        return self._send(200, {"ok": False, "lines": [], "error": f"{type(exc).__name__}: {exc}"[:200]})
                if body.get("test"):
                    return self._send(200, hymem.test(root, config))
                save = body.get("save") or {}
                fields = {"enabled": "memory_boost_enabled", "base_url": "memory_base_url", "llm": "memory_llm_model",
                          "embed_base_url": "memory_embed_base_url", "embed": "memory_embed_model", "dims": "memory_embed_dims",
                          "key": "memory_api_key", "embed_key": "memory_embed_api_key"}
                was_on = hymem.ready(config)
                for k, attr in fields.items():
                    if k not in save or (k in ("key", "embed_key") and not str(save[k] or "").strip()):
                        continue   # an empty key box keeps the key already saved
                    v = save[k]
                    setattr(config, attr, bool(v) if k == "enabled" else int(v or 1024) if k == "dims" else str(v or "").strip()[:300])
                save_config(root / "config.yaml", config)
                hymem.mark(root, hymem.ready(config))
                queued = hymem.backfill(root) if hymem.ready(config) and not was_on else 0   # just switched on: start from what 小清 knows
                return self._send(200, {"ok": True, "ready": hymem.ready(config), "queued": queued})
            if path == "/api/profile":  # 关于你: the owner writes or corrects it; every AI reads it before work
                from . import memory
                if body.get("scan") is not None:   # 让 AI 认识我: the places the owner ticked
                    if not body["scan"]:
                        memory.cancel_scan(root)
                        return self._send(200, {"ok": True})
                    try:
                        memory.ask_scan(root, list(body["scan"]))
                    except ValueError as exc:
                        return self._send(400, {"ok": False, "reply": str(exc)})
                    return self._send(200, {"ok": True, **setup_view(root)["driver"]})
                before = memory.profile(root)["text"].strip()
                if "draft" in body:                # the owner keeps the AI's draft, or throws it away
                    try:
                        got = memory.drop_draft(root, use=bool(body["draft"]))
                    except ValueError as exc:
                        return self._send(409, {"ok": False, "reply": str(exc)})
                else:
                    got = memory.set_profile(root, body.get("text"))
                if got["text"].strip() != before:
                    from . import hymem
                    hymem.remember_profile(root, got["text"], before)
                return self._send(200, {"ok": True, "profile": got})
            if path == "/api/organize":  # 整理项目和版本: the AI sorts the work; the owner fixes what it got wrong
                from . import versions
                from .snapshot import _snapshot
                if body.get("ask"):
                    versions.ask_organize(root)
                    return self._send(200, {"ok": True, **setup_view(root)["driver"]})
                if body.get("cancel"):
                    versions.organize_done(root)
                from .models import MatrixError
                from . import project_memory
                try:
                    if "project_memory" in body:
                        value = project_memory.save(root, int(body["project_memory"]), body.get("revision"), body.get("fields", {}), body.get("versions", []))
                        return self._send(200, {"ok": True, "card": value})
                    if "expected" in body:
                        from .manual import add
                        versions.decide_expected(root, int(body["expected"]), body.get("action"), add)
                        return self._send(200, {"ok": True})
                except (ValueError, MatrixError) as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                if body.get("n") is not None and "version" in body:   # the owner moves one item (0 = out of any version)
                    rid = next((r["record_id"] for r in _snapshot(root).get("rows") or [] if str(r.get("编号")) == str(body["n"])), None)
                    if not rid:
                        return self._send(400, {"ok": False, "reply": "找不到这件事。"})
                    versions.place(root, rid, int(body["version"] or 0) or None, by=versions.OWNER)
                return self._send(200, {"ok": True})
            if path == "/api/rules":   # what was left waiting on a condition is settled
                from . import memory
                if body.get("waiting_done"):
                    memory.set_status(root, body["waiting_done"], "done")
                return self._send(200, {"ok": True})
            if path == "/api/memory/library":   # the owner edits the 经验库 directly: no review for their own hand
                from . import library
                try:
                    if body.get("delete"):
                        library.delete(root, str(body["delete"]))
                    else:
                        text = str(body.get("text") or "")
                        library.save(root, library.parse(text)["name"], text, body.get("old_name"))
                except ValueError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True})
            if path == "/api/memory/tidy":   # 立即整理: the day's round of sorting now, not waiting for its time (tidytime)
                from . import tidytime
                from .config import load as load_config
                from .workenv import kick
                tidytime.ask(root)
                tidytime.start(root)
                tidytime.hooks(root)
                threading.Thread(target=kick, args=(root, load_config(root / "config.yaml")), kwargs={"force": True}, daemon=True).start()
                return self._send(200, {"ok": True, "round": tidytime.view(root)})
            if path == "/api/memory/updates":  # 待你确认: 用 applies a rewrite the AI proposed, 不要 leaves the memory alone
                from . import tidy
                pick = lambda v: [u["id"] for u in tidy.updates(root)] if v == "all" else [int(x) for x in (v if isinstance(v, list) else [v])]
                from . import memory
                before = memory.profile(root)["text"].strip() if body.get("use") else ""
                used, failed = tidy.use(root, pick(body["use"])) if body.get("use") else ([], {})
                if used:
                    after = memory.profile(root)["text"].strip()
                    if after != before:
                        from . import hymem
                        hymem.remember_profile(root, after, before)
                if body.get("drop"):
                    tidy.drop(root, pick(body["drop"]))
                return self._send(200, {"ok": not failed, "used": len(used), "failed": {str(k): v for k, v in failed.items()},
                                        "reply": "；".join(failed.values())[:200], "left": len(tidy.updates(root))})
            if path == "/api/chatlog":  # what became of each chat line read (设置 → 聊天判断)
                return self._send(200, {"ok": True, "lines": chatlog(root)})
            if path == "/api/intake/decision":
                from .intake_suggestions import decide
                from .models import MatrixError
                try:
                    decide(root, body.get("id"), body.get("action"), body.get("n"))
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True})
            if path == "/api/item/new":  # the owner adds an item by hand
                from . import manual
                from .models import MatrixBusy, MatrixError
                try:
                    return self._send(200, {"ok": True, **manual.add(root, body.get("title"), body.get("who") or "我", body.get("due"), body.get("note"), request_id=body.get("request_id"))})
                except MatrixBusy:
                    return self._send(400, {"ok": False, "reply": "后台正忙，过几秒再点一次。"})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/wechat/check":  # can WeChat be read right now (takes about 20 seconds)
                from .config import load
                from .sources import wechat
                from .workenv import State
                got = wechat.check(load(root / "config.yaml"))
                st = State(root / "state/state.db")
                try:   # what the page shows follows at once, not after the next round
                    now = datetime.now(TZ).strftime("%m-%d %H:%M")
                    if got.get("ok"):
                        st.set("wechat:status", {**(st.get("wechat:status") or {}), "ok": True, "at": now, "error": "", "fda": ""})
                    elif got.get("fda"):
                        st.set("wechat:status", {"ok": False, "at": now, "error": got.get("error", "")[:160], "fda": got["fda"]})
                finally:
                    st.close()
                return self._send(200, got)
            if path == "/api/bugs":  # write a problem down, take one away, or get them all as one text to hand in
                from . import bugs
                if body.get("add"):
                    bugs.add(root, body["add"])
                if body.get("remove"):
                    bugs.remove(root, body["remove"])
                if body.get("sent"):
                    bugs.mark_sent(root)
                out = {"ok": True, "bugs": bugs.all(root)}
                if body.get("report"):
                    out.update(report=bugs.report(root), issue_url=bugs.issue_url(root))
                return self._send(200, out)
            if path == "/api/update":  # look for a newer version, or get it
                from . import update
                if body.get("install"):
                    return self._send(200, update.start(root))
                update.check(root, force=True)
                return self._send(200, {"ok": True, **update.status(root)})
            if path == "/api/discover":  # 让 AI 认识你: the AI tools and projects found on this computer
                from . import memory
                return self._send(200, {"ok": True, **memory.found(root, fresh=bool(body.get("fresh")))})
            if path == "/api/onboard/start":  # the guide's last step: what the owner chose goes to the AI, in order
                from . import memory, setupasks, thread
                s = system_info(root)
                have = {"feishu": bool((s.get("record") or {}).get("feishu_ready")), "slack": bool(s.get("slack")),
                        "wechat": bool((s.get("wechat") or {}).get("enabled") and (s.get("wechat") or {}).get("installed"))}
                for tool in [t for t in body.get("tools") or [] if t in have]:
                    thread.set_setting(root, "want_" + tool, True)
                    if not have[tool]:
                        setupasks.ask(root, tool)
                scan = [str(x) for x in body.get("scan") or []]
                if scan:
                    try:
                        memory.ask_scan(root, scan)
                    except ValueError:
                        pass   # nothing readable was picked: the guide goes on without 认识你
                if body.get("organize"):   # after 认识你: sort the work into project → version
                    from . import versions
                    versions.ask_organize(root)
                return self._send(200, {"ok": True, **setup_view(root)["driver"]})
            if path == "/api/sources/setup":   # 来源接入: 小清 itself detects, installs, signs in and tries reading
                setup = _sourcesetup()
                op, key = str(body.get("op") or ""), str(body.get("key") or "")
                if op == "start":
                    if key not in setup.CONNECT:
                        return self._send(400, {"ok": False, "reply": "不认识要接的是什么。"})
                    if key not in ("context", "ai"):   # asking to connect it is choosing it
                        from . import thread
                        thread.set_setting(root, "want_" + key, True)
                    setup.turn_on(root, key)
                    setup.start(root, key, interactive=True)
                elif op == "off":   # 不接了: its switch off, no longer connected or asked about
                    if key not in setup.CONNECT:
                        return self._send(400, {"ok": False, "reply": "不认识要停的是什么。"})
                    setup.turn_off(root, key)
                elif op == "auto":
                    setup.auto(root, interactive=True)
                return self._send(200, {"ok": True, **setup.view(root)})
            if path == "/api/setup":  # 接入飞书 / Slack / 微信, or 剩下没配好的: 小清 connects it itself (no AI needed)
                from . import setupasks, thread
                what = str(body.get("what") or "")
                if what not in setupasks.WHAT:
                    return self._send(400, {"ok": False, "reply": "不知道要接什么。"})
                if body.get("cancel"):
                    setupasks.done(root, what)
                    return self._send(200, {"ok": True})
                if what != "fix":
                    thread.set_setting(root, "want_" + what, True)
                thread.set_setting(root, "setup:gave_up:" + what, None)
                setup = _sourcesetup()
                if what in setup.CONNECT:
                    setup.start(root, what, interactive=True)
                else:
                    setup.auto(root, interactive=True)
                return self._send(200, {"ok": True, "runner": True, **setup.view(root)})
            if path == "/api/item/ai":  # hand this one item to another AI (or back to the one chosen in settings)
                from . import aidrivers, drive
                from .config import load
                from .models import MatrixBusy, MatrixError
                from .snapshot import _snapshot
                row = next((r for r in _snapshot(root).get("rows") or [] if str(r.get("编号")) == str(body.get("n"))), None)
                to = str(body.get("to") or "")
                profile_id = to.removeprefix("provider:") if to.startswith("provider:") else ""
                cfg = load(root / "config.yaml")
                if profile_id:
                    if profile_id not in cfg.worker_api_profiles:
                        return self._send(400, {"ok": False, "reply": "找不到这项供应商配置。"})
                    to = "api"
                names = {"driver:" + d["name"] for d in aidrivers.known(root)}
                if not row:
                    return self._send(400, {"ok": False, "reply": "找不到这件事。"})
                if not aidrivers_external():   # 不再能交给外部 AI
                    names = set()
                if to not in ({"", "cindy", *aidrivers.LOCAL} | names | ({aidrivers.HANDOFF} if aidrivers_external() else set())):
                    return self._send(400, {"ok": False, "reply": "没有这个 AI。"})
                try:
                    from . import thread as conversation
                    assigned = dict(conversation.setting(root, "provider:for", {}) or {})
                    previous = dict(assigned)
                    if profile_id:
                        assigned[row["record_id"]] = profile_id
                    else:
                        assigned.pop(row["record_id"], None)
                    conversation.set_setting(root, "provider:for", assigned)
                    try:
                        result = drive.hand_over(root, cfg, row["record_id"], to, by="本人",
                                                 n=row.get("编号"), title=str(row.get("标题") or ""))
                        if profile_id:
                            aidrivers.assign(root, row["record_id"], "api")
                            result.update(to=cfg.worker_api_profiles[profile_id]["name"], note="当前事项已切换供应商。")
                    except Exception:
                        conversation.set_setting(root, "provider:for", previous)
                        raise
                    return self._send(200, result)
                except MatrixBusy:
                    return self._send(400, {"ok": False, "reply": "后台正忙，过几秒再点一次。"})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/item/deliverable":  # the owner adds, corrects or removes a deliverable version
                from . import deliverables
                from .models import MatrixBusy, MatrixError
                try:
                    return self._send(200, {"ok": True, **deliverables.change(
                        root, int(body.get("n") or 0), str(body.get("op") or ""), version=body.get("v"),
                        url=body.get("url"), summary=body.get("summary"))})
                except MatrixBusy:
                    return self._send(400, {"ok": False, "reply": "后台正忙，过几秒再点一次。"})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/subs":   # 接入订阅: which AIs are here and how they are signed in; open the official login
                from . import engines
                from .config import load as load_config
                from .models import MatrixError
                config = load_config(root / "config.yaml")
                from . import accounts
                op, name, acc = body.get("op"), str(body.get("name") or ""), str(body.get("account") or "")
                try:
                    if op == "add_codex_api" and name == "codex":
                        acc = accounts.add_codex_api(str(body.get("base_url") or "").strip(), str(body.get("key") or "").strip())
                        return self._send(200, {"ok": True, "account": acc})
                    if op == "login":
                        return self._send(200, {"ok": True, **engines.login(config, name, acc)})
                    if op == "add_account":   # another account of this AI: made, then its official login opens
                        acc = accounts.add(name)
                        return self._send(200, {"ok": True, "account": acc, **engines.login(config, name, acc)})
                    if op == "choose_account":
                        if accounts.chosen(name) != acc:
                            accounts.choose(name, acc)
                            from . import thread, aistatus
                            thread.set_setting(root, "engine_test:" + name, None)
                            aistatus.clear(root, name)
                    elif op == "remove_account":
                        accounts.remove(name, acc)
                    return self._send(200, {"ok": True, "subs": _subs_with_models(root, config, engines.subscriptions(config))})
                except (MatrixError, ValueError) as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/task-model":
                from . import taskmodels, xiaobo, thread
                from .config import load
                from .snapshot import _snapshot
                rid = str(body.get("rid") or "")
                try:
                    if rid and not any(r.get("record_id") == rid for r in _snapshot(root).get("rows", [])):
                        raise ValueError("找不到这件事项。")
                    if "mode" in body:
                        if rid or body["mode"] not in ("confirm", "direct"):
                            raise ValueError("请选择有效的执行方式。")
                        thread.set_setting(root, "task_execution_mode", body["mode"])
                    else:
                        taskmodels.select(root, load(root / "config.yaml"), body.get("role"), body["choice"], rid)
                except (ValueError, KeyError) as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True})
            if path == "/api/plan":   # 小清's plan: the owner says 「照计划做」
                from . import thread, xiaobo
                rid = str(body.get("rid") or "")
                if body.get("op") == "feedback":   # 能直接用 / 还要改 / 去别处做了, said when accepting
                    try:
                        return self._send(200, {"ok": True, **xiaobo.feedback(root, rid, str(body.get("verdict") or ""))})
                    except ValueError as exc:
                        return self._send(400, {"ok": False, "reply": str(exc)})
                try:
                    from .config import load as load_config
                    from .workenv import kick
                    if body.get("op") == "route":   # the owner says which way it goes: 后台做完 / 先做几步再交给你
                        if xiaobo.set_route(root, rid, str(body.get("mode") or "")):
                            thread.add(root, rid, "me", "feedback", f"改成：{xiaobo.route_of(xiaobo.plan_of(root, rid)['plan'])}")
                        return self._send(200, {"ok": True})
                    if body.get("op") == "reference":
                        xiaobo.change_reference(root, rid, body.get("revision"), body.get("url"))
                        return self._send(200, {"ok": True})
                    if body.get("op") == "retry":
                        p = xiaobo.plan_of(root, rid) or {}
                        if p.get("state") != "skipped":
                            raise ValueError("目前没有需要重试的计划。")
                        xiaobo.retry(root, rid)
                        threading.Thread(target=kick, args=(root, load_config(root / "config.yaml")), kwargs={"force": True}, daemon=True).start()
                        return self._send(200, {"ok": True})
                    if body.get("op") == "approve":
                        from . import taskmodels
                        from .config import load
                        from .engines import item_engine
                        taskmodels.resolve(root, load(root / "config.yaml"), "execute", item_engine(root, rid), rid)
                    choice = body.get("choice") if isinstance(body.get("choice"), str) else None   # a direction picked right in the plan
                    done = xiaobo.approve(root, rid, body.get("revision"), choice) if body.get("op") == "approve" else None
                except ValueError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                if not done:
                    return self._send(400, {"ok": False, "reply": "这份计划已经不在等你了，刷新看看。"})
                thread.add(root, rid, "me", "feedback", f"照小清的计划做，方向选：{choice}" if choice else "照小清的计划做")
                threading.Thread(target=kick, args=(root, load_config(root / "config.yaml")), kwargs={"force": True}, daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/xiaobo":   # 小清 may read these folders (only these), and which ones there are to pick from
                from . import xiaobo
                if body.get("op") in ("say", "messages", "stop", "withdraw", "edit", "resume", "new", "switch", "model", "item"):   # talking with 小清
                    from . import xiaobo_chat
                    from .config import load as load_config
                    op, mid = body.get("op"), str(body.get("id") or "")
                    config = load_config(root / "config.yaml")
                    try:
                        if op == "new":
                            xiaobo_chat.new(root)
                        elif op == "switch":
                            xiaobo_chat.switch(root, body.get("cid") or "")
                        item = body.get("rid") if op == "item" else body.get("item")
                        if (item is not None or op == "item") and body.get("cid") is None:
                            cid = xiaobo_chat.for_item(root, item, body.get("n"), body.get("title") or "",
                                                       create=op in ("say", "model"))
                            if cid is None:  # Preview the thread without reading the currently open chat or creating an empty one.
                                return self._send(200, {"ok": True, "cid": None, "messages": xiaobo_chat.with_thread(root, [], rid=str(item)),
                                                        "thinking": False, "live": None, "queued": [], "paused": False,
                                                        "convs": xiaobo_chat.conversations(root), "conv": {"item": str(item), "n": body.get("n"), "engine": xiaobo_chat.meta(root).get("engine", "")},
                                                        "using": xiaobo_chat.model_label(root, config, rid=str(item)), "choices": xiaobo_chat.available(config, root)})
                        else:
                            cid = xiaobo_chat._cid(root, None if op in ("new", "switch") else body.get("cid"))
                        if op == "model":
                            xiaobo_chat.set_model(root, cid, body.get("engine"), body.get("model"), config=config,
                                                  effort=body.get("effort") if isinstance(body.get("effort"), str) else None,
                                                  account=str(body.get("account") or ""))
                        elif op == "say":
                            xiaobo_chat.ask(root, config, body.get("text"), n=body.get("n"), submit=self.server.commands.submit,
                                            files=body.get("files") if isinstance(body.get("files"), list) else None, cid=cid)
                        elif op == "stop":
                            xiaobo_chat.stop(root, cid)
                        elif op == "resume":
                            xiaobo_chat.resume(root, config, submit=self.server.commands.submit, cid=cid)
                        elif op == "withdraw" and not xiaobo_chat.withdraw(root, mid, cid):
                            return self._send(409, {"ok": False, "reply": "小清已经在回这句了，撤不回来。"})
                        elif op == "edit" and not xiaobo_chat.edit(root, mid, body.get("text"), cid):
                            return self._send(409, {"ok": False, "reply": "小清已经在回这句了，改不了。"})
                    except ValueError as exc:
                        return self._send(400, {"ok": False, "reply": str(exc)})
                    if not (xiaobo_chat.meta(root, cid) or {}).get("item"):   # 小清's own chat: what last night's round changed, once
                        _tidy_summary(root, cid)
                    return self._send(200, {"ok": True, "cid": cid, "messages": _tidy_marks(root, xiaobo_chat.with_thread(root, xiaobo_chat.messages(root, cid=cid), cid)),
                                            "thinking": bool(xiaobo_chat.thinking(root, cid)), "live": xiaobo_chat.live(root, cid),
                                            "queued": [m["id"] for m in xiaobo_chat.unanswered(root, cid)],
                                            "paused": xiaobo_chat.paused(root, cid), "convs": xiaobo_chat.conversations(root),
                                            "conv": xiaobo_chat.meta(root, cid), "using": xiaobo_chat.model_label(root, config, cid),
                                            "choices": xiaobo_chat.available(config, root)})
                if body.get("op") == "access":   # 新手引导里一次全部允许（或在设置里收回）
                    return self._send(200, {"ok": True, "access": xiaobo.set_access(root, bool(body.get("all")))})
                if body.get("op") == "set_folders" and isinstance(body.get("folders"), list):
                    return self._send(200, {"ok": True, "folders": xiaobo.set_folders(root, body["folders"])})
                if body.get("op") == "candidates":
                    from . import discover
                    try:
                        found = discover.scan().get("projects") or []
                    except Exception as exc:
                        activity.swallowed(root, "app.xiaobo.candidates", exc)
                        found = []
                    picked = set(xiaobo.folders(root))
                    extra = [{"name": Path(f).name, "path": f, "age": "", "via": []} for f in picked if f not in {x["path"] for x in found}]
                    return self._send(200, {"ok": True, "folders": [{"name": x["name"], "path": x["path"], "age": x.get("age", ""),
                                                                     "via": x.get("via") or []} for x in found[:40]] + extra,
                                            "picked": sorted(picked)})
                return self._send(400, {"ok": False, "reply": "不认识这个操作。"})
            if path == "/api/positioning":   # 你主要做什么: one line in the owner's own words
                from . import positioning
                text = positioning.clean(body.get("text"))
                if not text:
                    return self._send(400, {"ok": False, "reply": "写一句你主要做什么，比如「做产品，负责会员和增长」。"})
                return self._send(200, {"ok": True, **positioning.set(root, text)})
            if path == "/api/workstyle":  # 做事方式的三个选择 (开工 / 提纲 / 自审), some or all of them
                from . import specs
                try:
                    st = specs.set_style(root, **{k: str(v) for k, v in body.items() if k in specs.STYLE})
                except ValueError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                if body.get("start") in ("auto", "ask"):   # the AI judges new items again: the waiting ones right away
                    from .config import load
                    from .workenv import kick
                    threading.Thread(target=kick, args=(root, load(root / "config.yaml")), kwargs={"force": True}, daemon=True).start()
                return self._send(200, {"ok": True, "style": st, "text": specs.describe(st)})
            if path == "/api/workmode":  # 做事方式: auto / fast / careful, for everything or for one item ("" = back to the default)
                from . import specs
                try:
                    specs.set_mode(root, str(body.get("mode") or ""), rid=str(body.get("rid") or "") or None)
                except ValueError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True})
            if path == "/api/aisources":  # the owner switches one of their other AIs (or a project) off for reading, or back on
                key = str(body.get("key") or "")
                if not re.fullmatch(r"(?:ai:[a-z_]{2,20}|project:.{1,500})", key):
                    return self._send(400, {"ok": False, "reply": "没有这个来源。"})
                _aisources_module().set_off(root, key, bool(body.get("off")))
                from . import habits
                if body.get("off") and hasattr(habits, "forget"):   # what it taught the memory templates goes too
                    habits.forget(root, key)
                if not body.get("off"):   # switched on by the owner: read now, not in the evening round (tidytime)
                    _aisources_module().start(root)
                return self._send(200, {"ok": True, "reply": "已关掉，读到的内容已从本机索引里删掉" if body.get("off") else "已打开，正在读取"})
            if path == "/api/spec":  # the owner edits a spec, or takes / drops a proposed revision
                from . import specs
                kind = str(body.get("kind") or "").strip()
                if body.get("catalog"):   # 我的交付物: look through the owner's history again, now
                    from .thread import set_setting
                    set_setting(root, "catalog:asked", datetime.now(TZ).isoformat(timespec="seconds"))
                    return self._send(200, {"ok": True})
                if not specs.valid(kind):
                    return self._send(400, {"ok": False, "reply": "类型名 1–20 个字，不能有符号。"})
                if body.get("seen_conflicts") is not None:   # the memory page has told the owner of these 待本人确认: once
                    from . import habits
                    habits.seen_conflicts(root, kind, [str(x) for x in body["seen_conflicts"] or []][:20])
                    return self._send(200, {"ok": True})
                if body.get("conflict"):   # the owner settles a 待本人确认: which sentence holds, or both
                    from . import habits
                    v = habits.choose(root, kind, str(body["conflict"]), "both" if body.get("keep") == "both" else body.get("keep"))
                    if v is None:
                        return self._send(400, {"ok": False, "reply": "这处已经定过了，或者找不到。"})
                    return self._send(200, {"ok": True, "version": v, "reply": f"定了，「{kind}」的模板记下了；不对可以在改动记录里撤销"})
                if body.get("undo") is not None:   # take back one change of a memory template (from the page or a conversation)
                    from . import habits
                    v = habits.undo(root, kind, int(body["undo"]))
                    if v is None:
                        return self._send(400, {"ok": False, "reply": "这次修改已经撤销过了，或者找不到。"})
                    return self._send(200, {"ok": True, "version": v, "reply": f"撤销了，「{kind}」的模板改回去了"})
                if body.get("proposal") == "accept":
                    specs.accept(root, kind)
                elif body.get("proposal") == "drop":
                    specs.drop(root, kind)
                else:
                    from . import habits
                    text = str(body.get("text") or "")
                    if text.strip() and habits.load(root, kind).get("sections") and not habits.parse(text):
                        return self._send(400, {"ok": False, "reply": "记忆模板要按小节写（## 结构、## 必有内容……），每句一行。"})
                    if not habits.owner_edit(root, kind, text):   # a memory template takes the edit sentence by sentence
                        specs.save(root, kind, text)
                    else:
                        from . import nativemem
                        try:
                            nativemem.sync_scoped(root, kind)   # their lines for one project follow into its own memory
                        except Exception:
                            pass
                return self._send(200, {"ok": True})
            if path == "/api/person":  # the owner says who this is (客户 / 同事, "" = back to the guess), writes about them, or asks 小清 to (re)write its understanding
                from . import contacts, people
                try:
                    if body.get("date"):   # 要记住的日子: switch its reminder on or off, or take it away
                        from . import keydates
                        if body.get("remove"):
                            keydates.remove(root, body.get("name"), str(body["date"]))
                        else:
                            keydates.put(root, body.get("name"), id=str(body["date"]), on=bool(body.get("on")))
                        return self._send(200, {"ok": True})
                    if body.get("merge"):
                        m = body["merge"] if isinstance(body["merge"], dict) else {}
                        amap, target = people.merge_person(root, m.get("alias") or body.get("name"), m.get("target"))
                        return self._send(200, {"ok": True, "aliases": amap, "target": target})
                    if body.get("unmerge"):
                        amap, old_target = people.unmerge_person(root, body["unmerge"])
                        return self._send(200, {"ok": True, "aliases": amap, "target": old_target})
                    if "note" in body:
                        return self._send(200, {"ok": True, "note": contacts.set_note(root, body.get("name"), body.get("note"))})
                    if body.get("ask"):
                        contacts.ask(root, body.get("name"), datetime.now(TZ))
                        return self._send(200, {"ok": True})
                    tags = people.set_kind(root, body.get("name"), body.get("kind") or "")
                except ValueError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True, "people": tags})
            if path == "/api/donehint":  # 「看起来办完了」 was wrong: not suggested again for the same words
                from . import donecheck
                if not donecheck.dismiss(root, str(body.get("rid") or "")):
                    return self._send(400, {"ok": False, "reply": "这件事没有待确认的「看起来办完了」。"})
                return self._send(200, {"ok": True})
            if path == "/api/project/location":
                from . import project_locations
                from .models import MatrixError
                try:
                    pid=int(body.get("id") or 0);op=body.get("op","status")
                    if op=="find":result=project_locations.start(root,pid,retry=bool(body.get("retry")))
                    elif op=="choose":result=project_locations.choose(root,pid,body.get("candidate"),body.get("version"))
                    elif op=="clear":
                        if not isinstance(body.get("version"),str) or len(body["version"])!=64:raise MatrixError("资料位置版本缺失，请重新打开后重试")
                        from . import projects
                        projects.set_folder(root,pid,"",expected_version=body.get("version"))
                        result=project_locations.status(root,pid)
                    else:result=project_locations.status(root,pid)
                    return self._send(200,{"ok":True,"location":result})
                except (MatrixError,ValueError,TypeError) as exc:
                    return self._send(400,{"ok":False,"reply":str(exc) if isinstance(exc,MatrixError) else "项目资料请求无效"})
            if path == "/api/projects":  # the owner's projects: add one, rename one, bind folder, or take one away
                from . import projects, xiaobo
                from .models import MatrixError
                try:
                    made = projects.create(root, body["add"], folder=body.get("folder")) if body.get("add") else None
                    if body.get("rename"):
                        old = projects.rename(root, body["rename"], body.get("name"))
                        if old:
                            try:
                                xiaobo.rename_dossier(root, old, projects._name(body.get("name")))
                            except (OSError, ValueError) as exc:
                                activity.swallowed(root, "app.projects.rename_dossier", exc)
                    if "folder" in body and body.get("id"):
                        projects.set_folder(root, body["id"], body.get("folder"))
                    if body.get("remove"):
                        projects.remove(root, body["remove"])
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True, "id": made, "projects": projects.all(root)})
            if path == "/api/item/document":
                from .localdoc import work_document
                from .workenv import work_base
                text = work_document((work_base(root), Path(root) / "state/work"), str(body.get("rid") or ""), str(body.get("name") or ""))
                if text is None:
                    return self._send(404, {"error": "这份事项文档尚未生成或已移走。"})
                return self._send(200, {"ok": True, "text": text})
            if path == "/api/item/prompt":  # the words the AI got for this item, as they were sent
                from .drive import prompt_path
                rid = str(body.get("rid") or "")
                target = prompt_path(root, rid) if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", rid) else None
                if not target or not target.is_file():
                    return self._send(200, {"ok": True, "text": "", "at": ""})
                at = datetime.fromtimestamp(target.stat().st_mtime, TZ).strftime("%m-%d %H:%M")
                return self._send(200, {"ok": True, "text": target.read_text(encoding="utf-8"), "at": at})
            if path == "/api/usage":
                from .models import MatrixError
                from . import usage
                try:
                    if body.get("price"):usage.set_price(root,body["price"])
                    if body.get("backfill"):usage.backfill(root)
                    return self._send(200,usage.report(root,body.get("start"),body.get("end"),body.get("group","feature")))
                except (ValueError,MatrixError) as exc:
                    return self._send(400,{"error":str(exc)})
            if path == "/api/listener/recover":
                import subprocess,plistlib
                plist=Path.home()/"Library/LaunchAgents/com.agent-matrix.listen.plist"
                try:
                    configured=plistlib.loads(plist.read_bytes()) if plist.exists() else {}
                    if sys.platform=="darwin" and Path(configured.get("WorkingDirectory","")).resolve()==Path(root).resolve():
                        result=subprocess.run(["launchctl","kickstart",f"gui/{os.getuid()}/com.agent-matrix.listen"],capture_output=True,timeout=10)
                        if result.returncode:raise ValueError("后台启动请求未完成，请从菜单栏重启监听")
                    else:
                        return self._send(400,{"ok":False,"reply":"此工作空间尚未安装后台服务；请从正式超级清单窗口继续，配置已可保存。"})
                except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                    return self._send(400,{"ok":False,"reply":str(exc) if isinstance(exc,ValueError) else "后台暂未启动，请稍后重试"})
                return self._send(200,{"ok":True,"reply":"已请求启动后台，正在等待心跳"})
            if path == "/api/item/organization":
                from .models import MatrixError
                try:
                    return self._send(200, {"ok":True,"items":organization_action(root,body)})
                except (MatrixError,ValueError,TypeError) as exc:
                    return self._send(400,{"ok":False,"reply":str(exc) if isinstance(exc,MatrixError) else "事项归属参数不正确"})
            if path == "/api/item/project":  # put items in a project (0 = none)
                from . import projects
                from .models import MatrixError
                from .snapshot import _snapshot
                rid = {int(r.get("编号") or 0): r.get("record_id") for r in _snapshot(root).get("rows") or []}
                ids = [rid[int(n)] for n in body.get("numbers") or [] if rid.get(int(n))]
                if not ids:
                    return self._send(400, {"ok": False, "reply": "找不到这个编号的事项。"})
                try:
                    projects.assign(root, ids, body.get("project"))
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True})
            if path == "/api/item/link":  # string two items together (or take the link away): earlier → later
                from . import itemlinks
                from .models import MatrixError
                from .snapshot import _snapshot
                rid = {int(r.get("编号") or 0): r.get("record_id") for r in _snapshot(root).get("rows") or []}
                earlier, later = rid.get(int(body.get("earlier") or 0)), rid.get(int(body.get("later") or 0))
                if not earlier or not later:
                    return self._send(400, {"ok": False, "reply": "找不到这个编号的事项。"})
                try:
                    itemlinks.link(root, earlier, later) if body.get("on", True) else itemlinks.unlink(root, earlier, later)
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True})
            if path in ("/api/reply/send", "/api/reply/drop", "/api/notice/send", "/api/notice/drop"):
                from . import replies
                from .config import load as load_config
                from .models import MatrixError
                rid = str(body.get("rid") or "")
                slot = replies.NOTICE if path.startswith("/api/notice/") else ""
                try:
                    if path.endswith("/drop"):
                        ok = replies.discard(root, rid, slot, version=body.get("version") or "")
                        return self._send(200 if ok else 400, {"ok": ok, "reply": "" if ok else "草稿状态已变化，请刷新。"})
                    return self._send(200, replies.send(root, load_config(root / "config.yaml"), rid, body.get("text"), slot, version=body.get("version") or ""))
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                except Exception as exc:
                    activity.swallowed(root, "app.reply_send", exc)
                    return self._send(400, {"ok": False, "reply": "未收到发送回执，请先在原会话核对。"})
            if path == "/api/approval":
                from . import approvals
                ok = approvals.decide(root, str(body.get("id") or ""), bool(body.get("allow")), body.get("note"))
                return self._send(200 if ok else 400, {"ok": ok, "reply": "" if ok else "这一步已经不在等了（AI 那一轮可能已结束）"})
            if path == "/api/backup/retry":
                from . import itemstore
                return self._send(200, {"ok": True, "retried": itemstore.retry_failed(root)})
            if path == "/api/reminders":   # 在等的事: 「等…就提醒我」
                return self._send(*reminder_action(root, body))
            if path == "/api/cloud":   # 超级清单账号: sign in through the browser, membership, devices, quotas
                # Finish the reply before stopping workers or the server. A following login must
                # wait for the previous account's cleanup, even if its browser disconnected.
                with self.server.cloud_action_lock:
                    after_reply = []
                    try:
                        self._send(*cloud_action(root, body, after_reply=after_reply))
                        self.wfile.flush()
                    finally:
                        for action in after_reply:
                            action()
                return
            if path == "/api/settings":
                from . import thread
                from . import aidrivers
                if any(k in body for k in ("tidy_at", "tidy_deep_day")):   # 整理时间 (in 运行时间)
                    from . import tidytime
                    try:
                        tidytime.choose(root, at=body.get("tidy_at"), deep_day=body.get("tidy_deep_day"))
                    except (ValueError, TypeError) as exc:
                        return self._send(400, {"ok": False, "reply": str(exc)})
                if any(k in body for k in ("run_mode", "run_days", "run_start", "run_end", "run_lead")):   # 运行时间
                    from . import worktime
                    try:
                        run = worktime.choose(root, mode=body.get("run_mode"), days=body.get("run_days"), start=body.get("run_start"),
                                              end=body.get("run_end"), lead=body.get("run_lead"))
                    except (ValueError, TypeError) as exc:
                        return self._send(400, {"ok": False, "reply": str(exc)})
                    _sync_work_hours(root, run)
                ai_names = {aidrivers.setting_of(d["name"]) for d in aidrivers.known(root)}
                from . import api_profiles
                for key in (*api_profiles.ROLE_KEYS, "main_ai"):
                    value = body.get(key)
                    allowed = {"codex", "claude", "gemini", "api"} | ({""} if key == "engine_fallback" else {"cindy"} | ai_names)
                    if isinstance(value, str) and (value in allowed or value.startswith("api:")):
                        roles = ("engine", "engine_sort") if key == "main_ai" else (key,)
                        api_profiles.select_roles(root, roles, value)
                if "work_root" in body:   # where projects without a folder of their own are worked on
                    from . import ownerdir
                    try:
                        ownerdir.set_work_root(root, body.get("work_root"))
                    except ValueError as exc:
                        return self._send(400, {"ok": False, "reply": str(exc)})
                from . import approvals
                if body.get("dev_mode") in approvals.MODES:
                    thread.set_setting(root, "dev_mode", body["dev_mode"])
                for want in ("want_feishu", "want_slack", "want_wechat", "want_wecom", "want_dingtalk", "want_mail", "want_telegram"):   # the owner means to connect it: the setup check then says how
                    if want in body:
                        thread.set_setting(root, want, bool(body[want]))
                if "cindy_project" in body:
                    thread.set_setting(root, "cindy_project", str(body["cindy_project"] or "")[:500])
                if "main_ai" in body:
                    try:   # what was waiting (an AI out of its limit …) goes on with the new one at once
                        from .workenv import kick
                        kick(root, force=True)
                    except Exception as exc:
                        activity.swallowed(root, "app.main_ai", exc)
                if "cindy_wake_url" in body and aidrivers_external():   # the address of Cindy's webhook trigger, pasted by the owner: tried at once
                    try:
                        hook = aidrivers.set_hook(root, "cindy", str(body["cindy_wake_url"] or ""))
                    except ValueError as exc:
                        return self._send(400, {"ok": False, "error": str(exc)})
                    if hook:
                        tried = aidrivers.send_wake(hook, "test")
                        return self._send(200, {"ok": True, "wake": tried})
                if any(k in body for k in ("worker_api_provider", "worker_api_base_url", "worker_api_key", "worker_api_model", "worker_api_format")):
                    from .config import load as load_config, save as save_config   # 模型接口: kept in config.yaml on this computer
                    from .engines import API_PROVIDERS
                    config = load_config(root / "config.yaml")
                    if body.get("worker_api_provider") in API_PROVIDERS:
                        config.worker_api_provider = body["worker_api_provider"]
                    for key in ("worker_api_base_url", "worker_api_key", "worker_api_model"):
                        if key in body:
                            setattr(config, key, str(body[key] or "").strip()[:300])
                    if "worker_api_format" in body:
                        from .engines import API_FORMATS
                        fmt = str(body["worker_api_format"] or "")
                        config.worker_api_format = fmt if fmt in API_FORMATS else ""
                    save_config(root / "config.yaml", config)
                if "worker_gemini_api_key" in body:  # kept in config.yaml on this computer, handed to the gemini command only
                    from .config import load as load_config, save as save_config
                    config = load_config(root / "config.yaml")
                    config.worker_gemini_api_key = str(body["worker_gemini_api_key"] or "").strip()[:200]
                    save_config(root / "config.yaml", config)
                if any(k in body for k in ("worker_model", "worker_claude_model", "worker_gemini_model")):  # model names live in config.yaml
                    from .config import load as load_config, save as save_config
                    config = load_config(root / "config.yaml")
                    from . import modelcheck
                    for key in ("worker_model", "worker_claude_model", "worker_gemini_model"):
                        if key in body:
                            value = " ".join(str(body[key] or "").split())[:80]
                            if key == "worker_model" and not value:
                                continue  # GPT needs a model name; Claude may use the account default
                            name = next(n for n, f in modelcheck.FIELD.items() if f == key)
                            known = {m["value"] for m in (modelcheck.known(root, name) or {}).get("models") or []}
                            if value not in known:   # not tried yet on this computer: try it before anything uses it
                                tried = modelcheck.check(root, config, name, models=[value])
                                if not any(m["value"] == value for m in tried["models"]):
                                    why = (tried.get("failed") or {}).get(value) or "没有回复"
                                    return self._send(400, {"ok": False, "reply": f"「{value or '账号默认'}」在这台电脑上用不了，没换：{why[:160]}"})
                            setattr(config, key, value)
                    save_config(root / "config.yaml", config)
                from .local_sessions import GPT_OPEN, PICKUP
                if body.get("pickup_app") in PICKUP:
                    thread.set_setting(root, "pickup_app", body["pickup_app"])
                if body.get("gpt_open") in GPT_OPEN:
                    thread.set_setting(root, "gpt_open", body["gpt_open"])
                if "builtin_driver" in body and aidrivers_external():   # 内置 AI 一直开着；不再能关掉去等外部 AI
                    thread.set_setting(root, "builtin_driver", bool(body["builtin_driver"]))
                if "onboarded" in body:
                    thread.set_setting(root, "onboarded", bool(body["onboarded"]))
                if isinstance(body.get("guide_version"), int):
                    thread.set_setting(root, "guide_version", body["guide_version"])
                switches = ("meeting_watch_enabled", "chat_watch_enabled", "feishu_tasks_enabled", "wechat_enabled",
                            "wecom_enabled", "dingtalk_enabled", "mail_enabled")
                per_source = [k for k in INTAKE_KEYS if body.get(k) in ("all", "accepted")]
                SWITCH_KIND = {"meeting_watch_enabled": "feishu", "chat_watch_enabled": "feishu", "feishu_tasks_enabled": "feishu",
                               "wechat_enabled": "wechat", "wecom_enabled": "wecom", "dingtalk_enabled": "dingtalk", "mail_enabled": "mail"}
                for key in switches:   # turning a source on: the free plan's two kinds, WeChat for Pro
                    if body.get(key) is True:
                        blocked = _source_gate(root, SWITCH_KIND[key])
                        if blocked:
                            return self._send(400, blocked)
                if (body.get("intake_mode") in ("all", "accepted", "manual") or body.get("brief_channel") in ("feishu", "local")
                        or body.get("lark_brand") in ("feishu", "lark") or any(k in body for k in switches) or per_source):
                    from .config import load as load_config, save as save_config
                    config = load_config(root / "config.yaml")
                    if body.get("brief_channel") in ("feishu", "local"):
                        config.brief_channel = body["brief_channel"]
                    if body.get("lark_brand") in ("feishu", "lark"):   # 飞书 or the international Lark; lark-cli's --brand
                        config.lark_brand = body["lark_brand"]
                    for key in switches:
                        if key in body:
                            setattr(config, key, bool(body[key]))
                    if config.meeting_watch_enabled and not config.meeting_watch_started_at:  # only meetings from today on
                        config.meeting_watch_started_at = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
                    if body.get("intake_mode") in ("all", "accepted", "manual"):
                        config.intake_mode = body["intake_mode"]
                        if config.intake_mode != "manual":  # what is taken in gets worked on
                            config.prework_enabled = True
                        if config.intake_mode == "all":      # 全能: the AI also decides on its own what it can do
                            thread.set_setting(root, "auto_assign", True)
                    for key in per_source:
                        setattr(config, key, body[key])
                    save_config(root / "config.yaml", config)
                    if body.get("intake_tasks") == "all":   # 分给我就接: what was waiting for a yes is taken in too
                        return self._send(200, {"ok": True, "taken": _take_waiting_tasks(root, config, self.server.commands)})
                if "owner_name" in body or "owner_aliases" in body:  # how the owner is addressed in meetings and chats
                    from .config import load as load_config, save as save_config
                    config = load_config(root / "config.yaml")
                    name = " ".join(str(body.get("owner_name") or "").split())[:40]
                    if name:  # an empty name would make every meeting action "not the owner's"
                        config.owner_name = name
                    if isinstance(body.get("owner_aliases"), list):
                        config.owner_aliases = list(dict.fromkeys(str(a).strip()[:20] for a in body["owner_aliases"] if str(a).strip()))[:10]
                    save_config(root / "config.yaml", config)
                if (body.get("chat_review_every_minutes") in (0, 5, 15, 30, 60)
                        or body.get("chat_settle_minutes") in (0, 2, 3, 5, 10)
                        or body.get("chat_poll_minutes") in POLL_CHOICES
                        or "prework_enabled" in body or "worker_mcp" in body or "worker_sandbox" in body
                        or "chat_skip_chats" in body or "chat_skip_words" in body or "chat_customer_chats" in body):
                    from .config import load, save  # config.yaml: the listener and worker read these there
                    config = load(root / "config.yaml")
                    if body.get("chat_poll_minutes") in POLL_CHOICES:
                        config.chat_poll_minutes = body["chat_poll_minutes"]
                    if body.get("chat_review_every_minutes") in (0, 5, 15, 30, 60):
                        config.chat_review_every_minutes = body["chat_review_every_minutes"]
                    if body.get("chat_settle_minutes") in (0, 2, 3, 5, 10):
                        config.chat_settle_minutes = body["chat_settle_minutes"]
                    if "prework_enabled" in body:
                        config.prework_enabled = bool(body["prework_enabled"])
                    if "worker_mcp" in body:
                        config.worker_mcp_tools = ["*"] if body["worker_mcp"] else []
                    if "worker_sandbox" in body:
                        config.worker_sandbox = bool(body["worker_sandbox"])
                    for key in ("chat_skip_chats", "chat_skip_words", "chat_customer_chats"):
                        if isinstance(body.get(key), list):
                            setattr(config, key, list(dict.fromkeys(str(w).strip()[:40] for w in body[key] if str(w).strip()))[:100])
                    save(root / "config.yaml", config)
                    if config.prework_enabled and body.get("prework_enabled"):
                        from .workenv import kick  # start on the waiting AI items now, not at the next 2-minute tick
                        threading.Thread(target=kick, args=(root, config), kwargs={"force": True}, daemon=True).start()
                if "auto_assign" in body:
                    thread.set_setting(root, "auto_assign", bool(body["auto_assign"]))
                    if body["auto_assign"]:  # judge the waiting items right away
                        from .config import load
                        from .workenv import kick
                        kick(root, load(root / "config.yaml"), force=True)
                return self._send(200, {"ok": True})
            if path in ("/api/store", "/api/notion/connect"):
                from .models import MatrixError
                from . import notion, storemode
                try:
                    if path == "/api/notion/connect":
                        return self._send(200, {"ok": True, **notion.connect(root, body.get("token"), body.get("page"))})
                    return self._send(200, {"ok": True, "mode": storemode.choose(root, body.get("mode"))})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                except OSError:
                    return self._send(400, {"ok": False, "reply": "连不上 Notion，检查网络后再试。"})
            if path.startswith("/api/jira/"):
                from .models import MatrixBusy, MatrixError
                from .engines import judge_jira_reply, translate_jira
                from .sources import jira
                try:
                    if path == "/api/jira/connect":
                        blocked = _source_gate(root, "jira")
                        if blocked:
                            return self._send(400, blocked)
                        return self._send(200, {"ok": True, **jira.connect(root, body.get("site"), body.get("email"), body.get("token"))})
                    if path == "/api/jira/sync":   # 立即同步: don't wait for the 10-minute round
                        return self._send(200, {"ok": True, **jira.sync_now(root, translate=translate_jira, judge=judge_jira_reply)})
                    if path == "/api/jira/title":   # fields shown in front of item titles, e.g. App Plan
                        return self._send(200, {"ok": True, "fields": jira.title_fields(root, body.get("fields") or [])})
                    if path == "/api/jira/unassigned":   # projects whose issues nobody has yet come in too
                        return self._send(200, {"ok": True, **jira.watch_projects(root, body.get("projects") or [], body.get("field"))})
                    if path == "/api/jira/others":   # follow another person's open issues too, or stop
                        return self._send(200, {"ok": True, "others": jira.follow(root, body.get("add"), body.get("remove"))})
                    if path == "/api/jira/disconnect":
                        jira.disconnect(root)
                        return self._send(200, {"ok": True})
                except MatrixBusy:
                    return self._send(400, {"ok": False, "reply": "小清正在忙别的，过一会儿再点一次。"})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                except OSError:
                    return self._send(400, {"ok": False, "reply": "连不上 Jira，检查地址和网络后再试。"})
            if path.startswith("/api/slack/"):
                from .config import load
                from .models import MatrixError
                from .sources import slack
                try:
                    if path == "/api/slack/connect":
                        blocked = _source_gate(root, "slack")
                        if blocked:
                            return self._send(400, blocked)
                        return self._send(200, {"ok": True, **slack.connect(root, body.get("token"))})
                    if path == "/api/slack/disconnect":
                        slack.disconnect(root)
                        return self._send(200, {"ok": True})
                    if path == "/api/slack/approvals/connect":
                        return self._send(200, {"ok": True, **slack.connect_approvals(root, body.get("bot"), body.get("app"))})
                    if path == "/api/slack/approvals/disconnect":
                        slack.disconnect_approvals(root)
                        return self._send(200, {"ok": True})
                    if path == "/api/slack/try":
                        hours = min(max(float(body.get("hours") or 24), 1), 168)
                        return self._send(200, {"ok": True, **slack.dry_run(load(root / "config.yaml"), hours=hours)})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                except OSError:
                    return self._send(400, {"ok": False, "reply": "连不上 Slack，检查网络后再试。"})
            if path == "/api/session/associate":
                from . import local_sessions
                from .models import MatrixError
                try:
                    result = local_sessions.associate(root, str(body.get("key") or ""), int(body.get("n") or 0))
                    return self._send(200, {"ok": True, **result})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/session/transcript":
                from .config import load
                from .models import MatrixError
                from . import sessions as ai_sessions
                try:
                    return self._send(200, {"ok": True, **ai_sessions.transcript(root, load(root / "config.yaml"), str(body.get("job") or ""),
                                                                                 run=body.get("run") is True)})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/chat/flush":
                from . import syncnow
                from .config import load
                from .workenv import kick
                syncnow.ask(root)
                threading.Thread(target=kick, args=(root, load(root / "config.yaml")), kwargs={"force": True}, daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/cindy/setup":
                if not aidrivers_external():
                    return self._send(410, {"ok": False, "reply": "这个功能已停用"})
                from . import local_sessions
                return self._send(200, {"ok": True, "text": local_sessions.cindy_setup_text(root)})
            if path == "/api/providers":
                from . import api_profiles
                from .models import MatrixError
                try:
                    action, pid = body.get("action"), str(body.get("id") or "")
                    if action == "models":
                        from . import modelcheck
                        names, error = modelcheck.api_fetch(api_profiles.draft_config(root, body), exact=True)
                        return self._send(200, {"ok": True, "models": names, "error": error})
                    if action in {"save", "test_save"}:
                        pid = api_profiles.save_profile(root, body, verify=action == "test_save")
                        return self._send(200, {"ok": True, "id": pid})
                    if action == "test":
                        return self._send(200, {"ok": True, "result": api_profiles.test_profile(root, pid)})
                    if action == "default":
                        api_profiles.set_default(root, pid)
                    elif action == "remove":
                        api_profiles.remove(root, pid)
                    else:
                        return self._send(400, {"ok": False, "reply": "不认识这个操作。"})
                    return self._send(200, {"ok": True})
                except (ValueError, MatrixError) as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/engine/test":
                from .config import load
                from .engines import test_engine
                name = body.get("engine")
                if name not in {"codex", "claude", "gemini", "api"}:
                    return self._send(400, {"ok": False, "reply": "不认识这个 AI。"})
                cfg = load(root / "config.yaml")
                result = test_engine(root, cfg, name)
                if name != "api":   # connected or not, which models answer may have changed with it
                    from . import modelcheck
                    modelcheck.check_later(root, cfg, name)
                return self._send(200, {"ok": True, **result})
            if path == "/api/sync":   # 立即同步: read every source now and hand what is new to the AI at once
                from . import syncnow
                if body.get("view"):
                    return self._send(200, {"ok": True, **syncnow.view(root)})
                got = syncnow.ask(root)
                if got.get("ok"):
                    from .sources import outside, wechat
                    wechat.NOW.set()
                    outside.NOW.set()
                return self._send(200, got)
            if path == "/api/connect":   # 连接企业微信 / 钉钉: install the command if missing, sign in by QR code, try reading
                from .sources import connect
                tool = str(body.get("tool") or "")
                if tool not in connect.TOOLS:
                    return self._send(400, {"ok": False, "reply": "不认识要接的是什么。"})
                if body.get("off"):   # 断开: stop reading; the command stays signed in, as the owner left it
                    from .config import load as load_config, save as save_config
                    config = load_config(root / "config.yaml")
                    setattr(config, connect.TOOLS[tool]["field"], False)
                    save_config(root / "config.yaml", config)
                    return self._send(200, {"ok": True})
                blocked = _source_gate(root, tool)   # wecom / dingtalk: the free plan's two kinds
                if blocked:
                    return self._send(400, blocked)
                return self._send(200, {"ok": True, **(connect.view(tool) if body.get("view") else connect.start(root, tool))})
            if path == "/api/outside/check":   # 试读一下 企业微信 / 钉钉
                from .config import load
                from .sources import dingtalk, wecom
                module = {"wecom": wecom, "dingtalk": dingtalk}.get(str(body.get("tool") or ""))
                if not module:
                    return self._send(400, {"ok": False, "reply": "不认识要试的是什么。"})
                return self._send(200, module.check(load(root / "config.yaml")))
            if path == "/api/context":
                from . import context_sources
                from .models import MatrixError
                try:
                    result = context_sources.action(root, body, self.server.server_address[1])
                except MatrixError as exc:
                    result = {"ok": False, "reply": str(exc)}
                except Exception:
                    result = {"ok": False, "reply": "读取失败，请核对所选资料与访问权限，再重试。"}
                return self._send(200, result)
            if path == "/api/mail":   # 邮箱：加一个、试一下、关掉 / 打开、删掉
                return self._send(200, _mail_api(root, body))
            if path == "/api/telegram":   # 电报：填 token 并试一下、试读、关掉 / 打开、移除
                return self._send(200, _telegram_api(root, body))
            if path == "/api/sync/interval":   # per-channel sync interval in seconds (wechat/feishu/wecom/dingtalk/slack/mail)
                src = str(body.get("source") or "").strip()
                if src not in ("wechat", "feishu", "wecom", "dingtalk", "slack", "mail", "telegram"):
                    return self._send(400, {"ok": False, "error": "不支持该来源的同步频率设置。"})
                try:
                    secs = int(body.get("seconds"))
                except (TypeError, ValueError):
                    return self._send(400, {"ok": False, "error": "同步间隔格式不正确。"})
                lo, hi = (10, 600) if src == "wechat" else (60, 3600)
                secs = max(lo, min(hi, secs))
                from .workenv import State
                st = State(root / "state/state.db")
                try:
                    cur = st.get("sync:intervals") or {}
                    if not isinstance(cur, dict):
                        cur = {}
                    cur[src] = secs
                    st.set("sync:intervals", cur)
                    if src == "feishu":
                        st.db.execute("DELETE FROM kv WHERE key='chats:next-poll'")
                        st.db.commit()
                finally:
                    st.close()
                if src == "wechat":
                    from .sources import wechat
                    wechat.NOW.set()
                elif src in ("wecom", "dingtalk", "mail"):
                    from .sources import outside
                    outside.NOW.set()
                return self._send(200, {"ok": True, "poll_intervals": cur})
            if path == "/api/wechat/retry":   # 「开好了，马上试」: the WeChat reader goes now
                from .sources import wechat
                wechat.NOW.set()
                return self._send(200, {"ok": True})
            if path == "/api/wechat/contacts":   # search WeChat contacts & recent sessions (contact.db + session.db)
                from .config import load
                from .models import MatrixError
                from .sources import wechat
                try:
                    items = wechat.search_contacts(load(root / "config.yaml"), query=str(body.get("q") or ""), limit=int(body.get("limit") or 30))
                    return self._send(200, {"ok": True, "contacts": items})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "error": str(exc)})
            if path == "/api/wechat/watch":   # add/remove a WeChat friend or group to priority session-stream watch
                from . import people
                from .sources import wechat
                from .workenv import State
                st = State(root / "state/state.db")
                add_friend = None
                try:
                    cur = st.get("wechat:watch") or []
                    if not isinstance(cur, list):
                        cur = []
                    if body.get("remove"):
                        rem = str(body["remove"]).strip()
                        cur = [x for x in cur if isinstance(x, dict) and x.get("id") != rem and x.get("name") != rem]
                    elif isinstance(body.get("add"), dict):
                        a = body["add"]
                        uid = str(a.get("id") or "").strip()[:80]
                        name = " ".join(str(a.get("name") or "").split())[:60]
                        group = bool(a.get("group"))
                        if not name:
                            return self._send(400, {"ok": False, "error": "缺少好友或会话名称。"})
                        key_id = uid or name
                        cur = [x for x in cur if isinstance(x, dict) and x.get("id") != key_id and x.get("name") != name]
                        cur.insert(0, {"id": key_id, "name": name, "group": group})
                        cur = cur[:50]
                        if uid:   # reset cursor so immediate sync pulls this friend's latest message right now
                            st.db.execute("DELETE FROM kv WHERE key=?", ("wechat:cursor:" + uid,))
                        if not group:
                            add_friend = name
                    st.set("wechat:watch", cur)
                finally:
                    st.close()
                if add_friend and add_friend not in people.tags(root):   # register in 身边的人 as 好友
                    people.set_kind(root, add_friend, "好友")
                wechat.NOW.set()
                return self._send(200, {"ok": True, "watch": cur})
            if path == "/api/wechat/renew":   # 更新钥匙: the system's own password box; then read at once
                from .config import load
                from .sources import wechat
                got = wechat.renew(load(root / "config.yaml"))
                if got.get("ok") or got.get("blocked"):
                    from .workenv import State
                    st = State(root / "state/state.db")
                    try:   # remember the outcome so the page shows it at once: cleared, or 「受微信限制」 (no more button)
                        patch = {"stale": 0, "behind": False} if got.get("ok") else {"blocked": True}
                        st.set("wechat:status", {**(st.get("wechat:status") or {}), **patch})
                    finally:
                        st.close()
                return self._send(200, got)
            if path == "/api/permissions":   # 系统权限: look again now, or open the settings page for one of them
                from .config import load
                permissions = _permissions_module()
                cfg = load(root / "config.yaml")
                if body.get("op") in ("notify", "quiet", "background"):   # the owner's own switches (turn off, and on again)
                    from . import notices
                    try:
                        if body["op"] == "notify":
                            notices.set_enabled(root, bool(body.get("on")))
                        elif body["op"] == "quiet":
                            notices.set_quiet(root, bool(body.get("on", True)), body.get("from"), body.get("to"))
                        else:
                            done = permissions.set_background(root, bool(body.get("on")))
                            if not done["ok"]:
                                return self._send(500, {"ok": False, "reply": "没切换成功，稍后再试一次。"})
                            return self._send(200, {"ok": True, "shell": done["shell"], "permissions": permissions.refresh(root, cfg)})
                    except ValueError as exc:
                        return self._send(400, {"ok": False, "reply": str(exc)})
                    return self._send(200, {"ok": True, "permissions": permissions.cached(root, cfg)})
                if body.get("op") == "open":
                    key = str(body.get("key") or "")
                    shown = str(root) if key == "storage" else os.environ.get("XIAOBO_APP") or ""   # the folder / the app to switch on
                    if not permissions.open_settings(key, app_path=shown):
                        return self._send(400, {"ok": False, "reply": "没有这项设置。"})
                    return self._send(200, {"ok": True})
                return self._send(200, {"ok": True, "permissions": permissions.refresh(root, cfg)})
            if path == "/api/wechat/fda":   # macOS keeps WeChat's files from 小清: open the settings page and show the program to add
                import subprocess
                from .workenv import State
                st = State(root / "state/state.db")
                try:
                    app_path = (st.get("wechat:status") or {}).get("fda") or ""
                finally:
                    st.close()
                if sys.platform != "darwin":
                    return self._send(400, {"ok": False, "reply": "现在不需要这一步。"})
                if body.get("restart"):   # just allowed: macOS gives the permission only to a program started after that
                    if not os.environ.get("XIAOBO_APP"):
                        return self._send(400, {"ok": False, "reply": "后台不是由超级清单启动的：请点击菜单栏超级清单图标 →「重启监听」后再检测。"})
                    subprocess.Popen(["/bin/sh", "-c", f"sleep 1; launchctl kickstart -k gui/{os.getuid()}/com.agent-matrix.listen"],
                                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return self._send(200, {"ok": True, "restarting": True})
                app_path = app_path or os.environ.get("XIAOBO_APP") or ""
                if not app_path:
                    return self._send(400, {"ok": False, "reply": "现在不需要这一步。"})
                subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"], timeout=20)
                subprocess.run(["open", "-R", app_path], timeout=20)
                return self._send(200, {"ok": True, "app": app_path})
            if path == "/api/models/check":   # try every model this AI might use; keep those that answer
                from .config import load
                from . import modelcheck
                name = body.get("engine")
                if name == "api":   # the owner's own key: the provider lists its models itself
                    return self._send(200, {"ok": True, **modelcheck.api_list(root, load(root / "config.yaml"))})
                if name not in {"codex", "claude", "gemini"}:
                    return self._send(400, {"ok": False, "reply": "不认识这个 AI。"})
                return self._send(200, {"ok": True, **modelcheck.check(root, load(root / "config.yaml"), name)})
            if path == "/api/session/unbind":
                from . import local_sessions
                return self._send(200, local_sessions.unbind(root, str(body.get("key") or "")))
            if path in ("/api/session/start", "/api/session/cindy", "/api/session/pickup"):
                from .config import load
                from .models import MatrixError
                from .snapshot import _snapshot
                from .drive import _history_text
                from . import local_sessions
                n = int(body.get("n") or 0)
                row = next((r for r in _snapshot(root).get("rows", []) if str(r.get("编号")) == str(n)), None)
                if not row:
                    return self._send(400, {"ok": False, "reply": "找不到这件事。"})
                item = {"record_id": row["record_id"], "n": n, "title": row.get("标题"), "status": row.get("状态"), "who": row.get("执行方"),
                        "due": str(row.get("截止日") or "")[:10], "source": row.get("来源"), "source_url": _url(row.get("来源链接")),
                        "next": row.get("下一步动作"), "criterion": row.get("完成标准"), "quote": _clean(row.get("原话引用")),
                        "url": _url(row.get("交付物链接")), "extra": _clean(row.get("补充材料")),
                        "rejected": _clean(row.get("退回意见"))}
                try:
                    start = {"/api/session/cindy": local_sessions.start_in_cindy, "/api/session/start": local_sessions.start_for_item}.get(path, local_sessions.pick_up)
                    extra = {"where": str(body["app"])} if path == "/api/session/pickup" and body.get("app") else {}   # this item, this once
                    return self._send(200, {"ok": True, **start(root, load(root / "config.yaml"), item,
                                                               history=_history_text(root, row["record_id"], 40), **extra)})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/item/chat-done":   # 聊完了，接着做: the owner talked it through in the AI's own conversation
                from .models import MatrixError
                from .drive import chat_returned
                try:
                    return self._send(200, chat_returned(root, str(body.get("rid") or ""), by="me", summary=str(body.get("summary") or "")))
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/session/open":
                from .config import load
                from .models import MatrixError
                from . import local_sessions
                try:
                    return self._send(200, {"ok": True, **local_sessions.open_session(root, load(root / "config.yaml"), str(body.get("job") or ""), original=body.get("original") is True)})
                except MatrixError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/inbox/dismiss":   # 不用管了 on a notice
                from . import inbox
                if not inbox.dismiss(root, body.get("id") or 0):
                    return self._send(400, {"ok": False, "reply": "找不到这条通知。"})
                return self._send(200, {"ok": True})
            if path == "/api/folder/undo":   # 撤销这一轮的改动: what one run changed in the owner's git folder
                from . import ownerdir
                rid, round_id = str(body.get("record_id") or ""), str(body.get("round") or "")
                if not re.fullmatch(r"rec[A-Za-z0-9]+", rid) or not re.fullmatch(r"[0-9a-f]{12}", round_id):
                    return self._send(400, {"ok": False, "reply": "撤销的是哪一轮没说清楚。"})
                try:
                    return self._send(200, {"ok": True, "reply": ownerdir.undo_round(root, rid, round_id)})
                except ValueError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
            if path == "/api/native-memory":   # a memory one of the owner's AIs keeps for a project, changed where it lives
                from . import nativemem, projects
                folder = projects.folder_of(root, int(body.get("project") or 0))
                if not folder:
                    return self._send(400, {"ok": False, "reply": "这个项目还没有对应的文件夹。"})
                try:
                    if body.get("read"):   # the whole text, to edit it
                        return self._send(200, {"ok": True, "text": nativemem.read_memory(folder, str(body.get("path") or ""))})
                    reply = (nativemem.undo_edit(root, str(body.get("path") or "")) if body.get("undo")
                             else nativemem.edit(root, folder, str(body.get("path") or ""), body.get("text") or ""))
                except ValueError as exc:
                    return self._send(400, {"ok": False, "reply": str(exc)})
                return self._send(200, {"ok": True, "reply": reply})
            if path == "/api/memory/undo":   # 撤销 something the AI changed in the memory by itself
                from . import habits, tidy
                problem = tidy.undo(root, body.get("id") or 0, template=lambda kind, v: habits.undo(root, kind, v))
                if problem:
                    return self._send(400, {"ok": False, "reply": problem})
                return self._send(200, {"ok": True})
            if path == "/api/read":
                from . import inbox
                inbox.mark_read(root, None if body.get("all") else [int(x) for x in body.get("ids") or []])
                return self._send(200, {"ok": True})
        except ValueError as exc:
            return self._send(400, {"ok": False, "reply": str(exc)})
        except Exception as exc:
            return self._send(500, {"ok": False, "reply": f"出错了：{type(exc).__name__}"})
        return self._send(404, {"error": "not found"})


class _Server(ThreadingHTTPServer):
    """The port is this copy's alone. Windows lets a second program bind a port that is open with SO_REUSEADDR, and
    then each request goes to either copy: a page from one, its data from the other, refused. So there the port is
    taken exclusively; elsewhere reuse only skips the wait after a restart."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        import socket
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # the page or a poller closed the connection mid-response (very common with the webview and 运行日志 polling):
        # harmless, so do not dump a whole traceback into the log the owner now watches
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def make_server(root, port):
    from . import api_profiles
    from .instance_command import install
    install(root)
    api_profiles.migrate_gemini(root)
    try:   # old 备材料 items folded into their items, then deleted (backed up first); nothing to do once done
        prep_cleanup.run(root)
    except Exception as exc:   # the page still opens; the next start tries again
        from . import activity
        activity.swallowed(root, "prep_cleanup", exc)
    server = _Server(("127.0.0.1", port), Handler)
    server.root, server.token = Path(root), token(root)
    server.cloud_action_lock = threading.Lock()
    server.instance = secrets.token_hex(12)
    server.daemon_threads = True
    from .commands import Commands
    server.commands = Commands(root)
    info = Path(root) / "state/app.json"
    info.write_text(json.dumps({"port": port, "pid": os.getpid(), "url": f"http://127.0.0.1:{port}/"}))
    return server


def local_proxy_down():
    """The computer is told to send web traffic through a proxy on this machine (Clash and the like) that is not
    running: lark-cli, npm and the rest then cannot reach the internet. Returns that address, or None."""
    import socket
    from urllib.parse import urlparse
    for key in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy"):
        value = os.environ.get(key)
        if not value:
            continue
        url = urlparse(value if "://" in value else "http://" + value)
        if url.hostname in ("127.0.0.1", "localhost") and url.port:
            try:
                socket.create_connection((url.hostname, url.port), timeout=0.5).close()
                return None
            except OSError:
                return f"{url.hostname}:{url.port}"
        return None
    return None


def setup_view(root):
    """For the settings page: who will do the setting up, what waits for it, what it is doing and what it asked for."""
    from . import aidrivers, drive, setupasks, thread
    engine = thread.setting(root, "engine", "codex")
    name = aidrivers.name_in(engine)
    known = {d["name"]: d for d in aidrivers.known(root)}
    driver = {"name": name or ("Cindy" if engine == "cindy" else ""),
              "online": bool(known.get(name, {}).get("online")) if name else engine == "cindy"}
    asks = setupasks.pending(root)
    jobs = {j["ref"].get("what"): {"by": j.get("driver"), "step": j.get("step") or "", "title": j.get("title"),
                                   "said": (asks.get(j["ref"].get("what")) or {}).get("said") or ""}
            for j in drive.open_jobs(root) if j["kind"] == "setup"}
    gave_up = {w: thread.setting(root, "setup:gave_up:" + w, None) for w in setupasks.WHAT}
    return {"driver": driver, "asks": asks, "doing": jobs, "gave_up": {w: g for w, g in gave_up.items() if g}}


def start_background(root, config):
    """Called by the listener: serve the client from the always-on process. A second copy just skips."""
    try:
        from . import inbox, thread
        thread.backfill(root)
        inbox.import_history(root)
        try:
            from . import update
            update.settle(root)   # an update that was under way has landed
        except Exception as exc:
            activity.swallowed(root, "app.update_settle", exc)
        from . import meeting_review
        meeting_review.backfill_meetings(root)  # earlier meetings become history (quietly, once)
    except Exception as exc:
        activity.swallowed(root, "app.start_background", exc)
    try:
        server = make_server(root, config.app_port)
    except OSError:
        # Busy: fine if it is another 小清; if some other program holds the port, say so loudly.
        if not is_xinxiang(config.app_port):
            from . import activity
            activity.log(root, "error", f"超级清单打不开：端口 {config.app_port} 被别的程序占用",
                         detail="在 config.yaml 里把 app_port 改成别的数字，再重启监听和超级清单.app（macapp/build.sh）。", status="failed")
        return None
    threading.Thread(target=server.serve_forever, daemon=True, name="xinxiang").start()
    return server


def is_xinxiang(port):
    """Is the program answering on this port 小清 (and not some other local server)?"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
            return any(t in r.read(4000).decode("utf-8", "ignore") for t in ("<title>超级清单</title>", "<title>小波</title>", "<title>心响</title>"))
    except Exception:
        return False


def main(argv=None):
    from .config import load
    p = argparse.ArgumentParser(description="超级清单本机客户端")
    p.add_argument("--config", type=Path, default=Path("config.yaml"))
    p.add_argument("--open", action="store_true")
    args = p.parse_args(argv)
    from .spaces import command_config
    path = command_config(p, args.config)
    config = load(path)
    from . import inbox, thread
    thread.backfill(path.parent)
    inbox.import_history(path.parent)
    server = make_server(path.parent, config.app_port)
    url = f"http://127.0.0.1:{config.app_port}/"
    print(json.dumps({"ok": True, "url": url}))
    if args.open:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())

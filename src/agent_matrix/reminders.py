"""在等的事：「等…就提醒我」。

一条提醒 = 等什么（条件）+ 然后做什么 + 可选的跟谁有关、关联事项、期限。从这些地方来：
    事项点「卡住」填的条件（条件发生后自动解除卡住，回到待办）
    会议里「等条件再定」的事（原先只在后续会议谈到同话题时提醒）
    聊天、邮件、会议提取时 AI 认出的「X 之后告诉我 / 等 X 我再…」（必须引用原话）
    本人在事项、同事、客户页手动加的；客户页的「盯着」（kind=watch，告知后继续盯）

条件是否发生由 AI 在每批新消息、会议结论提取时一起判断，必须给出来源消息和原话，程序核对原话真的在那条消息里
才算（同「聊天证实办完」）。发生后：清单里一条通知，事项里一句话（也写进这件事的小清对话）。本人可以「已告知」
关掉、让小清起草一条消息（本人自己发），或者「还没好」——这条证据作废，同一证据不再触发。设了期限的到期还没发生，
提醒一次。

    add(root, wait_for, then_do, ...)    新建（同一来源同一出处只建一次）
    for_ai(root)                         还开着的，交给提取的 AI 一起看
    hit(root, id, evidence)              条件发生了（证据核对过之后调用）
    act(root, id, op)                    已告知 done / 还没好 notyet / 不等了 cancel
    due_check(root, today)               到期没发生的，提醒一次
    sync_items(root, rows)               「卡住」的条件迁进来；不卡了的自动结束
    migrate_meetings(root)               会议「等条件再定」迁进来
    view(root, rows, today)              页面要的（无网络、无模型）
"""
from datetime import date, datetime
from hashlib import sha1
import json
from pathlib import Path
import re

from . import db as database
from .timeutil import TZ

TABLE = """CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL DEFAULT 'wait',
    wait_for TEXT NOT NULL, then_do TEXT NOT NULL DEFAULT '', person TEXT NOT NULL DEFAULT '', record_id TEXT NOT NULL DEFAULT '',
    n INTEGER, due TEXT, source TEXT NOT NULL, source_ref TEXT NOT NULL, quote TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open', hit TEXT, rejected TEXT NOT NULL DEFAULT '[]', due_told TEXT,
    created TEXT NOT NULL, updated TEXT NOT NULL, UNIQUE(source, source_ref))"""
KEYS = ("id", "kind", "wait_for", "then_do", "person", "record_id", "n", "due", "source", "source_ref", "quote", "status",
        "hit", "rejected", "due_told", "created", "updated")
SOURCE_LABEL = {"item": "挂起时填写", "meeting": "会议里说的", "chat": "聊天里说的", "mail": "邮件里说的", "manual": "手动添加", "watch": "盯着"}
PARKED = "本人挂起"   # reply.PARKED: an item the owner parked by hand (the AI's own 卡住 carries its question instead)


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def _db(root):
    db = database.open(root, "xinxiang")
    db.execute(TABLE)
    return db


def _clean(text, limit):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _row(r):
    out = dict(zip(KEYS, r))
    out["hit"] = json.loads(out["hit"]) if out["hit"] else None
    out["rejected"] = json.loads(out["rejected"] or "[]")
    return out


def get(root, rid):
    db = _db(root)
    try:
        r = db.execute(f"SELECT {','.join(KEYS)} FROM reminders WHERE id=?", (int(rid),)).fetchone()
    finally:
        db.close()
    return _row(r) if r else None


def listing(root, statuses=("open", "hit")):
    db = _db(root)
    try:
        rows = db.execute(f"SELECT {','.join(KEYS)} FROM reminders WHERE status IN ({','.join('?' * len(statuses))}) "
                          "ORDER BY id", statuses).fetchall()
    finally:
        db.close()
    return [_row(r) for r in rows]


def add(root, wait_for, then_do="", *, person="", record_id="", n=None, due=None, source="manual", source_ref=None,
        quote="", kind="wait"):
    """A new reminder; the same source and place gives the same one back (its id)."""
    wait_for = _clean(wait_for, 120)
    if not wait_for:
        raise ValueError("写一下在等什么")
    if source not in SOURCE_LABEL:
        raise ValueError("不认识的来源")
    if due:
        try:
            due = date.fromisoformat(str(due)[:10]).isoformat()
        except ValueError:
            raise ValueError("期限要写成日期") from None
    ref = str(source_ref or sha1(f"{wait_for}|{then_do}|{person}|{record_id}|{_now()}".encode()).hexdigest()[:16])
    now = _now()
    db = _db(root)
    try:
        with db:
            db.execute("INSERT OR IGNORE INTO reminders (kind, wait_for, then_do, person, record_id, n, due, source, source_ref, quote,"
                       " created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("watch" if kind == "watch" else "wait", wait_for, _clean(then_do, 120), _clean(person, 40), str(record_id or ""),
                        int(n) if str(n or "").isdigit() else None, due, source, ref, _clean(quote, 400), now, now))
            return db.execute("SELECT id FROM reminders WHERE source=? AND source_ref=?", (source, ref)).fetchone()[0]
    finally:
        db.close()


def _set(root, rid, **fields):
    fields["updated"] = _now()
    db = _db(root)
    try:
        with db:
            db.execute("UPDATE reminders SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?",
                       (*[json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in fields.values()], int(rid)))
    finally:
        db.close()


def edit(root, rid, **changes):
    r = get(root, rid)
    if not r:
        raise ValueError("没有这条提醒")
    out = {}
    if "wait_for" in changes:
        out["wait_for"] = _clean(changes["wait_for"], 120)
        if not out["wait_for"]:
            raise ValueError("写一下在等什么")
    if "then_do" in changes:
        out["then_do"] = _clean(changes["then_do"], 120)
    if "due" in changes:
        out["due"] = date.fromisoformat(str(changes["due"])[:10]).isoformat() if changes["due"] else None
        out["due_told"] = None
    if out:
        _set(root, rid, **out)
    return get(root, rid)


# ---- 给 AI 看、AI 说发生了 ----------------------------------------------------------------------------------

def for_ai(root):
    """What is still being waited for, in the words the extracting AI reads (reminders.json)."""
    out = []
    for r in listing(root, ("open",)):
        x = {"id": r["id"], "等什么": r["wait_for"]}
        if r["then_do"]:
            x["然后"] = r["then_do"]
        if r["person"]:
            x["跟谁有关"] = r["person"]
        if r["kind"] == "watch":
            x["类型"] = "盯着（只看跟这个人有关的消息）"
        out.append(x)
    return out


def evidence_key(evidence):
    return sha1(f"{evidence.get('message_id', '')}|{_clean(evidence.get('quote'), 400)}".encode()).hexdigest()[:16]


def hit(root, rid, evidence):
    """The condition came, with checked words. Says so once (list + the item); False when it was not open, or the
    owner already said this same evidence does not count."""
    r = get(root, rid)
    if not r or r["status"] != "open":
        return False
    key = evidence_key(evidence)
    if key in r["rejected"]:
        return False
    ev = {"message_id": str(evidence.get("message_id") or ""), "quote": _clean(evidence.get("quote"), 300),
          "where": _clean(evidence.get("where"), 40), "at": _clean(evidence.get("at"), 16), "key": key}
    _set(root, rid, status="hit", hit=ev)
    r = get(root, rid)
    text = notice_text(r)
    from . import inbox
    inbox.add(root, f"reminder-hit:{rid}:{key}", text, kind="waited")
    if r["record_id"]:
        from . import thread
        thread.add(root, r["record_id"], "ai", "say", text, dedupe=f"reminder-hit:{rid}:{key}")
    return True   # the item's own conversation with 小清 picks it up from here (xiaobo_chat.messages → notes_for)


def notes_for(root, record_id):
    """What came for this item, for its conversation with 小清: [(key, text)], each said once there."""
    out = []
    for r in listing(root, ("hit", "done", "open")):
        if r["record_id"] == str(record_id) and r["hit"]:
            out.append((f"reminder:{r['id']}:{r['hit']['key']}", notice_text(r)))
    return out


def unpark(config, client, state, r):
    """The condition an item was parked on came: the item is not stuck any more (back to 待办)."""
    if not r or r.get("source") != "item" or not r.get("n"):
        return
    from . import reply
    from .models import MatrixError
    try:
        reply.handle(config, client, state, f"{r['n']} 继续", source="ai", message_ref=f"reminder:{r['id']}")
    except MatrixError as exc:
        from . import activity
        activity.swallowed(client.root, "reminders.unpark", exc)


def notice_text(r):
    ev = r.get("hit") or {}
    where = "，".join(x for x in (ev.get("where"), _short_at(ev.get("at"))) if x)
    head = f"{r['wait_for']}（{where}）" if where else r["wait_for"]
    then = r["then_do"] or (f"可以接着办 #{r['n']} 了" if r.get("n") else "可以接着办了")
    return head + ("→ " if head.endswith("）") else " → ") + then + (f"\n原话：{ev['quote']}" if ev.get("quote") else "")


def _short_at(at):
    at = str(at or "")
    m = re.match(r"\d{4}-(\d{2}-\d{2})[ T](\d{2}:\d{2})", at)
    return f"{m.group(1)} {m.group(2)}" if m else at[:11]


def act(root, rid, op, n=None):
    """已告知 done（盯着的继续盯）/ 还没好 notyet（这条证据作废，接着等）/ 不等了 cancel / 这是我的事 mine（变成本人的事项，
    不再等）/ 已经在 #n 里 merge（写进那件事的对话，不再等）."""
    r = get(root, rid)
    if not r:
        raise ValueError("没有这条提醒")
    if op == "done":
        if r["kind"] == "watch":
            _set(root, rid, status="open", hit=None, rejected=sorted(set(r["rejected"]) | ({r["hit"]["key"]} if r["hit"] else set())))
        else:
            _set(root, rid, status="done")
    elif op == "notyet":
        if r["status"] != "hit":
            raise ValueError("这条还没触发")
        _set(root, rid, status="open", hit=None, rejected=sorted(set(r["rejected"]) | {r["hit"]["key"]}))
        if r["record_id"]:
            from . import thread
            thread.add(root, r["record_id"], "me", "note", f"还没好：{r['wait_for']}，接着等")   # the owner's record, not words to the AI
    elif op == "cancel":
        _set(root, rid, status="cancelled")
    elif op == "mine":
        from . import manual
        from .config import load
        from .responsibility import aliases
        try:   # 「麦鹏辉想好方案」 as the owner's own item reads 「想好方案」
            cfg = load(Path(root) / "config.yaml")
            names = sorted(aliases(cfg.owner_name, cfg.owner_aliases), key=len, reverse=True) if cfg.owner_name else []
        except Exception:
            names = []
        title = re.sub("^(?:" + "|".join(map(re.escape, names)) + ")", "", r["wait_for"]).strip() if names else r["wait_for"]
        made = manual.add(root, title or r["wait_for"], "我", "", "\n".join(x for x in (
            f"原来记成在等：{r['wait_for']}" + (f" → {r['then_do']}" if r["then_do"] else ""),
            f"原话：{r['quote']}" if r["quote"] else "", r["source"]) if x))
        _set(root, rid, status="mine", n=(made or {}).get("n"))
    elif op == "merge":
        from . import itemstore, thread
        target = next((x for x in itemstore.rows(root) if str(x.get("编号")) == str(n)), None)
        status = (target or {}).get("状态")
        if not target or (status[0] if isinstance(status, list) and status else status) == "取消":
            raise ValueError(f"找不到 #{n}，或它已经取消了")
        thread.add(root, target["record_id"], "system", "say", "\n".join(x for x in (
            f"「在等的事」并进这件事：等「{r['wait_for']}」" + (f" → {r['then_do']}" if r["then_do"] else ""),
            f"原话：{r['quote']}" if r["quote"] else "") if x))
        _set(root, rid, status="merged", n=int(n))
    else:
        raise ValueError("不认识的操作")
    return get(root, rid)


def check_quote(quote, *texts):
    """The quote as it stands in one of the texts (a little looser on spacing and punctuation), or None."""
    quote = str(quote or "").strip()
    if len(quote) < 2:
        return None
    pool = "\n".join(str(t or "") for t in texts)
    if quote in pool:
        return quote
    parts = [re.escape(c) for c in re.sub(r"[\s，。,.!！?？、：:；;\"'“”‘’]", "", quote)]
    if len(parts) < 2:
        return None
    found = re.search(r"[\s，。,.!！?？、：:；;\"'“”‘’]*".join(parts), pool)
    return found.group(0) if found else None


# ---- 到期、「卡住」、会议 --------------------------------------------------------------------------------------

def due_check(root, today=None):
    """A reminder whose date passed with nothing happening: asked once whether to chase it."""
    today = today or datetime.now(TZ).date()
    told = []
    from . import inbox
    for r in listing(root, ("open",)):
        if not r["due"] or r["due_told"] or date.fromisoformat(r["due"]) > today:
            continue
        days = max(1, (today - date.fromisoformat(r["created"][:10])).days)
        chase = f"要不要催一下{r['person']}？" if r["person"] else "要不要催一下？"
        inbox.add(root, f"reminder-due:{r['id']}", f"等了 {days} 天，{r['wait_for']}还没结果，{chase}", kind="waited")
        if r["record_id"]:
            from . import thread
            thread.add(root, r["record_id"], "ai", "say", f"等了 {days} 天，{r['wait_for']}还没结果。", dedupe=f"reminder-due:{r['id']}")
        _set(root, r["id"], due_told=_now())
        told.append(r["id"])
    return told


def _one(v):
    return (v[0] if v else "") if isinstance(v, list) else (v or "")


def sync_items(root, rows):
    """An item the owner parked (卡住 + what it waits for) has its reminder; one no longer parked ends it."""
    by_rid = {r.get("record_id"): r for r in rows if r.get("record_id")}
    made = 0
    for r in rows:
        if _one(r.get("状态")) != "卡住" or r.get("进度") != PARKED or not str(r.get("卡点") or "").strip():
            continue
        why = str(r["卡点"]).strip()
        n = str(r.get("编号") or "").strip()
        ref = f"{r['record_id']}:{sha1(why.encode()).hexdigest()[:8]}"
        before = get_by_ref(root, "item", ref)
        add(root, why, f"接着办 #{n}" if n.isdigit() else "接着办这件事", record_id=r["record_id"], n=n,
            source="item", source_ref=ref)
        made += 0 if before else 1
    for x in listing(root, ("open",)):
        if x["source"] != "item":
            continue
        row = by_rid.get(x["record_id"])
        if row is None or _one(row.get("状态")) != "卡住" or not x["source_ref"].endswith(
                sha1(str(row.get("卡点") or "").strip().encode()).hexdigest()[:8]):
            _set(root, x["id"], status="done")   # not parked any more, or parked for something else now
    return made


def get_by_ref(root, source, ref):
    db = _db(root)
    try:
        r = db.execute(f"SELECT {','.join(KEYS)} FROM reminders WHERE source=? AND source_ref=?", (source, ref)).fetchone()
    finally:
        db.close()
    return _row(r) if r else None


def migrate_meetings(root, then=None, who=None):
    """会议里「等条件再定」的：每条变成一条提醒，原来的记忆标成 moved（不再按旧办法另外提醒）。
    `then` gives what to do afterwards, and `who` whom (or what) it waits on, by the waiting item's text (a meeting just
    published)."""
    from . import memory
    moved = []
    for m in memory.moments(root, kind="waiting", limit=2000):
        if m["status"] not in {"open", "alerted"}:
            continue
        after = (then or {}).get(m["text"]) or (f"再定：{m['text']}" if m.get("wait_for") else "")
        rid = add(root, m.get("wait_for") or m["text"], after, person=str((who or {}).get(m["text"]) or ""),
                  due=m.get("due") if re.match(r"\d{4}-\d{2}-\d{2}", str(m.get("due") or "")) else None,
                  source="meeting", source_ref=f"moment:{m['id']}", quote=m.get("quote") or "")
        if m["status"] == "alerted":
            _set(root, rid, due_told=_now())
        memory.set_status(root, m["id"], "moved")
        moved.append(rid)
    return moved


# ---- 页面 ---------------------------------------------------------------------------------------------------

def view(root, rows=(), today=None):
    """{"open": [...], "hit": [...]} for the page; hit ones first, newest first. Nothing secret, no network."""
    today = today or datetime.now(TZ).date()
    try:
        sync_items(root, list(rows))
        migrate_meetings(root)
    except Exception as exc:   # the page still shows what is already here
        from . import activity
        activity.swallowed(root, "reminders.view", exc)
    titles = {r.get("record_id"): (str(r.get("编号") or ""), r.get("标题") or "") for r in rows}
    out = []
    for r in listing(root):
        n, title = titles.get(r["record_id"], (str(r["n"] or ""), ""))
        since = date.fromisoformat(r["created"][:10])
        out.append({"id": r["id"], "kind": r["kind"], "wait_for": r["wait_for"], "then_do": r["then_do"], "person": r["person"],
                    "n": int(n) if n.isdigit() else None, "title": title, "due": r["due"],
                    "late": bool(r["due"] and date.fromisoformat(r["due"]) < today), "days": (today - since).days,
                    "source": SOURCE_LABEL.get(r["source"], r["source"]), "quote": r["quote"], "status": r["status"],
                    "hit": {k: v for k, v in (r["hit"] or {}).items() if k != "key"} or None})
    out.sort(key=lambda x: (x["status"] != "hit", -x["id"]))
    return out

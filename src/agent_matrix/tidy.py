"""整理记忆：once a day the AI that drives 小清 reads the whole memory and proposes changes (Letta's sleep-time tidying;
Zep's newer fact replaces the older one). Most changes are made at once and can be undone (最近记下的 → 撤销): putting
an item in a project (a guess on the item, the owner says 对 or moves it), an old decision replaced by a newer one, a
small fact added to 关于你, a lesson added to the 经验库. Only a change that rewrites, removes or moves what is already
written waits for the owner's 用 — the owner wrote or approved that text.

    due(root)              is there anything new since the last tidy, and has a day passed? (cheap, no model)
    prepare(root, folder)  the files the AI reads: rules with their record, 30 days of moments, projects and versions,
                           关于你, recent verdicts, items not yet in a project or version
    save(root, proposals)  make the quiet ones (with what undoing needs), keep a rewrite waiting for the owner
    pending / use / drop   what waits; 用 applies it with the existing memory functions, 不要 changes nothing

Kept in state/xinxiang.db (memory_updates). Each proposal: its type, what it says, why, and its state (待定/已用/不要).
"""
from datetime import datetime, timedelta
import json
import re

from . import db as database
from .timeutil import TZ

EVERY_HOURS = 24
DAYS = 30
MAX_CHANGES = 30
MAX_PROFILE = 2
LABEL = {"memory": "经验库", "stale_moment": "经历过时", "place_item": "归类事项",
         "version_status": "版本状态", "profile": "关于你", "spec": "我的交付物", "template": "记忆模板"}
STATE = {"pending": "待定", "used": "已用", "dropped": "不要", "superseded": "已有更新", "undone": "已撤销"}


def _db(root):
    return database.open(root, "xinxiang")


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def _rows(root):
    from .snapshot import _snapshot
    return [r for r in _snapshot(root).get("rows") or [] if r.get("编号")]


def _max_n(rows):
    return max((int(r["编号"]) for r in rows if str(r.get("编号")).isdigit()), default=0)


# ---- when ---------------------------------------------------------------------------------------------------

def _new_records(root, db, since):
    from .thread import setting
    cursor = setting(root, "tidy_cursor", {})
    result = {}
    for table, field in (("outcomes", "at"), ("moments", "created")):
        if cursor.get("at") == since and table in cursor:
            clause, value = "id>?", cursor[table]
        else:
            clause, value = field + ">?", since
        result[table] = [r[0] for r in db.execute("SELECT id FROM " + table + " WHERE " + clause + " ORDER BY id", (value,))]
    return result


def due(root, now=None):
    """None, or what is new since the last tidy. At most once a day, and only when there is something new."""
    from .thread import setting
    now = now or datetime.now(TZ)
    tried = setting(root, "tidy_tried_at", "")
    if tried and now - datetime.fromisoformat(tried) < timedelta(hours=EVERY_HOURS):
        return None
    since = setting(root, "tidied_at", "")
    db = _db(root)
    try:
        new = _new_records(root, db, since)
        verdicts, moments = len(new["outcomes"]), len(new["moments"])
    finally:
        db.close()
    items = max(0, _max_n(_rows(root)) - int(setting(root, "tidy_max_n", 0) or 0))
    if not (verdicts or moments or items):
        return None
    return {"verdicts": verdicts, "moments": moments, "items": items}


def tried(root):
    from .thread import set_setting
    set_setting(root, "tidy_tried_at", _now())


def done(root, cursor=None):
    from .thread import set_setting
    if cursor:
        set_setting(root, "tidy_cursor", cursor)
        set_setting(root, "tidied_at", cursor["at"])
        set_setting(root, "tidy_max_n", cursor["max_n"])
    else:  # a job prepared by a previous version
        set_setting(root, "tidied_at", _now())
        set_setting(root, "tidy_max_n", _max_n(_rows(root)))


# ---- what the AI reads ------------------------------------------------------------------------------------------

def prepare(root, folder):
    from . import memory, projects, versions
    from .thread import setting
    rows = _rows(root)
    last_n = setting(root, "tidy_max_n", 0) or 0
    db = _db(root)
    try:
        db.execute("BEGIN")
        cursor = {"at": _now(), "max_n": _max_n(rows)}
        new = _new_records(root, db, setting(root, "tidied_at", ""))
        for table in ("outcomes", "moments"):
            cursor[table] = db.execute("SELECT coalesce(max(id),0) FROM " + table).fetchone()[0]
    finally:
        db.close()
    since = (datetime.now(TZ) - timedelta(days=DAYS)).isoformat(timespec="seconds")
    write = lambda name, data: (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    from . import library
    library.snapshot(root, folder)
    write("moments.json", [{"id": m["id"], "kind": memory.KIND_LABEL.get(m["kind"], m["kind"]), "text": m["text"],
                            "meeting": m["source_title"], "at": str(m["at"])[:16], "status": m["status"],
                            **({"wait_for": m["wait_for"]} if m.get("wait_for") else {})}
                           for m in memory.moments(root, limit=400) if str(m["at"]) >= since[:10] and m["status"] != "stale"])
    n_of = {r["record_id"]: r.get("编号") for r in rows}
    write("versions.json", {"projects": [p["name"] for p in projects.all(root)],
                            "versions": [{"project": v["project"], "version": v["name"], "status": v["status_label"], "period": v["period"],
                                          "note": v["note"], "items": [n_of[x["rid"]] for x in v["items"] if x["rid"] in n_of],
                                          "expected": [{k: e[k] for k in ("title", "why", "status")} for e in v["expected"] if e["status"] == "open"]}
                                         for v in versions.all(root)]})
    (folder / "profile.md").write_text(memory.profile(root)["text"] or "（还没有）", encoding="utf-8")
    by_rid = {r["record_id"]: r for r in rows}
    write("outcomes.json", [{**{k: v for k, v in o.items() if k != "record_id"}, "n": (by_rid.get(o["record_id"]) or {}).get("编号"),
                             "item": str((by_rid.get(o["record_id"]) or {}).get("标题") or "")} for o in memory.outcomes(root, since=since)][-80:])
    names = {p["id"]: p["name"] for p in projects.all(root)}
    chosen = projects.chosen(root)
    one = lambda v: (v[0] if isinstance(v, list) and v else v) or ""
    write("unplaced.json", [{"n": r["编号"], "title": r.get("标题"), "status": one(r.get("状态")), "project": names.get(chosen.get(r["record_id"]), "")}
                            for r in rows if not versions.of(root, r["record_id"]) and one(r.get("状态")) != "取消"][-200:])
    evidence = [f"moment:{i}" for i in new["moments"]] + [f"outcome:{i}" for i in new["outcomes"]]
    evidence += [f"item:{r['编号']}" for r in rows if str(r["编号"]).isdigit() and int(r["编号"]) > last_n]
    write("new-evidence.json", evidence)
    return {"cursor": cursor, "profile_evidence": evidence}


# ---- checking tidy.json ------------------------------------------------------------------------------------------

def _clean(text, n):
    return " ".join(str(text or "").split())[:n]


def _profile_change(text, old, new):
    """Return the edited text, or the original for an already-known fact."""
    compact = lambda value: " ".join(value.split()).rstrip("。.")
    if not new or len(new) > 2000:
        raise ValueError("new 应是一处完整的改动，最多 2000 字")
    if compact(old) == compact(new) or (not old and compact(new) in compact(text)):
        return text
    if old and text.count(old) != 1:
        raise ValueError("原句对不上或出现多次，请选能唯一定位的一处原文")
    headings = re.findall(r"^#{1,6} +.+$", new, re.M)
    if len(headings) > 1 or len(re.findall(r"^#{1,6} +.+$", old, re.M)) > 1:
        raise ValueError("每处更新只能改一个小节")
    if not old and text and not headings:
        raise ValueError("请摘录要补充的原文，或给全新的小节写标题")
    if not old and headings and headings[0] in text.splitlines():
        raise ValueError("已有同名小节，请在原段落补充")
    edited = text.replace(old, new, 1) if old else (text + "\n\n" + new).strip()
    from .memory import PROFILE_MAX
    if len(edited.strip()) > PROFILE_MAX:
        raise ValueError("修改后超出「关于你」的长度，请缩小这处改动")
    return edited


def check(root, plan, rows=None, *, profile_evidence=None):
    """(proposals, problems): each proposal is (type, content, why, data); problems say what to fix, one line each."""
    from . import memory, versions
    if not isinstance(plan, dict) or not isinstance(plan.get("changes"), list):
        return [], ["tidy.json 要写成 {\"changes\": [...]}"]
    kinds = {c["type"] for c in plan["changes"] if isinstance(c, dict) and isinstance(c.get("type"), str)}
    if rows is None:
        rows = _rows(root) if "place_item" in kinds else []
    moments = {m["id"]: m for m in memory.moments(root, limit=2000)} if "stale_moment" in kinds else {}
    rid_of = {str(r.get("编号")): r["record_id"] for r in rows}
    title_of = {str(r.get("编号")): str(r.get("标题") or "") for r in rows}
    have = {(v["project"], v["name"]): v for v in versions.all(root)} if "version_status" in kinds else {}
    profile = memory.profile(root)["text"].strip() if "profile" in kinds else ""
    out, problems, profiles = [], [], 0
    for i, c in enumerate(plan["changes"][:MAX_CHANGES], 1):
        kind = (c or {}).get("type") if isinstance(c, dict) else None
        why = _clean((c or {}).get("why") if isinstance(c, dict) else "", 200)
        bad = lambda text: problems.append(f"第 {i} 条（{kind or '?'}）：{text}")
        if not isinstance(kind, str) or kind not in LABEL:
            bad("type 只能是 " + " / ".join(LABEL)); continue
        if not why:
            bad("要写一句 why（理由）"); continue
        if kind == "memory":
            from . import library
            try:
                _, summary, data = library.check_draft(root, {k: v for k, v in c.items() if k != "type"})
            except ValueError as exc:
                bad(str(exc)); continue
            out.append((kind, summary, why, data))
        elif kind == "stale_moment":
            m, newer = moments.get(c.get("id")), moments.get(c.get("by"))
            if not m or m["status"] == "stale":
                bad("id 要是 moments.json 里的经历"); continue
            out.append((kind, f"「{m['text']}」（{m['source_title']} {str(m['at'])[5:10]}）已经不算数"
                        + (f"，新的是「{newer['text']}」" if newer else ""), why, {"id": m["id"], "by": newer["id"] if newer else None}))
        elif kind == "place_item":
            n, project, version = str(c.get("n") or ""), _clean(c.get("project"), 20), _clean(c.get("version"), 40)
            if n not in rid_of or not project:
                bad("n 要是 unplaced.json 里的编号，project 写项目名"); continue
            out.append((kind, f"#{n} {title_of[n]} → {project}" + (f" · {version}" if version else ""), why,
                        {"n": int(n), "rid": rid_of[n], "project": project, "version": version}))
        elif kind == "version_status":
            key, status = (_clean(c.get("project"), 20), _clean(c.get("version"), 40)), str(c.get("status") or "")
            if key not in have or status not in (*versions.STATUS.values(), *versions.STATUS):
                bad("project + version 要是 versions.json 里有的，status 只用 当前 / 下一版 / 规划中 / 已完成"); continue
            new = versions.status_of(status)
            if new == have[key]["status"]:
                bad("状态没变，不用写"); continue
            out.append((kind, f"{key[0]} · {key[1]}：{have[key]['status_label']} → {versions.STATUS[new]}", why,
                        {"project": key[0], "version": key[1], "status": new}))
        else:
            old, new = str(c.get("old") or "").strip(), str(c.get("new") or "").strip()
            try:
                if _profile_change(profile, old, new) == profile:
                    continue
            except ValueError as exc:
                bad(str(exc)); continue
            if profile_evidence is not None and c.get("evidence") not in profile_evidence:
                bad("关于你的变化要引用 new-evidence.json 里的本轮依据"); continue
            if profiles >= MAX_PROFILE:
                bad("每轮最多两处局部更新"); continue
            profiles += 1
            out.append((kind, new, why, {"old": old, "new": new}))
    return out, problems


# ---- the list the owner decides on --------------------------------------------------------------------------------

def _spot(d):
    """Where a 经验库 draft lands: the entry plus the paragraph it changes (old_text) or the first heading it adds."""
    heading = next((l.strip() for l in str(d.get("body") or "").splitlines() if l.startswith("## ")), "")
    return d.get("name"), (d.get("old_text") or "").strip() or heading


def _same_spot(db, d):
    """Item work and feedback learning often draft the same lesson in different words: one waiting per spot is enough."""
    spot = _spot(d)
    return spot[1] and any(_spot(json.loads(x)) == spot for (x,) in
                           db.execute("SELECT data FROM memory_updates WHERE kind='memory' AND status='pending'"))


def asks(kind, data):
    """Nothing in the memory waits for the owner any more: the AI decides, every change can be undone, and what the
    owner writes by hand is never overwritten (undo checks the file is as the AI left it)."""
    return False


def save(root, proposals, job=""):
    """Make the quiet ones now (with what is needed to undo them); keep the ones that ask as 待定. The same one
    already waiting or made is not added twice. Returns how many are new."""
    quiet = [(k, c, w, d) for k, c, w, d in proposals if not asks(k, d)]
    added = _save(root, [p for p in proposals if asks(p[0], p[3])], job)
    for kind, content, why, data in quiet:
        if _seen(root, kind, data):
            continue
        undo, problem = _apply_quiet(root, kind, data)
        _record(root, job, kind, content, why, {**data, **({"_undo": undo} if undo else {}), "_auto": True},
                "dropped" if problem else "used")
        added += 0 if problem else 1
    return added


def _seen(root, kind, data):
    db = _db(root)
    try:
        return bool(db.execute("SELECT 1 FROM memory_updates WHERE kind=? AND json_extract(data,'$._key')=?",
                               (kind, _key(data))).fetchone())
    finally:
        db.close()


def _key(data):
    return json.dumps({k: v for k, v in data.items() if not k.startswith("_")}, ensure_ascii=False, sort_keys=True)


def _record(root, job, kind, content, why, data, status):
    db = _db(root)
    try:
        with db:
            db.execute("INSERT INTO memory_updates (job, kind, content, why, data, status, created, decided) VALUES (?,?,?,?,?,?,?,?)",
                       (job, kind, content[:2000], why, json.dumps({**data, "_key": _key(data)}, ensure_ascii=False, sort_keys=True),
                        status, _now(), _now()))
    finally:
        db.close()


def _apply_quiet(root, kind, d):
    """Make one quiet change. Returns (what undoing it needs, problem in plain words or "")."""
    from . import library, memory, projects, versions
    try:
        if kind == "stale_moment":
            before = next((m["status"] for m in memory.moments(root) if m["id"] == int(d["id"])), None)
            if before is None:
                return None, "这段经历已经不在了"
            memory.set_status(root, d["id"], "stale")
            return {"status": before}, ""
        if kind == "place_item":
            known = projects.find(root, d["project"])
            if d.get("version") and known:
                have = next((v for v in versions.all(root) if v["project"] == known["name"] and v["name"] == d["version"]), None)
                if have:
                    versions.place(root, d["rid"], have["id"], by=versions.AI)
                    return None, ""
            if known:
                projects.ai_pick(root, d["rid"], known["id"])
                return None, ""
            return None, "没有这个项目"   # a new project is the owner's to make
        if kind == "version_status":
            have = next((v for v in versions.all(root) if v["project"] == d["project"] and v["name"] == d["version"]), None)
            if not have:
                return None, "这个版本已经不在了"
            versions.upsert(root, d["project"], d["version"], d["status"])
            return {"status": have.get("status")}, ""
        if kind == "profile":
            before = memory.profile(root)["text"].strip()
            earlier = _earlier_profile(root, d.get("old"))
            if earlier and earlier in before:   # the same spot changed again: the newer fact replaces the AI's earlier one
                after = before.replace(earlier, d["new"].strip(), 1)
            else:
                after = _profile_change(before, d["old"], d["new"])
            if after != before:
                memory.set_profile(root, after, expected=before)
            return {"before": before, "after": after}, ""
        if kind == "memory":
            read = lambda name: (library.folder(root) / f"{name}.md").read_text(encoding="utf-8") if library.get(root, name) else None
            before, to_before = read(d["name"]), read(d["to"]) if d.get("mode") == "move" else None
            problem = library.apply_draft(root, d)
            if problem:
                return None, problem
            undo = {"before": before, "after": read(d["name"])}
            if d.get("mode") == "move":
                undo.update(to=d["to"], to_before=to_before, to_after=read(d["to"]))
            return undo, ""
    except (ValueError, KeyError, OSError) as exc:
        return None, str(exc)
    return None, "不认识这种改动"


def _earlier_profile(root, anchor):
    """What the AI last wrote at this spot of 关于你 by itself (not undone), or None."""
    if not anchor:
        return None
    db = _db(root)
    try:
        row = db.execute("SELECT json_extract(data,'$.new') FROM memory_updates WHERE kind='profile' AND status='used' "
                         "AND json_extract(data,'$._auto') AND json_extract(data,'$.old')=? ORDER BY id DESC LIMIT 1", (anchor,)).fetchone()
    finally:
        db.close()
    return str(row[0]).strip() if row and row[0] else None


def undo(root, uid, *, template=None):
    """The owner said 撤销 on something the AI changed by itself. Returns a problem in plain words, or "".
    template(kind, v): takes back one version of a memory template (habits.undo; passed in, it is a layer up)."""
    from . import library, memory, versions
    db = _db(root)
    try:
        row = db.execute("SELECT kind, data, status FROM memory_updates WHERE id=?", (int(uid),)).fetchone()
    finally:
        db.close()
    if not row or row[2] != "used":
        return "这条已经撤销过了，或者不是 AI 自己改的"
    kind, d = row[0], json.loads(row[1])
    u = d.get("_undo") or {}
    if not d.get("_auto"):
        return "这条是你点了「用」的，要改请直接编辑"
    try:
        if kind == "stale_moment":
            memory.set_status(root, d["id"], u.get("status") or "active")
        elif kind == "version_status":
            versions.upsert(root, d["project"], d["version"], u.get("status"))
        elif kind == "profile":
            memory.set_profile(root, u["before"], expected=u["after"].strip())
        elif kind == "memory":
            files = [(d["name"], u.get("before"), u.get("after"))] + ([(u["to"], u.get("to_before"), u.get("to_after"))] if u.get("to") else [])
            for name, _, after in files:
                path = library.folder(root) / f"{name}.md"
                now = path.read_text(encoding="utf-8") if path.is_file() else None
                if now != after:
                    return f"「{name}」后来又改过了，请直接在经验库里改"
            for name, before, _ in files:
                path = library.folder(root) / f"{name}.md"
                if before is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(before, encoding="utf-8")
        elif kind == "template":   # one version of a memory template the nightly round made (improve.adopt)
            if not template or template(d["kind"], int(d["v"])) is None:
                return f"「{d['kind']}」的这次修改已经撤销过了，或者后来又改过了"
        elif kind == "spec":
            from pathlib import Path
            path = Path(root) / "state" / "specs" / f"{d['kind']}.md"   # (specs.folder; specs writes here through record_spec)
            now = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
            if now != (u.get("after") or "").strip():
                return f"「{d['kind']}」后来又改过了，请直接在「我的交付物」里改"
            if u.get("before"):
                path.write_text(u["before"].strip() + "\n", encoding="utf-8")
            else:
                path.unlink(missing_ok=True)
        else:
            return "这条不能撤销"
    except (ValueError, KeyError, OSError) as exc:
        return str(exc) or "撤销没成功"
    _mark(root, uid, "undone", only="used")
    return ""


def record_profile(root, job, summary, why, before, after):
    """关于你 written by the AI as a whole (the first time it gets to know the owner): shown in 最近 AI 记下的, undoable."""
    _record(root, job, "profile", summary, why, {"old": "", "new": "", "_undo": {"before": before or "", "after": after}, "_auto": True}, "used")


def record_template(root, kind, v, said, why):
    """A sentence of a memory template the nightly round changed by itself (improve.py): in 近期自动记录 and in the
    next morning's summary, undone through the template's own versions (undo's `template`)."""
    _record(root, "improve", "template", said, why, {"kind": kind, "v": int(v), "_auto": True}, "used")


def record_spec(root, kind, summary, why, before, after):
    """A kind's spec the AI wrote (formed, revised, or found in the history): shown in 最近 AI 记下的, undoable."""
    _record(root, "spec", "spec", summary, why, {"kind": kind, "_undo": {"before": before or "", "after": after}, "_auto": True}, "used")


def recent(root, days=7, limit=30):
    """What the AI changed by itself lately, newest first (items placed in projects show on the items instead)."""
    since = (datetime.now(TZ) - timedelta(days=days)).isoformat(timespec="seconds")
    db = _db(root)
    try:
        # only the memory: 经验库 and 关于你. Placing items, versions and old decisions are facts kept in order quietly
        rows = db.execute("SELECT id, kind, content, why, data, status, decided FROM memory_updates WHERE decided>=? "
                          "AND status IN ('used','undone') AND kind IN ('memory','profile','spec','template') ORDER BY id DESC LIMIT ?", (since, limit * 2)).fetchall()
    finally:
        db.close()
    old_why = {"AI 学的规矩，你还没确认过": "AI 从你以前的评审和反馈里学的"}   # written when every change waited for 用
    out = [{"id": i, "type": k, "label": LABEL.get(k, k), "content": c, "why": old_why.get(w or "", w or ""), "status": s,
            "state": "已撤销" if s == "undone" else "已记下", "at": str(at)[5:16].replace("T", " ")}
           for i, k, c, w, d, s, at in rows if json.loads(d).get("_auto")]
    return out[:limit]


def quiet_once(root):
    """Once, for proposals made before most changes became quiet: make the quiet ones still waiting, keep the ones
    that ask. Items already placed by the owner close as before."""
    from .thread import set_setting, setting
    if setting(root, "memory:quiet-v2", False):   # v2: rewrites no longer wait either
        return
    for u in updates(root):
        if asks(u["type"], u["data"]):
            continue
        undo_data, problem = _apply_quiet(root, u["type"], u["data"])
        db = _db(root)
        try:
            with db:
                db.execute("UPDATE memory_updates SET status=?, decided=?, data=? WHERE id=? AND status='pending'",
                           ("dropped" if problem else "used", _now(),
                            json.dumps({**u["data"], **({"_undo": undo_data} if undo_data else {}), "_auto": True,
                                        "_key": _key(u["data"])}, ensure_ascii=False, sort_keys=True), u["id"]))
        finally:
            db.close()
    _drop_progress(root)
    set_setting(root, "memory:quiet-v2", True)


PROGRESS = re.compile(r"^##\s*(正在推进|近期进展|最近进展|近\s*30\s*天|最近在做)")


def _drop_progress(root):
    """Once: 关于你 keeps who the owner is, not what they did lately (the items know that). A section of recent progress
    the first scan wrote comes out, recorded like any other change so the owner can undo it."""
    from . import memory
    before = memory.profile(root)["text"].strip()
    if not before:
        return
    parts = re.split(r"(?m)^(?=## )", before)
    kept = [p for p in parts if not PROGRESS.match(p.strip())]
    if len(kept) == len(parts):
        return
    after = re.sub(r"\n{3,}", "\n\n", "".join(kept)).strip()
    try:
        memory.set_profile(root, after, expected=before)
    except ValueError:
        return
    gone = "、".join(p.strip().splitlines()[0][3:].strip() for p in parts if PROGRESS.match(p.strip()))
    _record(root, "cleanup", "profile", f"关于你去掉「{gone}」：最近做了什么是事项里的事实，不算对你的认识", "事项里已经有这些进展",
            {"old": "", "new": "", "_undo": {"before": before, "after": after}, "_auto": True}, "used")


def _save(root, proposals, job=""):
    """Keep proposals as 待定; the same one already waiting is not added twice. Returns how many are new."""
    db = _db(root)
    added = 0
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            for kind, content, why, data in proposals:
                anchor = data.get("old")
                data = json.dumps(data, ensure_ascii=False, sort_keys=True)
                if kind == "profile":
                    if db.execute("SELECT 1 FROM memory_updates WHERE kind='profile' AND data=? "
                                  "AND status IN ('pending','dropped')", (data,)).fetchone():
                        continue
                    if anchor:
                        db.execute("UPDATE memory_updates SET status='superseded',decided=? WHERE kind='profile' "
                                   "AND status='pending' AND json_extract(data,'$.old')=?", (_now(), anchor))
                if db.execute("SELECT 1 FROM memory_updates WHERE kind=? AND data=? AND status='pending'", (kind, data)).fetchone():
                    continue
                if kind == "memory" and _same_spot(db, json.loads(data)):
                    continue
                db.execute("INSERT INTO memory_updates (job, kind, content, why, data, status, created) VALUES (?,?,?,?,?,'pending',?)",
                           (job, kind, content[:2000], why, data, _now()))
                added += 1
    finally:
        db.close()
    return added


def _settled(root, rows):
    """A proposal to place an item that has been placed since (by the owner, or by 整理项目和版本) asks for nothing
    any more: it is closed quietly instead of waiting for a click."""
    from . import projects
    placed = projects.chosen(root)
    done = [i for i, k, c, w, d, s, at in rows if s == "pending" and k == "place_item" and json.loads(d).get("rid") in placed]
    for uid in done:
        _mark(root, uid, "dropped")
    return [r for r in rows if r[0] not in set(done)]


def updates(root, status="pending"):
    db = _db(root)
    try:
        q = "SELECT id, kind, content, why, data, status, created FROM memory_updates" + (" WHERE status=?" if status else "") + " ORDER BY id"
        rows = db.execute(q, (status,) if status else ()).fetchall()
    finally:
        db.close()
    rows = _settled(root, rows)
    return [{"id": i, "type": k, "label": LABEL.get(k, k), "content": c, "why": w or "", "data": json.loads(d), "status": s,
             "state": STATE.get(s, s), "created": str(at)[5:16].replace("T", " ")} for i, k, c, w, d, s, at in rows]


def _mark(root, uid, status, only="pending"):
    db = _db(root)
    try:
        with db:
            db.execute("UPDATE memory_updates SET status=?, decided=? WHERE id=? AND status=?", (status, _now(), int(uid), only))
    finally:
        db.close()


def _apply(root, kind, d):
    """Make the change with the memory's own functions. Returns a problem in plain words, or ""."""
    from . import memory, projects, versions
    if kind == "memory":
        from . import library
        problem = library.apply_draft(root, d)
        if problem:
            return problem
    elif kind == "stale_moment":
        memory.set_status(root, d["id"], "stale")
    elif kind == "place_item":
        known = projects.find(root, d["project"])   # "示例" when the project is called "示例 App": the same one, not a new one
        name = known["name"] if known else d["project"]
        if d.get("version"):
            have = next((v for v in versions.all(root) if v["project"] == name and v["name"] == d["version"]), None)
            vid = have["id"] if have else versions.upsert(root, name, d["version"])
            versions.place(root, d["rid"], vid, by=versions.OWNER)
        else:
            projects.assign(root, [d["rid"]], known["id"] if known else projects.create(root, name), overwrite=False)
    elif kind == "version_status":
        if not any(v["project"] == d["project"] and v["name"] == d["version"] for v in versions.all(root)):
            return "这个版本已经不在了"
        versions.upsert(root, d["project"], d["version"], d["status"])
    elif kind == "profile":
        text = memory.profile(root)["text"].strip()
        try:
            edited = _profile_change(text, d["old"], d["new"])
            if edited != text:
                memory.set_profile(root, edited, expected=text)
        except ValueError as exc:
            return str(exc)
    return ""


def use(root, ids):
    """The owner said 用: apply each one. Returns (used ids, {id: problem})."""
    waiting = {u["id"]: u for u in updates(root)}
    used, failed = [], {}
    for uid in ids:
        u = waiting.get(int(uid))
        if not u:
            continue
        problem = _apply(root, u["type"], u["data"])
        if problem:
            failed[u["id"]] = problem
            continue
        _mark(root, u["id"], "used")
        used.append(u["id"])
    return used, failed


def drop(root, ids):
    """The owner said 不要: the memory stays as it is."""
    for uid in ids:
        _mark(root, uid, "dropped")

"""Project → version → items: work kept the way the owner's team plans it ("2.3 版本", "11 月迭代").

A version belongs to a project and has a status: 当前 (current), 下一版 (next), 规划中 (planned), 已完成 (done).
Items sit in one version; each version also keeps what is expected to come up in it (预计会遇到的事). The AI that
drives 小清 proposes all of this from the owner's project table and items (drive: kind "organize"); the owner's own
placing always wins over the AI's. Kept on this computer only (state/xinxiang.db).
"""
from contextlib import closing
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re

from . import db as database
from . import projects as project_store
from .timeutil import TZ

from .project_memory import STATUS

ORDER = ["current", "review", "next", "planned", "done"]
OWNER, AI = "本人", "AI"


def _db(root):
    return database.open(root, "xinxiang")


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def status_of(text):
    """"当前" / "current" / "进行中" → current … anything unknown is planned."""
    text = str(text or "").strip().lower()
    for key, label in STATUS.items():
        if text in (key, label):
            return key
    return {"提审中": "review", "审核中": "review", "已结束": "done", "进行中": "current", "开发中": "current", "已上线": "done", "已发布": "done", "完成": "done", "下个版本": "next", "下一个": "next"}.get(text, "planned")


def upsert(root, project, name, status="planned", period="", note="", source=AI):
    """A version of a project (the project is made if it is new). Returns its id."""
    name = " ".join(str(name or "").split())[:40]
    if not name:
        return None
    if status_of(status) in ("current","next") and any(term in str(note) for term in ("目前提审中","目前审核中","已提交审核，等待")):
        status = "review"
    pid = project if isinstance(project, int) else project_store.create(root, project)
    db = _db(root)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            locked = db.execute("SELECT id FROM versions WHERE project_id=? AND owner_edited=1 AND (name=? OR owner_name=?)",
                                (pid, name, name)).fetchone()
            if locked:
                return locked[0]
            db.execute("INSERT INTO versions (project_id, name, status, period, note, source, created) VALUES (?,?,?,?,?,?,?) "
                       "ON CONFLICT(project_id, name) DO UPDATE SET status=excluded.status, "
                       "period=coalesce(nullif(excluded.period,''), period), note=coalesce(nullif(excluded.note,''), note)",
                       (pid, name, status_of(status), str(period or "")[:40], str(note or "")[:200], source, _now()))
            if status_of(status) == "current":   # one current version per project
                db.execute("UPDATE versions SET status='done' WHERE project_id=? AND name<>? AND status='current' AND owner_edited=0", (pid, name))
            return db.execute("SELECT id FROM versions WHERE project_id=? AND name=?", (pid, name)).fetchone()[0]
    finally:
        db.close()


def place(root, record_id, version_id, by=AI):
    """Put an item in a version. What the owner placed is not moved by the AI."""
    db = _db(root)
    try:
        had = db.execute("SELECT by FROM item_versions WHERE record_id=?", (record_id,)).fetchone()
        if had and had[0] == OWNER and by != OWNER:
            return False
        with db:
            if version_id:
                db.execute("INSERT INTO item_versions (record_id, version_id, by, created) VALUES (?,?,?,?) ON CONFLICT(record_id) "
                           "DO UPDATE SET version_id=excluded.version_id, by=excluded.by", (record_id, int(version_id), by, _now()))
                pid = db.execute("SELECT project_id FROM versions WHERE id=?", (int(version_id),)).fetchone()
                if pid and not db.execute("SELECT 1 FROM item_organization WHERE record_id=? AND ownership IS NOT NULL",(record_id,)).fetchone() and (by == OWNER or not db.execute("SELECT 1 FROM item_projects WHERE record_id=?", (record_id,)).fetchone()):
                    db.execute("INSERT INTO item_projects (record_id, project_id, created) VALUES (?,?,?) ON CONFLICT(record_id) "
                               "DO UPDATE SET project_id=excluded.project_id", (record_id, pid[0], _now()))
            else:
                db.execute("DELETE FROM item_versions WHERE record_id=?", (record_id,))
        return True
    finally:
        db.close()


def due_date(text, today=None):
    """"2026-11-25" / "11-25" / "11月25日" → a date (no year: this year, or next year if that is long past). Else None."""
    text = str(text or "").strip()
    today = today or datetime.now(TZ).date()
    try:
        if m := re.match(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.match(r"(\d{1,2})[-/.月](\d{1,2})", text):
            day = date(today.year, int(m[1]), int(m[2]))
            return day.replace(year=today.year + 1) if (today - day).days > 180 else day
    except ValueError:
        return None
    return None


def expect(root, version_id, title, why="", due="", *, ref="", row="", owner=False):
    """One grounded, explicitly assigned action per source row and version, even if the wording changes."""
    if owner is not True or not isinstance(ref, str) or not re.fullmatch(r"https?://[^\s<>]+", ref):
        return False
    title = " ".join(str(title or "").split())[:80]
    row = str(row or "").strip()[:160]
    if not row or not title or not str(why or "").strip() or not version_id:
        return False
    day = due_date(due)
    with closing(_db(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        ver = db.execute("SELECT status FROM versions WHERE id=?", (version_id,)).fetchone()
        if not ver or ver[0] in ("done","review") or day and day < datetime.now(TZ).date():
            return False
        source = ref+"\n"+row
        prior = db.execute("SELECT id,status FROM expected WHERE version_id=? AND source_ref=?", (version_id, source)).fetchone()
        if prior:
            if prior[1] == "open":
                db.execute("UPDATE expected SET why=?,due=coalesce(nullif(?,''),due),created=? WHERE id=?",
                           (str(why)[:500],day.isoformat() if day else "",_now(),prior[0]))
            return False
        if db.execute("UPDATE expected SET status='open',source_ref=?,why=?,due=?,created=? WHERE version_id=? AND title=? "
                      "AND source_ref IS NULL AND status='archived'",
                      (source,str(why)[:500],day.isoformat() if day else "",_now(),version_id,title)).rowcount:
            return True
        return bool(db.execute("INSERT OR IGNORE INTO expected (version_id,title,why,due,created,source_ref) VALUES(?,?,?,?,?,?)",
                               (version_id,title,str(why)[:500],day.isoformat() if day else "",_now(),source)).rowcount)


def expire_expected(root, today=None):
    today = today or datetime.now(TZ).date()
    with closing(_db(root)) as db, db:
        db.execute("UPDATE expected SET status='archived' WHERE status='open' AND "
                   "(source_ref IS NULL OR (due<>'' AND due<?) OR (due='' AND substr(created,1,10)<?) OR version_id IN "
                   "(SELECT v.id FROM versions v JOIN projects p ON p.id=v.project_id WHERE v.status IN ('done','review') OR p.active=0))",
                   (today.isoformat(), (today-timedelta(days=30)).isoformat()))


def suggestions(root):
    today = datetime.now(TZ).date()
    with closing(_db(root)) as db:
        rows = db.execute("SELECT e.id,e.title,e.why,e.source_ref,e.due,p.id,p.name,coalesce(v.owner_name,v.name) "
                          "FROM expected e JOIN versions v ON v.id=e.version_id JOIN projects p ON p.id=v.project_id "
                          "WHERE p.active=1 AND e.source_ref IS NOT NULL AND (e.status='accepting' OR (e.status='open' "
                          "AND v.status NOT IN ('done','review') AND (e.due>=? OR (e.due='' AND substr(e.created,1,10)>=?)))) "
                          "ORDER BY e.id DESC", (today.isoformat(), (today-timedelta(days=30)).isoformat()))
        return [dict(id=i, title=t, why=w, url=ref.split("\n")[0], due=due, project_id=pid, project=p, version=v)
                for i,t,w,ref,due,pid,p,v in rows]


def decide_expected(root, eid, action, create_item):
    from .models import MatrixError
    if action not in ("accept","ignore"):
        raise MatrixError("请选择加为事项或忽略。")
    expire_expected(root)
    with closing(_db(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        entry = db.execute("SELECT status,version_id,title,due,why,source_ref FROM expected WHERE id=?", (eid,)).fetchone()
        if not entry:
            raise MatrixError("找不到这条建议。")
        status,vid,title,due,why,ref = entry
        if (status,action) in (("done","accept"),("dropped","ignore")):
            return
        if status!="open" and (status,action)!=("accepting","accept"):
            raise MatrixError("这条建议已处理或已过期，请刷新。")
        db.execute("UPDATE expected SET status=? WHERE id=?", ("dropped" if action=="ignore" else "accepting",eid))
    if action=="accept":
        result = create_item(root,title,due=due,note=why+"\n"+ref.split("\n")[0],request_id=f"expected-{eid}")
        place(root,result["record_id"],vid,by=OWNER)
        with closing(_db(root)) as db, db:
            db.execute("UPDATE expected SET status='done' WHERE id=?", (eid,))


def all(root):
    """Every project's versions, newest plan first, each with its items and what is expected in it."""
    db = _db(root)
    try:
        names = {pid: (name, color) for pid, name, color in db.execute("SELECT id, name, color FROM projects WHERE active=1")}
        items = {}
        for rid, vid, by in db.execute("SELECT record_id, version_id, by FROM item_versions"):
            items.setdefault(vid, []).append({"rid": rid, "by": by})
        exp = {}
        for eid, vid, title, why, due, status in db.execute("SELECT id, version_id, title, why, due, status FROM expected ORDER BY id"):
            exp.setdefault(vid, []).append({"id": eid, "title": title, "why": why or "", "due": due or "", "status": status})
        out = []
        for vid, pid, name, status, period, note in db.execute("SELECT id, project_id, coalesce(owner_name,name), status, period, note FROM versions ORDER BY id DESC"):
            if pid not in names:
                continue
            out.append({"id": vid, "project_id": pid, "project": names[pid][0], "color": names[pid][1], "name": name, "status": status,
                        "status_label": STATUS.get(status, status), "period": period or "", "note": note or "",
                        "items": items.get(vid, []), "expected": exp.get(vid, [])})
        out.sort(key=lambda v: (v["project_id"], ORDER.index(v["status"]) if v["status"] in ORDER else 9))
        return out
    finally:
        db.close()


def of(root, record_id):
    db = _db(root)
    try:
        row = db.execute("SELECT v.id, coalesce(v.owner_name,v.name), v.status, p.name FROM item_versions iv JOIN versions v ON v.id=iv.version_id "
                         "JOIN projects p ON p.id=v.project_id WHERE iv.record_id=?", (record_id,)).fetchone()
        return {"id": row[0], "name": row[1], "status": row[2], "project": row[3]} if row else None
    finally:
        db.close()


def context_text(root, record_id, rows_by_rid=None, limit=12):
    """For the AI doing one item: which version it belongs to, what else is in that version and what is expected."""
    from . import project_memory
    me = of(root, record_id)
    project = project_store.project_for_item(root, record_id, list((rows_by_rid or {}).values()))
    background = ""
    if project:
        with closing(_db(root)) as db:
            facts = project_memory.card(root, db, project["id"], project["name"])
        background = project_memory.as_text(facts)
        if background:
            background = f"## 项目背景 · {project['name']}\n{background}\n\n"
    if not me or not project or project["name"] != me["project"]:
        return background
    version = next((v for v in all(root) if v["id"] == me["id"]), None)
    rows_by_rid = rows_by_rid or {}
    others = [x["rid"] for x in (version or {}).get("items", []) if x["rid"] != record_id][:limit]
    lines = [f"## 这件事属于：{me['project']} · {me['name']}（{STATUS.get(me['status'], me['status'])}）",
             "做的时候要和这个版本的其他事对得上：口径、命名、范围一致；不要做进下个版本的东西。"]
    if version and version.get("note"):
        lines.append(f"版本说明：{version['note']}")
    if others:
        lines.append("同一版本的其他事：")
        for rid in others:
            row = rows_by_rid.get(rid) or {}
            title = row.get("标题") or rid
            state = row.get("状态") or ""
            state = state[0] if isinstance(state, list) and state else state
            lines.append(f"- {title}{'（' + state + '）' if state else ''}")
    return background + "\n".join(lines) + "\n\n"


# ---- asking the AI to sort it all out ------------------------------------------------------------------------

def _ask_path(root):
    return Path(root) / "state" / "organize_ask.json"


def ask_organize(root):
    path = _ask_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at": _now()}), encoding="utf-8")


def organize_asked(root):
    try:
        return json.loads(_ask_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def organize_done(root):
    _ask_path(root).unlink(missing_ok=True)

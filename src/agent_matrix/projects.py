"""Projects: the owner's own way of sorting items ("数据看板", "2.3 版本").

Kept on this computer only (state/xinxiang.db: projects, item_projects); the Feishu table is not touched.
An item is in the project the owner put it in. One the owner has not placed is guessed, never written:
it follows the items it is strung to, or it goes where its title clearly belongs. A guess is shown as a
guess, so a wrong one is one click to fix, and every placement the owner makes sharpens the next guess.
"""
from datetime import datetime
from pathlib import Path

from . import db as database
from . import itemlinks
from .models import MatrixError
from .textmatch import STRONG, similarity
from .timeutil import TZ

COLORS = ["#5856d6", "#ff9500", "#34c759", "#ff2d55", "#00c7be", "#af52de", "#007aff", "#ffcc00"]
OWNER, GUESS = "本人", "猜"
FOLDERS_KEY = "projects:folders"


def _db(root):
    return database.open(root, "xinxiang")


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def _name(name):
    name = " ".join(str(name or "").split())[:20]
    if not name:
        raise MatrixError("项目要有个名字。")
    return name


def folders_map(root):
    """{str(project_id): '/abs/path/to/folder'} for projects bound to a local workspace folder."""
    from .thread import setting
    value = setting(root, FOLDERS_KEY, {}) or {}
    return {str(k): str(v) for k, v in value.items() if str(v or "").strip()} if isinstance(value, dict) else {}


def folder_version(root, project_id):
    import hashlib,json
    db=_db(root)
    try:
        row=db.execute("SELECT name,active FROM projects WHERE id=?",(int(project_id),)).fetchone()
        saved=db.execute("SELECT value FROM settings WHERE key=?",(FOLDERS_KEY,)).fetchone()
        folders=json.loads(saved[0]) if saved else {}
        revisions=db.execute("SELECT value FROM settings WHERE key='projects:folder_versions'").fetchone()
        versions=json.loads(revisions[0]) if revisions else {}
        return hashlib.sha256(json.dumps([row,folders.get(str(project_id)),versions.get(str(project_id),0)],ensure_ascii=False).encode()).hexdigest()
    finally:db.close()


def set_folder(root, project_id, path, *, expected_version=None, automatic=False, authorized_roots=None):
    """Persist an existing authorized location; compare-and-set protects manual choices and renames."""
    import json,hashlib
    pid=str(int(project_id));clean=str(path or "").strip().strip('"').strip("'")
    if clean:
        p=Path(clean).expanduser()
        if not p.is_dir():raise MatrixError("找不到这个文件夹，请重新查找。")
        clean=str(p.resolve())
        if expected_version is not None:
            permitted=[Path(f).resolve() for f in authorized_roots or []]
            if not any(p.resolve()==f or p.resolve().is_relative_to(f) for f in permitted):raise MatrixError("该目录不在已授权范围内，未关联。")
    db=_db(root)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT name,active FROM projects WHERE id=?",(int(pid),)).fetchone()
            if not row or not row[1]:raise MatrixError("项目不存在或已删除。")
            saved=db.execute("SELECT value FROM settings WHERE key=?",(FOLDERS_KEY,)).fetchone();folders=json.loads(saved[0]) if saved else {}
            saved=db.execute("SELECT value FROM settings WHERE key='projects:folder_versions'").fetchone();versions=json.loads(saved[0]) if saved else {}
            version=hashlib.sha256(json.dumps([row,folders.get(pid),versions.get(pid,0)],ensure_ascii=False).encode()).hexdigest()
            if expected_version is not None and version!=expected_version:raise MatrixError("项目或资料位置已被修改，本次查找没有覆盖。")
            if automatic and folders.get(pid):raise MatrixError("已有确认的资料位置，自动查找不会覆盖。")
            if clean:folders[pid]=clean
            else:folders.pop(pid,None)
            versions[pid]=versions.get(pid,0)+1
            for key,value in [(FOLDERS_KEY,folders),("projects:folder_versions",versions)]:
                db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,json.dumps(value,ensure_ascii=False)))
        return clean
    finally:db.close()


def folder_of(root, project_id):
    if not project_id:
        return ""
    p = folders_map(root).get(str(int(project_id)), "")
    return p if p and Path(p).is_dir() else ""


def find_by_folder(root, cwd):
    """Return the project dict whose bound folder contains `cwd`, if any."""
    if not cwd:
        return None
    try:
        target = Path(str(cwd)).resolve()
    except OSError:
        return None
    best, best_len = None, -1
    for p in all(root):
        f = p.get("folder")
        if not f:
            continue
        try:
            fp = Path(f).resolve()
            if target == fp or target.is_relative_to(fp):
                if len(str(fp)) > best_len:
                    best, best_len = p, len(str(fp))
        except OSError:
            continue
    return best


def all(root):
    fmap = folders_map(root)
    db = _db(root)
    try:
        return [{"id": i, "name": n, "color": c, "folder": fmap.get(str(i), "")} for i, n, c in
                db.execute("SELECT id, name, color FROM projects WHERE active=1 ORDER BY id")]
    finally:
        db.close()


def create(root, name, folder=None):
    """A new project; a name used before comes back as the same project. Its 档案 shows up in xiaobo.dossiers by name."""
    name = _name(name)
    db = _db(root)
    try:
        with db:
            used = db.execute("SELECT count(*) FROM projects").fetchone()[0]
            db.execute("INSERT INTO projects (name, color, created) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET active=1",
                       (name, COLORS[used % len(COLORS)], _now()))
            pid = db.execute("SELECT id FROM projects WHERE name=?", (name,)).fetchone()[0]
    finally:
        db.close()
    if folder:
        set_folder(root, pid, folder)
    return pid


def rename(root, project_id, name):
    name = _name(name)
    old_name = ""
    db = _db(root)
    try:
        with db:
            row = db.execute("SELECT name FROM projects WHERE id=?", (int(project_id),)).fetchone()
            old_name = row[0] if row else ""
            if db.execute("SELECT 1 FROM projects WHERE name=? AND id<>?", (name, int(project_id))).fetchone():
                raise MatrixError("已经有一个叫这个名字的项目。")
            db.execute("UPDATE projects SET name=? WHERE id=?", (name, int(project_id)))
    finally:
        db.close()
    return old_name


def remove(root, project_id):
    """The project goes; its items are simply unsorted again."""
    pid = int(project_id)
    db = _db(root)
    try:
        with db:
            db.execute("UPDATE projects SET active=0 WHERE id=?", (pid,))
            db.execute("DELETE FROM item_projects WHERE project_id=?", (pid,))
    finally:
        db.close()
    try:
        set_folder(root, pid, "")
    except Exception:
        pass


def project_for_item(root, rid, rows=()):
    """Resolve the unified project dict ({id, name, color, folder}) for an item, or None."""
    live = {p["id"]: p for p in all(root)}
    if not live or not rid:
        return None
    from .organization import stored, resolve
    explicit=stored(root).get(rid)
    if explicit and explicit.get("ownership"):
        home=resolve({"record_id":rid},explicit,projects=list(live.values()))
        return live.get(home.get("project_id"))
    pid = chosen(root).get(rid)
    if pid is not None:
        return live.get(pid)  # 0 = explicitly unsorted
    pid = ai_picks(root).get(rid)
    if pid in live:
        return live[pid]
    if rows:
        placed = place(root, rows).get(rid)
        if placed and placed[0] in live:
            return live[placed[0]]
    return None


def assign(root, record_ids, project_id, *, overwrite=True):
    """The owner puts items in a project. 0 means "none of them", which is also a choice and is not guessed over."""
    from .organization import edit
    pid=int(project_id or 0)
    rids=list(record_ids)
    if not overwrite:
        from .organization import stored
        manual=stored(root); legacy=chosen(root)
        rids=[r for r in rids if not manual.get(r,{}).get("ownership") and r not in legacy]
    if not rids:return
    edit(root,rids,ownership={"kind":"project" if pid else "daily","project_id":pid or None})


AI_PICKS = "projects:ai"


def ai_picks(root):
    """{record_id: project_id} the AI chose while tidying; shown as a guess until the owner decides."""
    from .thread import setting
    value = setting(root, AI_PICKS, {}) or {}
    return {k: int(v) for k, v in value.items()} if isinstance(value, dict) else {}


def ai_pick(root, record_id, project_id):
    from .thread import set_setting
    from .organization import stored
    if (stored(root).get(record_id) or {}).get("ownership") is not None or record_id in chosen(root):
        return
    value = ai_picks(root)
    if project_id:
        value[record_id] = int(project_id)
    else:
        value.pop(record_id, None)
    set_setting(root, AI_PICKS, value)


def find(root, name):
    """An existing project by the name an AI wrote: exact, or one name inside the other ("示例" ↔ "示例 App"). None if none."""
    name = " ".join(str(name or "").split()).lower()
    if not name:
        return None
    live = all(root)
    exact = next((p for p in live if p["name"].lower() == name), None)
    if exact:
        return exact
    near = [p for p in live if name in p["name"].lower() or p["name"].lower() in name]
    return near[0] if len(near) == 1 else None


def chosen(root):
    """{record_id: project_id} as the owner placed them (0 = the owner said none)."""
    db = _db(root)
    try:
        return dict(db.execute("SELECT record_id, project_id FROM item_projects"))
    finally:
        db.close()


def place(root, rows):
    """{record_id: (project_id, OWNER | GUESS)} for every row that has a project. `rows` are table rows."""
    live_projects=all(root)
    live = {p["id"]: p["name"] for p in live_projects}
    if not live:
        return {}
    from .organization import stored, resolve
    records=stored(root)
    mine = {rid: pid for rid, pid in chosen(root).items()}
    for row in rows:
        rid=row.get("record_id")
        home=resolve(row,records.get(rid),chosen=mine,projects=live_projects)
        if home["kind"] in {"client","personal"} or records.get(rid,{}).get("ownership") is not None:
            mine[rid]=home.get("project_id") or 0
    title = {r.get("record_id"): r.get("标题") or "" for r in rows}
    members = {}
    for rid, pid in mine.items():
        if pid in live and rid in title:
            members.setdefault(pid, []).append(title[rid])
    edges = itemlinks.pairs(root)
    out = {rid: (pid, OWNER) for rid, pid in mine.items() if pid in live and rid in title}
    picked = ai_picks(root)
    for rid, text in title.items():
        if rid in mine:  # placed, or the owner said it belongs to none
            continue
        if picked.get(rid) in live:   # the AI tidying the memory put it there: still a guess, the owner can say 对 or move it
            out[rid] = (picked[rid], GUESS)
            continue
        line = {rid} | set(itemlinks.upstream(root, rid, 20, edges=edges) if edges else []) | set(itemlinks.downstream(root, rid, 20, edges=edges) if edges else [])
        near = next((mine[x] for x in line if mine.get(x) in live), None)  # strung to an item that has a project
        if near:
            out[rid] = (near, GUESS)
            continue
        score, pid = max(((max([similarity(text, name)] + [similarity(text, t) for t in members.get(p, [])]), p)
                          for p, name in live.items()), default=(0, None))
        if pid and score >= STRONG:
            out[rid] = (pid, GUESS)
    return out

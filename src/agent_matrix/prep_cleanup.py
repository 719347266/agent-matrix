"""一次性迁移：旧的「备材料：」事项并回原来那件事，然后删掉。

2026-11-27 起不再另建「备材料」事项（本人自己做的事由小清在原事项里看进度、补缺口）。之前建的还挂在原事项下面：
原事项关了，它就单独成一行；原事项上还写着「等#N备材料」。应用启动时（app.make_server）跑一遍，每台电脑清掉自己
的旧数据；没有就什么也不做，可以重复跑，中途断了下次接着做完。

    待验收的：交付照交付的路子挂到原事项上（交付版本、对话里的交付、事项指向这份文档）。原事项还开着，就由本人
              验收（AI 交付 vN，待你验收）；原事项已经结束，只留作交付记录，不再要验收。
    其余的：原事项的对话里记一句「旧的备材料 #N 已并入」，原来有交付链接的带上链接。
    然后删掉它和挂在它上面的一切：事项本身（飞书 / Notion 备份经 outbox 一起删）、对话、交付版本、结束记录、作业和
    工作目录、计划、交给 AI 的说明、笔记、预做队列和标记、项目 / 版本 / 前后关系 / 人物关系、本机会话关联、它自己的
    对话；收件箱里专门说它的通知收起来。原事项上「等#N备材料」的卡点清掉（还卡着的接着做）。

动手前把要动的整份备份到 <数据目录>/backups/prep-cleanup-<时间>/（数据库完整副本 + 要删的文件 + 清单 + 日志）。
用量、操作回执、活动日志、记忆更新这些流水账不删：它们只记过去发生的事，不指向一件现存的事。
只在本机事项库（item_store: local / notion / device）上做；事项直接存在飞书表格里时不动。
"""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil

from . import db as database
from .timeutil import TZ

SETTING = "migration:prep-cleanup"
WAITING = re.compile(r"^\s*等#\d+\s*备材料\s*$")   # what the old 备材料 left on the item it was made for
DBS = ("items", "xinxiang", "state", "inbox")
OWN_TABLES = ("messages", "deliverables", "closures", "judgments", "outcomes", "item_projects", "item_versions",
              "item_requesters", "item_organization", "organization_history")   # xinxiang.db tables that hold one item's own rows


def _one(value):
    return value[0] if isinstance(value, list) and value else value


def _parent_id(row):
    for x in row.get("父事项") or []:
        pid = (x.get("id") or x.get("record_id")) if isinstance(x, dict) else x
        if pid:
            return str(pid)
    return None


def is_prep(row):
    """An old 备材料: made for another item (父事项), titled 「备材料：…」."""
    return str(_one(row.get("标题")) or "").startswith("备材料") and bool(_parent_id(row))


def _title(row):
    t = str(_one(row.get("标题")) or "")
    return re.sub(r"^备材料[：:]\s*", "", t).strip() or t


def _url(value):
    from .values import draft_url
    return draft_url(value) or None


def _now():
    return datetime.now(TZ)


def _local(root):
    from .snapshot import _local_store
    from . import itemstore
    return bool(_local_store(root)) and itemstore.imported(root)


def pending(root):
    """(old 备材料 rows, rows whose 卡点 still waits on one), oldest first."""
    from . import itemstore
    rows = itemstore.rows(root)
    preps = sorted((r for r in rows if is_prep(r)), key=lambda r: int(str(r.get("编号") or 0) or 0))
    waiting = [r for r in rows if WAITING.match(str(r.get("卡点") or ""))]
    return preps, waiting


# ---- what belongs to one item, outside the item store --------------------------------------------------------

def _files(root, rid, job_folders=()):
    """Folders and files that are this item's alone (inside the data folder, plus its AI working folders)."""
    from .prework import notes_path
    from .xiaobo import _plan_file
    state = Path(root) / "state"
    found = [notes_path(root, rid), state / "prompts" / f"{rid}.md", _plan_file(root, rid)]
    found.append(state / "work" / rid)   # itemwork.record_copy
    if (state / "prework").is_dir():
        found += sorted((state / "prework").glob(f"{rid}-*"))   # its 预做 runs
    from .workenv import work_base
    base = work_base(root).resolve()   # this data folder's own AI work folders only (never another copy's)
    found += [Path(f) for f in job_folders if f and Path(f).name == rid and Path(f).resolve().parent == base]
    return list({p.resolve(): p for p in found if p.exists()}.values())   # the same folder named two ways counts once


def _jobs(db, rid):
    """Jobs about this one item (a batch job naming several items stays: it is history of the batch)."""
    out = []
    for jid, ref, folder in db.execute("SELECT id, ref, folder FROM jobs"):
        try:
            data = json.loads(ref or "{}")
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("record_id") == rid:
            out.append((jid, folder))
    return out


def _conversations(root, rid):
    from . import xiaobo_chat
    return [c["id"] for c in xiaobo_chat._index(root)["list"] if c.get("item") == rid and c.get("id")]


# ---- backup ------------------------------------------------------------------------------------------------

def backup(root, preps, now):
    """Everything this run may change or delete, under backups/prep-cleanup-<time>/. Returns the folder."""
    root = Path(root)
    dest = root / "backups" / f"prep-cleanup-{now:%Y%m%d-%H%M%S}"
    k = 1
    while dest.exists():   # a run again within the same second (after one cut short)
        k += 1
        dest = root / "backups" / f"prep-cleanup-{now:%Y%m%d-%H%M%S}-{k}"
    dest.mkdir(parents=True)
    for name in DBS:
        if (root / "state" / f"{name}.db").is_file():   # a consistent copy even while others write
            conn = database.open(root, name)
            try:
                conn.execute("VACUUM INTO ?", (str(dest / f"{name}.db"),))
            finally:
                conn.close()
    xdb = database.open(root, "xinxiang")
    try:
        folders = {r["record_id"]: [f for _, f in _jobs(xdb, r["record_id"])] for r in preps}
    finally:
        xdb.close()
    copied = []
    base = root.resolve()
    for r in preps:
        for path in _files(root, r["record_id"], folders[r["record_id"]]):
            inside = base in path.resolve().parents
            target = dest / "files" / path.resolve().relative_to(base) if inside else dest / "outside" / r["record_id"] / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if path.is_dir() else shutil.copy2)(path, target)
            copied.append(str(path))
    from . import xiaobo_chat
    index = xiaobo_chat._index_file(root)
    if index.is_file():
        shutil.copy2(index, dest / index.name)
    manifest = {"at": now.isoformat(timespec="seconds"), "databases": [n for n in DBS if (dest / f"{n}.db").is_file()],
                "items": [{"n": r.get("编号"), "record_id": r["record_id"], "title": _one(r.get("标题")), "status": _one(r.get("状态")),
                           "parent": _parent_id(r)} for r in preps], "files": copied,
                "restore": "停掉应用后，把这里的 *.db 放回 state/，files/ 下的放回数据目录，outside/ 下的是 AI 的工作目录。"}
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return dest


# ---- merge into the item it was made for ---------------------------------------------------------------------

def _note(root, rid, text, now):
    """A line in the item's notebook (what the AI working on it reads first). Its conversation line is written apart."""
    from .prework import notes_path
    path = notes_path(root, rid)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = f"[{now:%m-%d %H:%M}] {text}"
    if path.is_file() and line.split("] ", 1)[1] in path.read_text(encoding="utf-8"):
        return
    with path.open("a", encoding="utf-8") as stream:
        stream.write(line + "\n")


def _merge(root, prep, parent, record, now, patches, log):
    """Into the parent: its delivery (待验收) or one line saying it was folded in."""
    from . import thread
    rid, n = prep["record_id"], prep.get("编号")
    status = _one(prep.get("状态"))
    dvs = record.get("deliverables") or []
    last = dvs[-1] if dvs else {}
    url = last.get("url") or _url(prep.get("交付物链接"))
    summary = str(last.get("summary") or _one(prep.get("预做结果摘要")) or _title(prep)).strip()
    key = f"prep-merged:{rid}"
    if not parent:
        log.append(f"#{n}「{_title(prep)}」：原事项已不在，直接删除")
        return
    prid, pn, pst = parent["record_id"], parent.get("编号"), _one(parent.get("状态"))
    open_ = pst not in ("完成", "取消")
    if status == "待验收" and url:
        said = [m for m in record.get("messages") or [] if m.get("from") == "ai" and m.get("kind") == "deliver"]
        driver = (said[-1].get("driver") if said else None) or None
        at = last.get("iso_at") or None
        v = thread.add_deliverable(root, prid, summary=summary, url=url, confirm=(last.get("confirm") or "") if open_ else "",
                                   assumptions=last.get("assumptions") or (), sources=last.get("sources") or (), at=at)
        if open_:   # the parent's own delivery now: the owner accepts it there
            thread.add(root, prid, "ai", "deliver", f"旧的备材料 #{n} 已并入：{summary}", url=url, driver=driver, at=at, dedupe=key)
            _note(root, prid, f"已交付 v{v}：{url}；旧的备材料 #{n} 已并入（{summary}）", now)
            patches.setdefault(prid, {}).update({"状态": ["待验收"], "交付物链接": url, "预做结果摘要": summary[:40], "进度": "已交付", "卡点": None})
            log.append(f"#{n}「{_title(prep)}」：交付并入 #{pn}（{pst}），成为 #{pn} 的交付 v{v}，等本人验收")
        else:       # the parent is over: kept as a record of what was delivered, nothing to accept
            thread.add(root, prid, "system", "say", f"旧的备材料 #{n} 已并入，交付留作记录：{summary}", url=url, dedupe=key)
            log.append(f"#{n}「{_title(prep)}」：交付并入 #{pn}（{pst}），记为 #{pn} 的交付 v{v}，不再验收")
    else:
        thread.add(root, prid, "system", "say", f"旧的备材料 #{n} 已并入：{_title(prep)}（{status or '未记录状态'}）", url=url, dedupe=key)
        log.append(f"#{n}「{_title(prep)}」（{status}）：在 #{pn} 的对话里记了一句已并入" + ("，带交付链接" if url else ""))


# ---- delete one item and everything hanging on it ----------------------------------------------------------

def purge(root, rid, n=None, job_folders=None):
    """The item gone, with what is its alone. Returns what was removed, by place."""
    from . import itemstore, xiaobo_chat
    root, gone = Path(root), {}
    x = database.open(root, "xinxiang")
    try:
        jobs = _jobs(x, rid)
        folders = [f for _, f in jobs] if job_folders is None else job_folders
        files = _files(root, rid, folders)
        with x:
            for table in OWN_TABLES:
                if x.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    gone[table] = x.execute(f"DELETE FROM {table} WHERE record_id=?", (rid,)).rowcount
            gone["jobs"] = x.execute(f"DELETE FROM jobs WHERE id IN ({','.join('?' * len(jobs)) or 'NULL'})", [j for j, _ in jobs]).rowcount
            gone["item_links"] = x.execute("DELETE FROM item_links WHERE earlier=? OR later=?", (rid, rid)).rowcount
            gone["local_session_items"] = x.execute("DELETE FROM local_session_items WHERE rid=?", (rid,)).rowcount
            for key, value in x.execute("SELECT key, value FROM settings").fetchall():   # {record_id: …} maps
                try:
                    data = json.loads(value)
                except (TypeError, ValueError):
                    continue
                if isinstance(data, dict) and rid in data:
                    data.pop(rid)
                    x.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(data, ensure_ascii=False), key))
                    gone["settings"] = gone.get("settings", 0) + 1
    finally:
        x.close()
    s = database.open(root, "state")
    try:
        with s:
            gone["prework_queue"] = s.execute("DELETE FROM prework_queue WHERE record_id=?", (rid,)).rowcount
            gone["kv"] = s.execute("DELETE FROM kv WHERE key LIKE ?", (f"%{rid}%",)).rowcount   # its run marks (prework:<rid>:…)
    finally:
        s.close()
    i = database.open(root, "inbox")
    try:
        mention = re.compile(rf"#{n}(?!\d)") if n else None
        hide = [mid for mid, key, title, summary, blocks in i.execute(
                    "SELECT id, key, title, summary, blocks FROM messages WHERE superseded=0").fetchall()
                if rid in (key or "") or (mention and key.startswith("prework") and mention.search(f"{title or ''}{summary or ''}{blocks or ''}"))]
        with i:   # notices about it alone; a brief that names it among others stays as it was
            i.executemany("UPDATE messages SET superseded=1, read=1 WHERE id=?", [(m,) for m in hide])
        gone["inbox"] = len(hide)
    finally:
        i.close()
    for cid in _conversations(root, rid):   # its own conversation with 小清
        with xiaobo_chat._INDEX:
            data = xiaobo_chat._index(root)
            data["list"] = [c for c in data["list"] if c.get("id") != cid]
            if data.get("current") == cid:
                data["current"] = ""
            xiaobo_chat._save_index(root, data)
        for path in (xiaobo_chat._home(root) / "对话" / f"{cid}.jsonl", xiaobo_chat._home(root) / "对话" / f"{cid}-状态.json"):
            path.unlink(missing_ok=True)
        gone["conversations"] = gone.get("conversations", 0) + 1
    for path in files:
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    gone["files"] = len(files)
    gone["item"] = int(itemstore.delete(root, rid))   # last: the store (and its backup) only lets go once all else is gone
    return {k: v for k, v in gone.items() if v}


# ---- the run ------------------------------------------------------------------------------------------------

def run(root, *, now=None):
    """Fold every old 备材料 into its item and delete it; clear 「等#N备材料」. Nothing to do → {"done": 0}, no backup."""
    from . import itemstore, thread
    root = Path(root)
    if not _local(root):
        return {"done": 0, "skipped": "事项不在本机事项库"}
    preps, waiting = pending(root)
    if not preps and not waiting:
        return {"done": 0}
    now = now or _now()
    dest = backup(root, preps, now)
    log, patches = [], {}
    by_id = {r["record_id"]: r for r in itemstore.rows(root)}
    records = thread.history(root, [r["record_id"] for r in preps])
    for prep in preps:
        _merge(root, prep, by_id.get(_parent_id(prep)), records.get(prep["record_id"]) or {}, now, patches, log)
    for row in waiting:
        if row["record_id"] in {p["record_id"] for p in preps}:
            continue
        patch = patches.setdefault(row["record_id"], {})
        patch.setdefault("卡点", None)
        if _one(row.get("状态")) == "卡住" and "状态" not in patch:   # it waited for the material: it goes on
            patch.update({"状态": ["进行中"], "进度": "材料已并入"})
        log.append(f"#{row.get('编号')}：清掉卡点「{row.get('卡点')}」")
    for rid, patch in patches.items():
        if rid in by_id:
            itemstore.update(root, rid, patch)
    deleted = []
    for prep in preps:
        gone = purge(root, prep["record_id"], prep.get("编号"))
        deleted.append({"n": prep.get("编号"), "removed": gone})
        log.append(f"#{prep.get('编号')} 已删除：" + "，".join(f"{k} {v}" for k, v in gone.items()))
    from .snapshot import save_snapshot
    if (root / "state/tasks.json").is_file():   # the last-read copy, so nothing reads the old rows back
        save_snapshot(root, itemstore.rows(root))
    (dest / "log.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    done = {"at": now.isoformat(timespec="seconds"), "backup": str(dest), "deleted": [d["n"] for d in deleted],
            "merged": [p.get("编号") for p in preps if _parent_id(p) in by_id], "cleared": [r.get("编号") for r in waiting]}
    thread.set_setting(root, SETTING, [*(thread.setting(root, SETTING, None) or []), done])
    return {"done": len(deleted), "backup": str(dest), "log": log}


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="python -m agent_matrix.prep_cleanup", description="旧的「备材料」事项并回原事项后删除（应用启动时也会自动做）")
    p.add_argument("--root", default=".")
    p.add_argument("--dry-run", action="store_true", help="只列出会处理哪些，不动数据")
    a = p.parse_args(argv)
    if a.dry_run:
        preps, waiting = pending(Path(a.root)) if _local(Path(a.root)) else ([], [])
        out = {"prep": [(r.get("编号"), _one(r.get("状态")), _title(r)) for r in preps], "waiting": [(r.get("编号"), r.get("卡点")) for r in waiting]}
    else:
        out = run(a.root)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())

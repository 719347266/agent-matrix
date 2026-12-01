"""The owner's own project folder for an item, and what bears on the item from the owner's other AIs: the folder is
looked at before and after each run (what changed there is said on the item), the related memories, rules and skills
are found in the local index (aisources) and handed to the AI with the work."""
import os
from pathlib import Path
import re

SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".cache", "DerivedData", "Pods"}
SNAPSHOT_FILES = 200000   # a big project (tens of thousands of files) is still seen whole: a scan takes seconds


def for_item(root, rid):
    """The folder of the project this item belongs to (projects.folder_of), or None."""
    from . import projects
    try:
        project = projects.project_for_item(root, rid)
        folder = projects.folder_of(root, project["id"]) if project else None
    except Exception:
        return None
    folder = Path(folder).expanduser() if folder else None
    return folder if folder and folder.is_dir() else None


WORK_ROOT = "work:root"   # where items without a project folder of their own are worked on (设置 → 高级)
INBOX = "收件箱"


def work_root(root):
    """The folder under which each project without a folder of its own gets one (default ~/Documents/超级清单)."""
    from .thread import setting
    chosen = str(setting(root, WORK_ROOT, "") or "").strip()
    return Path(chosen).expanduser() if chosen else Path.home() / "Documents" / "超级清单"


def set_work_root(root, path):
    """The owner picks that folder: an absolute path of theirs, not inside this app's own folders. "" = the default."""
    from .thread import set_setting
    path = str(path or "").strip()
    if path:
        p = Path(path).expanduser()
        if not p.is_absolute() or ".agent-matrix" in p.parts or (p.exists() and not p.is_dir()):
            raise ValueError("请填一个本机文件夹的完整路径（不能是超级清单自己的工作文件夹）。")
        path = str(p)
    set_setting(root, WORK_ROOT, path)


def work_folder(root, rid, *, create=True):
    """Where the AI works on this item, as the owner would open it themselves: the project's own folder; for a project
    without one, a fixed folder of its own under work_root (made the first time); for an item in no project, 收件箱.
    Never a folder per item: that would split the owner's AI memory and conversations into islands."""
    folder = for_item(root, rid)
    if folder:
        return folder
    from . import projects
    project = projects.project_for_item(root, rid) or {}
    name = re.sub(r'[\\/:*?"<>|\n\r\t]+', " ", str(project.get("name") or "")).strip().strip(".")[:60] or INBOX
    folder = work_root(root) / name
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def snapshot(folder):
    """{relative path: (mtime, size)} of the files in the owner's folder (bounded), to tell afterwards whether a run
    changed anything there. {} when there is no folder."""
    if not folder or not Path(folder).is_dir():
        return {}
    out = {}
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in files:
            path = os.path.join(base, name)
            try:
                st = os.stat(path, follow_symlinks=False)
            except OSError:
                continue
            out[Path(os.path.relpath(path, folder)).as_posix()] = (st.st_mtime_ns, st.st_size)   # the same on Windows
            if len(out) >= SNAPSHOT_FILES:
                return out
    return out


def changed(before, folder, after=None, limit=20):
    """The files of the owner's folder a run added, changed or removed (sorted, at most limit)."""
    if not folder or not before:
        return []
    after = snapshot(folder) if after is None else after
    if len(before) >= SNAPSHOT_FILES or len(after) >= SNAPSHOT_FILES:
        keys = set(before) & set(after)   # a folder too big to list whole: what was seen both times
    else:
        keys = set(before) | set(after)
    return sorted(k for k in keys if before.get(k) != after.get(k))[:limit]


# ---- 撤销这一轮的改动 (a folder in git only) ----------------------------------------------------------------------
# Before each run: the commit the folder is on and the files the owner had not committed. After it: what the run
# changed. Undo puts back only what was clean before (from that commit) and removes what the run created; the owner's
# own uncommitted changes, and anything changed again since, are never touched.

ROUNDS = ".rounds.json"
UNDO = "folder-undo:"


def _git(*args, timeout=30):
    import subprocess
    try:
        done = subprocess.run(["git", *args], capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return done if done.returncode == 0 else None


def git_state(folder):
    """{top, head, dirty} for a folder inside a git repository (dirty: its files with changes not committed, relative to
    the folder, untracked ones too), or None."""
    if not folder or not Path(folder).is_dir():
        return None
    top = _git("-C", str(folder), "rev-parse", "--show-toplevel")
    if not top:
        return None
    top = top.stdout.decode("utf-8", "replace").strip()
    head = _git("-C", top, "rev-parse", "--verify", "-q", "HEAD")
    status = _git("-C", top, "status", "--porcelain=v1", "-z", "--untracked-files=all", timeout=120)
    if status is None:
        return None
    paths, parts = [], status.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(parts):
        entry = parts[i]
        if len(entry) > 3:
            paths.append(entry[3:])
            if entry[0] in "RC":   # a rename: the old name follows
                i += 1
                paths.append(parts[i] if i < len(parts) else "")
        i += 1
    here = os.path.realpath(folder)   # git names the top by its real path (/private/var…, not /var…)
    dirty = sorted({Path(os.path.relpath(os.path.join(top, x), here)).as_posix() for x in paths if x})   # as snapshot names them
    return {"top": top, "head": head.stdout.decode().strip() if head else "", "dirty": [x for x in dirty if not x.startswith("..")]}


def _rounds_file(root, rid):
    folder = Path(root) / "state/work" / rid   # the item's own copy of its folder (itemwork.record_copy)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / ROUNDS


def _rounds(root, rid):
    import json
    try:
        data = json.loads(_rounds_file(root, rid).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_rounds(root, rid, rounds):
    import json
    _rounds_file(root, rid).write_text(json.dumps(rounds[-20:], ensure_ascii=False, indent=1), encoding="utf-8")


def keep_round(root, rid, folder, before, after, start, touched):
    """What one run changed in a git folder, kept so it can be taken back: returns the round's id (None outside git)."""
    if not start or not touched:
        return None
    from datetime import datetime
    from hashlib import sha256
    at = datetime.now().isoformat(timespec="seconds")
    rid_ = sha256(f"{rid}|{at}|{'|'.join(touched)}".encode()).hexdigest()[:12]
    rounds = _rounds(root, rid)
    rounds.append({"id": rid_, "at": at, "folder": str(folder), "top": start["top"], "head": start["head"],
                   "dirty": sorted(set(start["dirty"]) & set(touched)),
                   "touched": [{"path": k, "existed": k in before, "after": list(after[k]) if k in after else None} for k in touched]})
    _save_rounds(root, rid, rounds)
    return rid_


def undo_link(url):
    """{rid, round} from the change notice's link while it can still be taken back, else None."""
    m = re.fullmatch(re.escape(UNDO) + r"(rec[A-Za-z0-9]+):([0-9a-f]{12})", str(url or ""))
    return {"rid": m.group(1), "round": m.group(2)} if m else None


def undo_round(root, rid, round_id):
    """Take back what one run changed in the owner's git folder. Returns what was done, in words (also said on the
    item). Files the owner had changed and not committed, files changed again since, and files git does not keep are
    left as they are and named."""
    rounds = _rounds(root, rid)
    r = next((x for x in rounds if x.get("id") == round_id), None)
    if not r:
        raise ValueError("这一轮的改动记录找不到了。")
    if r.get("undone"):
        return "这一轮的改动已经撤销过了。"
    folder, top, head = Path(r["folder"]), r["top"], r.get("head") or ""
    restored, removed, kept = [], [], []
    for t in r.get("touched") or []:
        rel = t["path"]
        path = folder / rel
        if rel.startswith("..") or os.path.isabs(rel):
            continue
        try:
            st = os.stat(path, follow_symlinks=False)
            now = [st.st_mtime_ns, st.st_size]
        except OSError:
            now = None
        if rel in r.get("dirty", []):
            kept.append(f"{rel}（你本来就有没提交的改动）")
            continue
        if now != t.get("after"):
            kept.append(f"{rel}（这一轮之后又改过）")
            continue
        # Git's <commit>:<tree path> uses forward slashes even on Windows.
        in_git = Path(os.path.relpath(os.path.join(os.path.realpath(folder), rel), top)).as_posix()
        if head and _git("-C", top, "cat-file", "-e", f"{head}:{in_git}"):
            if _git("-C", top, "--literal-pathspecs", "checkout", head, "--", in_git):
                restored.append(rel)
            else:
                kept.append(f"{rel}（还原没成功）")
        elif not t.get("existed"):
            if path.is_file() or path.is_symlink():
                path.unlink()
            removed.append(rel)
        else:
            kept.append(f"{rel}（不在 git 里，没法还原）")
    r["undone"] = True
    _save_rounds(root, rid, rounds)
    said = []
    if restored:
        said.append(f"还原了 {len(restored)} 个：" + "、".join(restored[:10]))
    if removed:
        said.append(f"删掉了这一轮新建的 {len(removed)} 个：" + "、".join(removed[:10]))
    if kept:
        said.append("没动：" + "、".join(kept[:10]))
    text = "撤销了这一轮在项目文件夹里的改动。" + "；".join(said) if (restored or removed) else "这一轮的改动没有能撤销的。" + "；".join(said)
    from . import thread
    thread.add(root, rid, "system", "say", text, dedupe=f"folder-undo:{round_id}")
    return text


def undoable(root, rid, round_id):
    return any(x.get("id") == round_id and not x.get("undone") for x in _rounds(root, rid))


RELATED, RELATED_CHARS = 8, 600
LABEL = {"memory": "记忆", "rules": "规则", "skill": "技能", "chat": "说过的话"}
TASK_VERB = re.compile(r"^(?:撰写|编写|起草|整理|准备|输出|写一份|帮我写|完成|制定|调研|研究)[：:]?")


def words_for(title, kind="", project=""):
    """Search words for an item: its subject without the task verb, that subject without the kind's own words, the
    kind and the project's short name."""
    core = TASK_VERB.sub("", str(title or "")).strip()
    bare = re.sub(r"(需求文档|需求|文档|方案|报告|调研)$", "", core).strip()
    short = re.split(r"[\s｜|/·]+", str(project or ""))[0]
    return [w for w in dict.fromkeys([core, bare, kind, short]) if w and len(w) >= 2]


def related(root, title, kind="", project=""):
    """What the owner's other AIs keep that bears on this item (aisources: memories, rules, skills, what they said),
    as the part of the instructions that hands it over: path and a short excerpt each. "" when nothing."""
    try:
        from . import aisources
        hits = aisources.search(root, words_for(title, kind, project), limit=RELATED)
    except Exception:
        return ""
    if not hits:
        return ""
    out = ["## 本人在其他 AI 里留下的相关记忆、规则和技能（先看。说法冲突时：只这件事的 > 这个项目的 > 个人通用的，范围相同以较新的为准；本人这次说的最具体）"]
    for h in hits:
        excerpt = " ".join(str(h.get("text") or "").split())[:RELATED_CHARS]
        out += [f"- 【{h.get('tool_name') or h.get('tool')} · {LABEL.get(h['type'], h['type'])}】《{h.get('title')}》 `{h['path']}`",
                f"  > {excerpt}"]
    return "\n".join(out)

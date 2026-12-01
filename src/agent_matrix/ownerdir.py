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


def changed(before, folder):
    """The files of the owner's folder a run added, changed or removed (sorted, at most 20)."""
    if not folder or not before:
        return []
    after = snapshot(folder)
    if len(before) >= SNAPSHOT_FILES or len(after) >= SNAPSHOT_FILES:
        keys = set(before) & set(after)   # a folder too big to list whole: what was seen both times
    else:
        keys = set(before) | set(after)
    return sorted(k for k in keys if before.get(k) != after.get(k))[:20]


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
    out = ["## 本人在其他 AI 里留下的相关记忆、规则和技能（先看；和本人这次说的冲突时，以这次为准）"]
    for h in hits:
        excerpt = " ".join(str(h.get("text") or "").split())[:RELATED_CHARS]
        out += [f"- 【{h.get('tool_name') or h.get('tool')} · {LABEL.get(h['type'], h['type'])}】《{h.get('title')}》 `{h['path']}`",
                f"  > {excerpt}"]
    return "\n".join(out)

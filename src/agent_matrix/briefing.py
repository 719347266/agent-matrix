"""How much memory goes to the AI with a piece of work, decided here, not by piling everything on.

Three tiers:
- must: the owner in one line, the task and when it is done (the brief), and the owner's own way of writing this kind
  (their memory template: the shared sentences and this project's, not other projects');
- full: the few other memories that bear most on this item (from the owner's other AIs), deduplicated against the
  template and each other, within a budget of characters;
- index: everything else worth knowing exists: name, one line, path. The AI opens it when it needs it. Long material
  (the last version, the earlier conversation, the background) is always only a path and a line.
Not brought at all: what the owner's AI loads by itself when it runs in their project (its project memory, CLAUDE.md,
AGENTS.md), so it is not said twice.

Every run records what it was given (带了什么.json, and counts per memory); the AI says in 结果.json which ones it used.
A memory given many times and never used drops to the index; one opened from the index again and again moves up.
"""
import json
from pathlib import Path
import re

FULL_BUDGET = 2500       # characters of memory text in full, besides the template
FULL_EACH = 600
FULL_MAX = 4             # the few that bear most on it, in full; the rest only in the index
DEMOTE_AFTER, PROMOTE_AFTER = 5, 3
USAGE = "memory:usage"   # {key: {"given": n, "used": n, "opened": n}}
LONG_FILES = (("上一版.md", "上一版交付"), ("原对话最新内容.md", "本人在原对话里接着聊的内容"), ("背景.md", "背景资料"),
              ("事件.md", "这件事的来龙去脉"), ("经验草稿.md", "做事中记下的经验草稿"))
MANIFEST = "带了什么.json"


def _clip(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _similar(a, b):
    from .textmatch import similarity
    return similarity(str(a or ""), str(b or ""))


def usage(root):
    from .thread import setting
    value = setting(root, USAGE, {}) or {}
    return value if isinstance(value, dict) else {}


def _tier_override(root, key):
    """"index" for a memory given often and never used, "full" for one opened from the index again and again."""
    u = usage(root).get(key) or {}
    if u.get("opened", 0) >= PROMOTE_AFTER:
        return "full"
    if u.get("given", 0) >= DEMOTE_AFTER and not u.get("used"):
        return "index"
    return ""


def _native(path, folder, home=None):
    """Loaded by the owner's AI on its own when it runs in this folder: the folder's files (CLAUDE.md, AGENTS.md…),
    its Claude project memory, the owner's global CLAUDE.md / AGENTS.md."""
    from .nativemem import claude_project
    p, home = str(path), Path(home or Path.home())
    roots = [str(folder), str(claude_project(folder, home)), str(home / ".claude" / "CLAUDE.md"), str(home / ".codex" / "AGENTS.md")]
    return bool(folder) and any(p == r or p.startswith(r.rstrip("/") + "/") for r in roots)


def _about(subject, text, kind=""):
    """Mentions what the item is about: one of its subject words, or in Chinese any three characters in a row of them
    (「小组件」 for 「桌面小组件」), in English any longer word of them; not the kind's own words (every 需求文档 says 需求文档)."""
    for w in subject:
        if w in text:
            return True
        parts = re.findall(r"[一-鿿]{3,}|[A-Za-z]{4,}", w.replace(kind, " ") if kind else w)
        if any(p[i:i + 3] in text for p in parts if re.match(r"[一-鿿]", p) for i in range(len(p) - 2)):
            return True
        if any(p.lower() in text.lower() for p in parts if p.isascii()):
            return True
    return False


def _short(path, home=None):
    """A path under the home folder as ~/…: the same file, a shorter line."""
    p, home = str(path or ""), str(Path(home or Path.home())).rstrip("/")
    return "~" + p[len(home):] if p.startswith(home + "/") else p


def pack(root, rid, *, title, kind, folder, workdir, profile="", home=None):
    """(text for the AI's instructions, manifest). The template part comes from habits (must); this adds the rest."""
    from . import habits, ownerdir, projects
    project = (projects.project_for_item(root, rid) or {}).get("name") or ""
    manifest, out = [], []
    if profile:
        manifest.append({"key": "profile", "name": "本人画像（一句话）", "tier": "must", "chars": len(profile)})
    template = habits.load(root, habits.resolve(root, kind)) if kind else {}
    lines = [l["text"] for lines in (template.get("sections") or {}).values() for l in lines
             if not l.get("scope") or habits.in_scope(l.get("scope"), project)]
    if lines:
        manifest.append({"key": f"template:{habits.resolve(root, kind)}", "name": f"本人的「{habits.resolve(root, kind)}」写法",
                         "tier": "must", "chars": sum(len(x) for x in lines)})
    # what the owner's other AIs keep about it: the most relevant, not what the AI loads itself, not what the template says
    try:
        from . import aisources
        hits = aisources.search(root, ownerdir.words_for(title, kind, project), limit=16)
    except Exception:
        hits = []
    full, index, used, seen = [], [], 0, []
    subject = ownerdir.words_for(title)   # what the item is about, without the project's name or the kind
    for h in hits:
        if _native(h.get("path", ""), folder, home):
            continue
        text = " ".join(str(h.get("text") or "").split())
        said = f"{h.get('title') or ''} {text}"
        named = re.match(r"-+\s*(?:title|name):\s*(.+?)\s+(?:description|metadata|type):", text)   # a memory file's own title
        about_kind = bool(kind) and kind in f"{h.get('title') or ''} {named.group(1) if named else text[:60]}"   # its title is about this kind
        if not _about(subject, said, kind) and (h.get("type") == "chat" or not about_kind):
            continue   # shares only the project's name or a passing word: not about this item
        head = text[:200]
        twin = next((x for x in lines + seen if _similar(head, x) >= 0.6), None)
        key = f"ai:{h.get('path')}"
        item = {"key": key, "name": f"{h.get('tool_name') or h.get('tool')} · {h.get('title')}", "path": h.get("path"),
                "type": h.get("type")}
        if twin:
            continue   # the same rule as one already brought: once is enough
        seen.append(head)
        fits = len(full) < FULL_MAX and used + min(len(text), FULL_EACH) <= FULL_BUDGET
        tier = _tier_override(root, key) or ("full" if fits and h.get("type") != "chat" else "index")
        if tier == "full":
            used += min(len(text), FULL_EACH)
            full.append({**item, "tier": "full", "chars": min(len(text), FULL_EACH), "text": _clip(text, FULL_EACH)})
        else:
            index.append({**item, "tier": "index", "chars": 0,
                          "line": "" if _similar(text[:60], str(h.get("title") or "")) >= 0.5 else _clip(text, 60)})
    for x in (template.get("examples") or []) + (template.get("team") or []):
        if x.get("path"):
            index.append({"key": f"doc:{x.get('path')}", "name": f"范例/团队规范《{x.get('title')}》", "path": x.get("path"),
                          "tier": "index", "chars": 0, "line": "照它的结构和写法（全文在这个路径）"})
    for name, what in LONG_FILES:
        f = Path(workdir) / name
        if f.is_file():
            head = _clip(f.read_text(encoding="utf-8", errors="ignore").replace("#", " "), 80)
            index.append({"key": f"file:{name}", "name": what, "path": str(f), "tier": "index", "chars": 0, "line": head})
    if full:
        out += ["## 本人在其他 AI 里留下的、和这件事最相关的记忆（全文，先看；和本人的写法冲突时，按写法后面那条先后规则定）"]
        for x in full:
            out += [f"- 【{x['name']}】 `{_short(x['path'], home)}`", f"  > {x['text']}"]
    if index:
        out += ["", "## 还有这些，需要时按路径打开（只列目录）"]
        out += [f"- {_clip(x['name'], 48)}" + (f"：{x['line']}" if x.get("line") else "") + f" `{_short(x['path'], home)}`" for x in index]
    out += ["", "（当前目录里你自己会读的项目记忆、CLAUDE.md、AGENTS.md 不在上面重复。结果.json 的 `used` 写你实际用到了上面哪几条，写名字。）"]
    manifest += full + index
    return "\n".join(out), manifest


def record(root, workdir, manifest, instructions=""):
    """What this run was given: kept in the item's folder (and shown with its result), counted per memory."""
    from .thread import set_setting
    total = sum(x.get("chars", 0) for x in manifest)
    data = {"total_chars": total, "instructions_chars": len(instructions or ""),
            "counts": {t: sum(1 for x in manifest if x["tier"] == t) for t in ("must", "full", "index")},
            "items": [{k: v for k, v in x.items() if k != "text"} for x in manifest]}
    try:
        (Path(workdir) / MANIFEST).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    counts = usage(root)
    for x in manifest:
        if x["tier"] in ("full", "index") and x["key"].startswith("ai:"):
            c = counts.setdefault(x["key"], {"given": 0, "used": 0, "opened": 0})
            c["given"] += 1 if x["tier"] == "full" else 0
    set_setting(root, USAGE, counts)
    return data


def used(root, workdir, result):
    """After the run: the memories the AI says it used. One used while only in the index counts as opened."""
    from .thread import set_setting
    try:
        given = json.loads((Path(workdir) / MANIFEST).read_text(encoding="utf-8"))["items"]
    except (OSError, ValueError, KeyError):
        return []
    said = [str(x) for x in (result or {}).get("used") or [] if str(x).strip()]
    counts, hit = usage(root), []
    for x in given:
        if not any(s and (s in x["name"] or x["name"] in s or s in str(x.get("path"))) for s in said):
            continue
        hit.append(x["name"])
        if x["key"].startswith("ai:"):
            c = counts.setdefault(x["key"], {"given": 0, "used": 0, "opened": 0})
            c["used" if x["tier"] == "full" else "opened"] += 1
    set_setting(root, USAGE, counts)
    return hit


def summary(data):
    """「这次带给 AI 的记忆：必带 3 条、全文 2 条、目录 6 条，共 4,210 字」 for the item's result."""
    if not data:
        return ""
    c = data.get("counts") or {}
    return (f"这次带给 AI 的记忆：必带 {c.get('must', 0)} 条、全文 {c.get('full', 0)} 条、只给目录 {c.get('index', 0)} 条，"
            f"记忆正文共 {data.get('total_chars', 0):,} 字；整份说明 {data.get('instructions_chars', 0):,} 字")

"""工作流: how the owner does each kind of work, step by step — the one thing in the memory the owner confirms.

    library(root)          the built-in roles (产品、运营、设计、研发、项目管理、销售、客户成功), each with typical
                           workflows and its way of doing things (prompts/roles.json)
    role / set_role        which role the owner is (guessed from what they wrote, the owner can change it)
    mine(root)             the owner's workflows: a built-in one they took as it was, or their own edited version
    adopt(root, ref, ...)  the owner takes a suggested workflow (as it is, or edited): from now on that kind of work
                           goes this way
    attach / of_item       which workflow and step an item is on; "suggest" while the owner has not confirmed yet
    work_text(root, rid)   what the AI doing that item reads: where it is in the workflow, what this step hands on,
                           and the role's way of doing things

A ref is "mine:<id>" for one of the owner's workflows, "builtin:<role>/<id>" for one in the library.
Only workflows are confirmed by the owner; everything else in the memory is kept by the AI by itself.
"""
from datetime import datetime
import json
from pathlib import Path
import re

from .timeutil import TZ

WHO = {"AI": "AI 做", "AI起草": "AI 起草，你点一下", "你": "你来", "别人": "别人做"}
ITEMS = "workflow:items"
MAX_STEPS = 8


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def _file(root):
    return Path(root) / "state" / "workflows.json"


def _load(root):
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _store(root, data):
    path = _file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def library(root):
    """[{name, tips, flows: [{id, name, when, steps: [{name, who, deliver}]}]}] — built in, the same for everyone."""
    from . import promptfile
    try:
        return json.loads(promptfile.read(root, "roles.json")).get("roles") or []
    except (OSError, ValueError):
        return []


def roles(root):
    return [r["name"] for r in library(root)]


def role(root):
    value = _load(root).get("role") or ""
    return value if value in roles(root) else ""


def set_role(root, name, by="本人"):
    """The owner's role. A guess (by="AI") never replaces what the owner chose."""
    if name not in roles(root):
        raise ValueError("角色只有：" + "、".join(roles(root)))
    data = _load(root)
    if by != "本人" and data.get("role_by") == "本人":
        return
    data.update(role=name, role_by=by)
    _store(root, data)


def tips(root, name=None):
    name = name or role(root)
    return next((r.get("tips") or [] for r in library(root) if r["name"] == name), [])


def mine(root):
    return [f for f in _load(root).get("flows") or [] if isinstance(f, dict) and f.get("id")]


def _builtin(root, ref):
    m = re.fullmatch(r"builtin:(.+?)/([\w-]+)", str(ref or ""))
    if not m:
        return None
    r = next((r for r in library(root) if r["name"] == m.group(1)), None)
    f = next((f for f in (r or {}).get("flows") or [] if f["id"] == m.group(2)), None)
    return {**f, "ref": ref, "role": r["name"]} if f else None


def find(root, ref):
    """The workflow a ref names, or None."""
    ref = str(ref or "")
    if ref.startswith("mine:"):
        f = next((f for f in mine(root) if f["id"] == ref[5:]), None)
        return {**f, "ref": ref} if f else None
    return _builtin(root, ref)


def adopted(root, ref):
    """The owner's workflow that came from this built-in one, or None."""
    return next((f for f in mine(root) if f.get("from") == ref), None)


def clean_steps(steps):
    """Steps as the owner (or the library) wrote them, checked: 1–8 steps, each a short name, who does it, what it hands on."""
    out = []
    for s in steps if isinstance(steps, list) else []:
        if not isinstance(s, dict):
            continue
        name = " ".join(str(s.get("name") or "").split())[:24]
        who = s.get("who") if s.get("who") in WHO else "AI"
        if name:
            out.append({"name": name, "who": who, "deliver": " ".join(str(s.get("deliver") or "").split())[:20]})
    if not 1 <= len(out) <= MAX_STEPS:
        raise ValueError(f"工作流要有 1 到 {MAX_STEPS} 步，每步写个名字。")
    return out


def adopt(root, ref, steps=None, name=None, when=None):
    """The owner takes a workflow: a built-in one as it is, or with their own steps/name (then it is their own).
    Taking the same built-in one again returns the one already taken. Returns the owner's ref ("mine:<id>")."""
    data = _load(root)
    flows = [f for f in data.get("flows") or [] if isinstance(f, dict)]
    base = find(root, ref)
    if not base:
        raise ValueError("找不到这条工作流。")
    if ref.startswith("mine:"):
        if steps is None and name is None:
            return ref
        fid = ref[5:]
    else:
        have = adopted(root, ref)
        if have and steps is None and name is None:
            return "mine:" + have["id"]
        fid = have["id"] if have else re.sub(r"[^\w-]", "", f"{base['role']}-{base['id']}") or f"f{len(flows) + 1}"
    clean = clean_steps(steps) if steps is not None else clean_steps(base["steps"])
    flow = {"id": fid, "name": " ".join(str(name or base["name"]).split())[:16], "when": " ".join(str(when or base.get("when") or "").split())[:60],
            "steps": clean, "from": base.get("from") if ref.startswith("mine:") else ref,
            "own": steps is not None or name is not None or bool(base.get("own")), "at": _now()}
    data["flows"] = [f for f in flows if f.get("id") != fid] + [flow]
    _store(root, data)
    return "mine:" + fid


def remove(root, ref):
    data = _load(root)
    data["flows"] = [f for f in data.get("flows") or [] if "mine:" + str(f.get("id")) != ref]
    _store(root, data)


# ---- items on a workflow --------------------------------------------------------------------------------------------

def _items(root):
    from .thread import setting
    value = setting(Path(root), ITEMS, {}) or {}
    return value if isinstance(value, dict) else {}


def attach(root, rid, ref, step=0, state="on"):
    """An item is on a workflow at a step. state: "on" (the owner's workflow), "suggest" (a built-in one the owner has
    not confirmed yet: the AI waits), "none" (the owner said this one needs no workflow)."""
    from .thread import set_setting
    items = _items(root)
    if state == "none":
        items[rid] = {"state": "none"}
    else:
        flow = find(root, ref)
        if not flow:
            raise ValueError("找不到这条工作流。")
        items[rid] = {"ref": ref, "step": max(0, min(int(step or 0), len(flow["steps"]) - 1)), "state": state}
    set_setting(Path(root), ITEMS, items)


def of_item(root, rid):
    """{"ref", "step", "state", "flow"} for an item on a workflow, or None."""
    x = _items(root).get(rid)
    if not isinstance(x, dict):
        return None
    if x.get("state") == "none":
        return {"state": "none"}
    flow = find(root, x.get("ref"))
    return {**x, "flow": flow} if flow else None


def view(root, rid):
    """What the page shows on an item: the workflow, its steps, where this item is, and whether it waits for the owner."""
    x = of_item(root, rid)
    if not x or x.get("state") == "none":
        return x
    f = x["flow"]
    return {"ref": x["ref"], "state": x["state"], "step": x["step"], "name": f["name"], "when": f.get("when", ""),
            "role": f.get("role", ""), "own": bool(f.get("own")),
            "steps": [{"name": s["name"], "who": s["who"], "who_label": WHO[s["who"]], "deliver": s.get("deliver", "")} for s in f["steps"]]}


def work_text(root, rid):
    """For the AI doing the item: where it is in the owner's workflow and the role's way of doing things. "" when none."""
    out = []
    x = of_item(root, rid)
    if x and x.get("state") == "on":
        f, k = x["flow"], x["step"]
        line = lambda i, s: f"{'①②③④⑤⑥⑦⑧'[i]} {s['name']}（{WHO[s['who']]}）" + (f"，交：{s['deliver']}" if s.get("deliver") else "")
        out += [f"## 这件事在本人的「{f['name']}」流程里：第 {k + 1} 步，共 {len(f['steps'])} 步（本人确认过的做法，照着做）"]
        if k:
            out.append("- 前面：" + "；".join(line(i, s) for i, s in enumerate(f["steps"][:k])))
        out.append("- 这一步：" + line(k, f["steps"][k]))
        rest = f["steps"][k + 1:]
        if rest:
            out.append("- 后面：" + "；".join(line(k + 1 + i, s) for i, s in enumerate(rest)) +
                       "。交付里为下一步备好它要用的（比如评审要拍板的问题、要发出去的原话），只做这一步，不要把后面几步也做了。")
    t = tips(root)
    if t:
        out += ["", f"## 「{role(root)}」这个角色的做法（做这件事时对照，能用上的就用）", *[f"- {x}" for x in t]]
    return "\n".join(out)

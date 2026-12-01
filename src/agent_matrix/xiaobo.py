"""小清：超级清单里的管家。它不亲自做事，只把每件交给 AI 的事想清楚：归到哪个档案（项目 / 客户 / 例行）、背景在哪、
本人要的是什么、给谁看、做到什么算完，写成一份计划交给执行的 AI；交回来先由它核对，再交本人验收。

    home(root)                     小清的工作区 state/xiaobo：AGENTS.md（它的职责）、档案/、计划/
    status / ready / needs         一件事的计划现在怎样：none（还没写）、stale（本人又补了要求，要重写）、
                                   waiting（先给本人看）、ok（可以做了）、skipped（写不出计划，照旧做）
    validate(data, ...)            小清交来的计划，代码逐项检查（档位、验收条件、出处、文件夹、技能）
    save / approve / skip          存计划；本人点「照这个做」；写不出就放行
    brief（计划的第一部分）        先像人一样讲清楚：为什么有这件事、要交什么（给谁、何时、什么形式、讲清哪几件事）、
                                   现在到哪了（本人或别人已经在做的那份材料）、还缺什么。执行的 AI 以它为准，页面先显示它
    watch / watching / unwatch     本人自己做的事，小清只看进度、补缺口（替代原来另建一件「备材料」）：找到本人要交的那份材料，
                                   对照要求列出还缺什么
    render(plan)                   计划写成 Markdown：执行的 AI 读它，页面也照它显示
    evidence_problem(plan, result) 执行的 AI 交来的「每条做到没有」，代码逐条对
    request_check / checks_due     交付先等小清核对，不马上交本人；pending 的由小清去看
    check_done / rework_text       核对过了交本人；没过发回原来的 AI 改（最多两轮），改的意见在这里
    dossiers / write_dossier       档案：每个项目 / 客户 / 例行一份 Markdown，改之前留一份旧的
    installed_skills()             本机已经装好的技能（Claude、Codex、Gemini、通用目录、Claude 插件里的），装过的直接用
    access / set_access            新手引导里本人一次全部允许：小清可以只读这台电脑上的项目文件夹和本人与其它 AI 的对话
    folders / set_folders          小清能看的项目文件夹（全部允许时是本机找到的全部项目，加上本人另外加的）
    sessions / session_dirs        本人和其它 AI 的会话：最近的列出位置和第一句；按文件夹汇总，小清按主题去搜
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from .timeutil import TZ

NAME = "小清"
TIERS = ("直接做", "计划后直接做", "先给你看")
KINDS = ("项目", "客户", "例行")
SURE = ("高", "中", "低")
MAX_DONE_WHEN, MAX_STEPS, MAX_SKILLS, MAX_GAPS = 6, 8, 3, 5
# 交给 AI 的事，有的 AI 能做完；有的要本人拿主意，AI 只先做几步（取齐背景、找同类、列 2–3 个方向），到交接点停下交给本人接着聊
HANDOFF = ("后台做完", "先做几步再交给你")   # 后台做完: the fixed kinds (a reply draft, minutes, a data check, a weekly report,
#                                            a kind with a spec that has passed before); everything else goes the other way
OLD_MODES = {"AI 做完": HANDOFF[0]}
DEFAULT_STOP = "取齐背景、找到同类做法、列出 2–3 个方向后交给你"
MAX_CHOICES = 3
STATES = ("waiting", "ok", "skipped")


def _now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def home(root):
    path = Path(root) / "state" / "xiaobo"
    for sub in ("档案", "计划"):
        (path / sub).mkdir(parents=True, exist_ok=True)
    agents = path / "AGENTS.md"
    if not agents.is_file():
        from . import promptfile
        try:
            agents.write_text(promptfile.read(root, "xiaobo_agents.md"), encoding="utf-8")
        except OSError:
            pass
    else:
        try:   # the product was renamed: an AGENTS.md written under the old name still calls the butler 小波 / 心响
            cur = agents.read_text(encoding="utf-8")
            fixed = cur.replace("小波", "小清").replace("心响", "超级清单")
            if fixed != cur:
                _write(agents, fixed)
        except OSError:
            pass
    return path


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + "-", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        # Windows can deny replacement while another process briefly holds the destination.
        for attempt in range(7):
            try:
                tmp.replace(path)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 6:
                    raise
                time.sleep(0.01 * 2 ** attempt)
    finally:
        tmp.unlink(missing_ok=True)


# ---- plans ---------------------------------------------------------------------------------------------------

def _plan_file(root, rid):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(rid or "")):
        raise ValueError("事项 ID 无效。")
    return home(root) / "计划" / f"{rid}.json"


def plan_of(root, rid):
    try:
        data = json.loads(_plan_file(root, rid).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def status(root, rid, version):
    p = plan_of(root, rid)
    if not p or p.get("state") not in STATES:
        return "none"
    if p.get("version") != version:
        if p.get("carry") and p["state"] == "ok":   # handed to the owner and back: the agreed plan goes on, not rewritten
            with _plan_lock(root, rid):
                p = plan_of(root, rid) or p
                p.update(version=version, carry=False)
                _write(_plan_file(root, rid), json.dumps(p, ensure_ascii=False, indent=1))
            return "ok"
        return "stale"
    return p["state"]


def carry_over(root, rid):
    """The owner talked it through and handed it back: the words they add do not send the plan back to be rewritten
    and confirmed again — the next round goes on from the same plan with what they settled."""
    with _plan_lock(root, rid):
        p = plan_of(root, rid)
        if p and p.get("state") == "ok":
            p["carry"] = True
            _write(_plan_file(root, rid), json.dumps(p, ensure_ascii=False, indent=1))


def execution_mode(root):
    from .thread import setting
    return setting(Path(root), "task_execution_mode", "confirm")


def ready(root, rid, version):
    """Confirm mode requires an agreed plan for this input version."""
    state = status(root, rid, version)
    if execution_mode(root) == "direct":
        return state != "waiting"
    return state == "ok"


def needs(root, rid, version):
    return status(root, rid, version) in ("none", "stale")


def save(root, rid, version, plan):
    """waiting while the owner should look first (先给你看, or a question only they can answer), else ok."""
    waiting = not plan.get("owner") and (execution_mode(root) == "confirm" or plan["tier"] == "先给你看" or bool(plan.get("question")))
    with _plan_lock(root, rid):
        old = plan_of(root, rid) or {}
        data = {"version": version, "state": "waiting" if waiting else "ok", "at": _now(), "plan": plan,
                "rounds": int(old.get("rounds") or 0) + 1}
        _write(_plan_file(root, rid), json.dumps(data, ensure_ascii=False, indent=1))
        return data


def _plan_lock(root, rid):
    from .state import exclusive_lock
    return exclusive_lock(_plan_file(root, rid).parent / ".locks" / rid, wait=5)


def change_reference(root, rid, revision, url):
    """Edit the reference of the plan that the owner actually opened."""
    from urllib.parse import urlsplit
    if not isinstance(url, str):
        raise ValueError("缺少文档链接。")
    url = url.strip()
    parsed = urlsplit(url)
    if url and (parsed.scheme not in ("http", "https") or not parsed.hostname or any(c.isspace() for c in url)):
        raise ValueError("请输入有效的文档链接。")
    with _plan_lock(root, rid):
        record = plan_of(root, rid) or {}
        if revision != plan_revision(record):
            raise ValueError("计划已更新，请重新打开文档再修改。")
        brief = (record.get("plan") or {}).get("brief") or {}
        if not (brief.get("material") or {}).get("url"):
            raise ValueError("这份计划没有关联的参考文档。")
        if url == brief["material"]["url"]:
            return
        brief["material"] = {"url": url, "title": parsed.hostname, "who": ""} if url else None
        brief["related"] = [r for r in brief.get("related", []) if r.get("url") != url]
        brief.pop("place", None)  # The earlier placement advice referred to the previous document.
        _write(_plan_file(root, rid), json.dumps(record, ensure_ascii=False, indent=1))


def approve(root, rid, revision=None, choice=None):
    """choice: one of the directions the plan put to the owner, picked when saying go; the AI goes that way."""
    with _plan_lock(root, rid):
        p = plan_of(root, rid)
        if not p or p.get("state") != "waiting":
            return None
        if revision is not None and revision != plan_revision(p):
            raise ValueError("方案已有更新，请看过新版后再开始执行。")
        if choice is not None:
            h = (p.get("plan") or {}).get("handoff") or {}
            if choice not in (h.get("choices") or []):
                raise ValueError("这个方向不在计划里，请刷新后再选。")
            h["picked"] = choice
        p.update(state="ok", approved_at=_now())
        _write(_plan_file(root, rid), json.dumps(p, ensure_ascii=False, indent=1))
        return p


def set_route(root, rid, mode):
    """The owner says which way this item goes: done in the background, or a few steps and then handed to them."""
    mode = OLD_MODES.get(mode, mode)
    if mode not in HANDOFF:
        raise ValueError("只能选：" + "、".join(HANDOFF) + "。")
    with _plan_lock(root, rid):
        p = plan_of(root, rid)
        if not p or not isinstance(p.get("plan"), dict) or p["plan"].get("owner"):
            raise ValueError("这件事还没有小清的计划。")
        h = dict(p["plan"].get("handoff") or {})
        if route_of(p["plan"]) == mode:
            return False
        h["mode"] = mode
        h["stop_at"] = (h.get("stop_at") or DEFAULT_STOP) if mode == HANDOFF[1] else ""
        h["why"] = h.get("why") or "本人选的" if mode == HANDOFF[1] else ""
        p["plan"]["handoff"] = h
        _write(_plan_file(root, rid), json.dumps(p, ensure_ascii=False, indent=1))
        return True


def skip(root, rid, version, why):
    """Keep the failed version and its reason until the owner retries or changes the inputs."""
    with _plan_lock(root, rid):
        old = plan_of(root, rid) or {}
        data = {**old, "version": version, "state": "skipped", "at": _now(), "why": str(why)[:200]}
        _write(_plan_file(root, rid), json.dumps(data, ensure_ascii=False, indent=1))
        return data


def retry(root, rid):
    with _plan_lock(root, rid):
        record = plan_of(root, rid)
        if record and record.get("state") == "skipped":
            record["state"] = "retry"
            _write(_plan_file(root, rid), json.dumps(record, ensure_ascii=False))


def _text(value, limit):
    return " ".join(str(value or "").split())[:limit]


def _brief(data, problems):
    """The part the owner reads first and the AI doing it goes by: why, what to hand in, where it stands, what is missing."""
    b = data.get("brief") if isinstance(data.get("brief"), dict) else {}
    brief = {"background": str(b.get("background") or "").strip()[:900], "deliver": _text(b.get("deliver"), 260),
             "status": str(b.get("status") or "").strip()[:600]}
    if not brief["background"]:
        problems.append("brief.background 没写：为什么有这件事——谁、在哪、怎么说的，原话前后在讨论什么（带链接）。")
    if not brief["deliver"]:
        problems.append("brief.deliver 没写：要交什么——给谁、什么时候用、什么形式、要讲清哪几件事。")
    if not brief["status"]:
        problems.append("brief.status 没写：现在到哪了——本人或别人已经做了什么、那份材料在哪；还没人动就写还没开始。")
    m = b.get("material") if isinstance(b.get("material"), dict) else {}
    url = str(m.get("url") or "").strip()
    if url and not url.startswith("http"):
        problems.append("brief.material.url 要是链接；本机文件写进 status 里。")
    brief["material"] = {"url": url, "title": _text(m.get("title"), 60), "who": _text(m.get("who"), 30)} if url.startswith("http") else None
    gaps = b.get("gaps") if isinstance(b.get("gaps"), list) else []
    brief["gaps"] = [_text(x, 120) for x in gaps if _text(x, 120)][:MAX_GAPS]
    related = []   # the other documents this item touches: shown on the item, so the owner sees where things are
    for r in b.get("related") if isinstance(b.get("related"), list) else []:
        if isinstance(r, dict) and str(r.get("url") or "").startswith("http") and (not brief["material"] or r.get("url") != brief["material"]["url"]):
            related.append({"url": str(r["url"]).strip()[:500], "title": _text(r.get("title"), 60) or "文档", "who": _text(r.get("who"), 30),
                            "note": _text(r.get("note"), 60)})
    brief["related"] = related[:6]
    place = b.get("place") if isinstance(b.get("place"), dict) else {}
    how = place.get("how") if place.get("how") in ("接着写", "新开一份") else ("接着写" if brief["material"] else "新开一份")
    if how == "接着写" and not brief["material"]:
        problems.append("brief.place 写了「接着写」，但没有 material：要接着写哪一份，把链接写进 material。")
    brief["place"] = {"how": how, "why": _text(place.get("why"), 80)}
    return brief


def rejections(root, rid):
    """How many times the owner sent this item's deliverable back (退回 / 要改)."""
    try:
        from .memory import outcomes
        return sum(1 for o in outcomes(root) if o["record_id"] == rid and o["verdict"] in ("退回", "要改"))
    except Exception:
        return 0


def handoff_reasons(root, row):
    """Why this item must stop part way and go back to the owner, decided here (小清 may find more): the owner has to
    make up their mind — an idea, a way to play, a style or copy, an explanation for someone in particular — or it
    has already come back twice. These are the ones a plan may not overrule."""
    from .pastwork import _words, is_open
    words, out = _words(row), []
    if re.search(r"脑洞|构思|创意|点子|想法|灵感", words):
        out.append("开脑洞：方向要你拿主意")
    if re.search(r"玩法|好玩", words):
        out.append("想玩法：好不好玩要你判断")
    if re.search(r"风格|文案|标语|口号|起名|命名|slogan", words, re.I):
        out.append("定风格或文案：要你拍板")
    if re.search(r"讲明白|讲清楚|讲给|讲解|科普", words):
        out.append("要给特定的人讲明白：讲法要你定")
    if not out and is_open(row):
        out.append("开放性的事：方向要你拿主意")
    sent_back = rejections(root, row.get("record_id")) if root is not None else 0
    if sent_back >= 2:
        out.append(f"已经退回 {sent_back} 次：先对齐方向再往下做")
    return out


def route_of(plan):
    """Which way an item goes: 后台做完 or 先做几步再交给你 (an older plan said 「AI 做完」; one without any went all the way)."""
    h = (plan or {}).get("handoff") or {}
    mode = OLD_MODES.get(h.get("mode"), h.get("mode"))
    return mode if mode in HANDOFF else HANDOFF[0]


def _handoff(data, must, problems):
    h = data.get("handoff") if isinstance(data.get("handoff"), dict) else {}
    mode = OLD_MODES.get(h.get("mode"), h.get("mode"))
    mode = mode if mode in HANDOFF else None
    if mode is None:
        problems.append("handoff.mode 只能是：" + "、".join(HANDOFF) + "。回复草稿、会议纪要整理、核对数据、周报、有交付规格且通过过的同类写「后台做完」；"
                        "其余（尤其开脑洞、想玩法、定风格或文案、给特定的人讲明白、完成标准没写、被退回过两次以上）写「先做几步再交给你」。")
    mode = mode or HANDOFF[1]
    if must and mode == HANDOFF[0]:
        problems.append("这件事要本人拿主意（" + "；".join(must) + "）：handoff.mode 写「先做几步再交给你」，steps 只写到交接那一步。")
    stop_at = _text(h.get("stop_at"), 80)
    if mode == HANDOFF[1] and not stop_at:
        problems.append("handoff.stop_at 没写：做到哪一步交给本人，比如「取齐背景、找到同类、列出 2–3 个方向各写一段后交给你」。")
    choices = [_text(x, 60) for x in h.get("choices") or [] if _text(x, 60)] if isinstance(h.get("choices"), list) else []
    if len(choices) == 1 or len(choices) > MAX_CHOICES:
        problems.append(f"handoff.choices 是要本人拍的方向，写 2–{MAX_CHOICES} 个，每个一句；现在就拿不出方向就写 []。")
    why = _text(h.get("why"), 80) or "；".join(must)
    return {"mode": mode, "why": why if mode == HANDOFF[1] else "", "stop_at": stop_at if mode == HANDOFF[1] else "",
            "choices": choices[:MAX_CHOICES]}


def validate(data, *, skills=(), folders_ok=None, owner=False, must_hand_off=()):
    """(plan, problems). problems are said so the AI can fix them; the plan is only used when there are none.
    owner: the owner does it themselves; 小清 only writes the brief (where it stands, what is missing), no steps for an AI.
    must_hand_off: handoff_reasons() of the item — then the plan has to stop part way and hand it to the owner."""
    problems = []
    if not isinstance(data, dict):
        return None, ["计划.json 要是一个对象，格式见说明里的例子。"]
    brief = _brief(data, problems)
    if owner:
        proj = data.get("project") if isinstance(data.get("project"), dict) else {}
        project = {"name": _text(proj.get("name"), 30), "kind": proj.get("kind") if proj.get("kind") in KINDS else "", "sure": "", "why": ""}
        links = [str(x) for x in data.get("links") or [] if str(x or "").startswith("http")] if isinstance(data.get("links"), list) else []
        return {"owner": True, "brief": brief, "project": project, "tier": "", "goal": "", "reader": "", "done_when": [],
                "basis": [], "assumptions": [], "steps": [], "skills": [], "folders": [], "links": links[:10], "question": ""}, problems
    proj = data.get("project") if isinstance(data.get("project"), dict) else {}
    project = {"name": _text(proj.get("name"), 30), "kind": proj.get("kind"), "sure": proj.get("sure"), "why": _text(proj.get("why"), 80)}
    if not project["name"]:
        problems.append("project.name 没写：这件事归到哪个项目、客户或例行。")
    if project["kind"] not in KINDS:
        problems.append("project.kind 只能是：" + "、".join(KINDS) + "。")
    if project["sure"] not in SURE:
        problems.append("project.sure 只能是：高、中、低。")
    if project["sure"] == "低" and not project["why"]:
        problems.append("把握低时 project.why 要写为什么拿不准。")
    tier = data.get("tier")
    if tier not in TIERS:
        problems.append("tier 只能是：" + "、".join(TIERS) + "。")
    goal, reader = _text(data.get("goal"), 120), _text(data.get("reader"), 80)
    if not goal:
        problems.append("goal 没写：这件事做成后解决什么。")
    if not reader:
        problems.append("reader 没写：交付给谁看、他关心什么。")
    done_when = [_text(x, 80) for x in data.get("done_when") or [] if _text(x, 80)] if isinstance(data.get("done_when"), list) else []
    if not done_when:
        problems.append("done_when 没写：做到什么算完，写成能逐条打勾的句子。")
    elif len(done_when) > MAX_DONE_WHEN:
        problems.append(f"done_when 最多 {MAX_DONE_WHEN} 条，留最要紧的。")
    basis = []
    for b in data.get("basis") or [] if isinstance(data.get("basis"), list) else []:
        if not isinstance(b, dict):
            continue
        text, src = _text(b.get("text"), 120), _text(b.get("from"), 80)
        if text and not src:
            problems.append(f"依据「{text[:20]}」没写出处：会上谁几点说的、哪份文档、哪件事。没有出处就挪到 assumptions。")
        elif text:
            basis.append({"text": text, "from": src})
    assumptions = [_text(x, 100) for x in data.get("assumptions") or [] if _text(x, 100)] if isinstance(data.get("assumptions"), list) else []
    steps = [_text(x, 120) for x in data.get("steps") or [] if _text(x, 120)] if isinstance(data.get("steps"), list) else []
    if not steps:
        problems.append("steps 没写：给执行的 AI 的 3–7 步。")
    elif len(steps) > MAX_STEPS:
        problems.append(f"steps 最多 {MAX_STEPS} 步。")
    known = {s["name"] for s in skills}
    chosen = [_text(x, 60) for x in data.get("skills") or [] if _text(x, 60)] if isinstance(data.get("skills"), list) else []
    unknown = [s for s in chosen if s not in known]
    if unknown:
        problems.append("这些技能本机没装：" + "、".join(unknown) + "。只能从 技能.json 里挑。")
    if len(chosen) > MAX_SKILLS:
        problems.append(f"技能最多挑 {MAX_SKILLS} 个。")
    folders = [str(x) for x in data.get("folders") or [] if str(x or "").strip()] if isinstance(data.get("folders"), list) else []
    bad = [f for f in folders if not Path(f).is_dir() or (folders_ok is not None and not folders_ok(f))]
    if bad:
        problems.append("这些文件夹不存在或不在本人允许的范围里：" + "、".join(bad[:3]) + "。只写 文件夹.json 里的。")
    links = [str(x) for x in data.get("links") or [] if str(x or "").startswith("http")] if isinstance(data.get("links"), list) else []
    question = _text(data.get("question"), 40)
    dossier = str(data.get("dossier") or "").strip()
    if dossier and len(dossier) > 6000:
        problems.append("dossier 太长：档案只写项目是什么、资料在哪、定过什么、读者是谁，6000 字以内。")
    handoff = _handoff(data, list(must_hand_off or ()), problems)
    from .pastwork import WORK_KINDS
    kind = data.get("kind") if data.get("kind") in WORK_KINDS else ""
    if data.get("kind") and not kind:
        problems.append("kind 只能是：" + "、".join(WORK_KINDS) + "（这件事是哪一类活：执行的 AI 只读这一类的做法）。")
    plan = {"brief": brief, "project": project, "tier": tier, "goal": goal, "reader": reader, "done_when": done_when[:MAX_DONE_WHEN],
            "basis": basis[:10], "assumptions": assumptions[:8], "steps": steps[:MAX_STEPS], "skills": chosen[:MAX_SKILLS],
            "folders": folders[:6], "links": links[:10], "question": question, "handoff": handoff, **({"kind": kind} if kind else {})}
    return plan, problems


def dossier_of(data):
    return str((data or {}).get("dossier") or "").strip() if isinstance(data, dict) else ""


def render(plan, skills=()):
    """The one-page brief the AI doing the item starts from, written so the owner can read it too: what to do, why,
    what is already known (each with where it comes from), what the owner decides; then when it is done and how.
    The guessed background stays out: the AI fetches what it needs (背景.md, the context command)."""
    where = {s["name"]: s.get("path") for s in skills}
    p, b = plan, plan.get("brief") if isinstance(plan.get("brief"), dict) else {}
    if p.get("owner"):
        return "\n".join(brief_text(b))
    out = [f"# 简报：{p.get('goal') or b.get('deliver') or ''}", "", "## 要做什么", str(b.get("deliver") or p.get("goal") or "")]
    if p.get("reader"):
        out[-1] += f"（给 {p['reader']}）"
    out += [f"- 还缺：{g}" for g in b.get("gaps") or []]
    if b.get("background"):
        out += ["", "## 为什么", b["background"]]
    known = [f"- 现在到哪：{b['status']}"] if b.get("status") else []
    m = b.get("material") or {}
    if m.get("url"):
        place = b.get("place") or {}
        how = "；接着在这份里写，不另起一份" if place.get("how") == "接着写" else "；新开一份" if place.get("how") else ""
        known.append(f"- 要交的那份：[{m.get('title') or m['url']}]({m['url']})" + (f"（{m['who']}）" if m.get("who") else "") + how
                     + (f"：{place['why']}" if place.get("why") else ""))
    known += [f"- {x['text']}（出处：{x['from']}）" for x in p.get("basis") or []]
    known += [f"- 相关：[{r['title']}]({r['url']})" + (f"（{r['who']}）" if r.get("who") else "") + (f"：{r['note']}" if r.get("note") else "")
              for r in b.get("related") or []]
    known += [f"- {u}" for u in p.get("links") or []]
    if known:
        out += ["", "## 已经知道什么", *known]
    h = p.get("handoff") or {}
    decide = [f"- {p['question']}（没定之前按下面的假设先做）"] if p.get("question") else []
    if h.get("picked"):
        decide.append(f"- 本人选了方向：{h['picked']}")
    elif h.get("choices"):
        decide.append("- 选哪个方向：" + "；".join(h["choices"]))
    decide += [f"- 先这样假设（不对本人会说）：{x}" for x in p.get("assumptions") or []]
    if decide:
        out += ["", "## 要本人定什么", *decide]
    out += ["", "## 做到这些才算完", *[f"- [ ] {x}" for x in p.get("done_when") or []]]
    route = route_of(p)
    out += ["", "## 怎么做", f"走哪条路：{route}" + (f"（{h.get('stop_at')}）" if route == HANDOFF[1] and h.get("stop_at") else "")]
    if p.get("steps"):
        out.append("（这些是要做到的结果和约束；怎么查、先看哪份，由做事的 AI 自己定）")
    out += [f"{k + 1}. {x}" for k, x in enumerate(p.get("steps") or [])]
    if p.get("folders"):
        out += ["先看这些文件夹（只读，先读里面的 AGENTS.md / CLAUDE.md / README）："] + [f"- `{f}`" for f in p["folders"]]
    if p.get("skills"):
        out += ["用这些技能："] + [f"- {s}" + (f"：`{where[s]}`" if where.get(s) else "") for s in p["skills"]]
    out += handoff_text(p)
    return "\n".join(out)


def handoff_text(plan):
    """For the AI doing it: where to stop and hand it to the owner, and what to write when it does."""
    h = plan.get("handoff") or {}
    if route_of(plan) != HANDOFF[1]:
        return []
    back = plan.get("returned")
    if back:   # the owner talked it through and handed it back: this round finishes it
        return ["", "### 本人已经接着聊过，交回来了", f"交回时说：{back.get('summary') or '按聊定的接着做'}。",
                "这一轮照聊定的方向把事做完，照常交 `done`；还要本人再拍板的，才再交 `handoff`。"]
    out = ["", "### 做到哪一步交给本人（不替本人做完）", f"这件事要本人拿主意：{h.get('why') or '方向要本人定'}。",
           f"只做到：{str(h.get('stop_at') or '').rstrip('。')}。到这一步就停，`结果.json` 写 `outcome: handoff`（见「交什么」），本人会在这段对话里接着跟你聊。"]
    if h.get("picked"):
        out.append(f"本人在计划里选了这个方向：{h['picked']}。照它做。")
    elif h.get("choices"):
        out.append("计划里给本人的方向：" + "；".join(h["choices"]) + "。本人还没选，交接时把它们写进 choices 让本人点。")
    return out


def plan_said(plan, waiting):
    """The plan as said on the item (and so in its conversation, for good): what, how, when it is done, what it assumes,
    what the owner has to decide. Every version is said once, so an earlier plan can still be read after a newer one."""
    bare = lambda t: str(t).rstrip("。；;. ")
    out = [f"计划写好了，等你看一眼：{bare(plan['goal'])}。" if waiting else f"计划：{bare(plan['goal'])}。交给 AI 去做了。"]
    out += ["", "**步骤**"] + [f"{k + 1}. {bare(x)}" for k, x in enumerate(plan.get("steps") or [])]
    out += ["", "**做到这些算完**"] + [f"- {bare(x)}" for x in plan.get("done_when") or []]
    if plan.get("assumptions"):
        out += ["", "**先这样假设（不对就说）**"] + [f"- {bare(x)}" for x in plan["assumptions"]]
    h = plan.get("handoff") or {}
    if route_of(plan) == HANDOFF[1]:
        out += ["", f"**做到这一步交给你**：{bare(h.get('stop_at') or '')}（{bare(h.get('why') or '方向要你拿主意')}）"]
    if h.get("choices"):
        out += ["", "**要你拍的方向**"] + [f"- {bare(x)}" for x in h["choices"]]
    if plan.get("question"):
        out += ["", f"**要你定**：{bare(plan['question'])}"]
    return "\n".join(out)


def brief_text(brief):
    """The brief as Markdown lines, the way the owner would be told it."""
    b = brief if isinstance(brief, dict) else {}
    if not b.get("background"):
        return []
    out = ["## 小清的简报（以它为准）", "", f"**背景**　{b['background']}", "", f"**要交什么**　{b.get('deliver')}", "",
           f"**现在到哪了**　{b.get('status')}"]
    m = b.get("material") or {}
    if m.get("url"):
        out += ["", f"**要交的那份材料**　[{m.get('title') or m['url']}]({m['url']})" + (f"（{m['who']}）" if m.get("who") else "")]
    p = b.get("place") or {}
    if p.get("how"):
        out += ["", f"**在哪份上做**　{'接着在上面这份里写，不另起一份' if p['how'] == '接着写' else '新开一份'}" + (f"：{p['why']}" if p.get("why") else "")]
    if b.get("gaps"):
        out += ["", "**还缺**"] + [f"- {g}" for g in b["gaps"]]
    if b.get("related"):
        out += ["", "**相关资料**"] + [f"- [{r['title']}]({r['url']})" + (f"（{r['who']}）" if r.get("who") else "") + (f"：{r['note']}" if r.get("note") else "") for r in b["related"]]
    return out + [""]


# ---- 本人自己做的事：小清只看进度、补缺口 ----------------------------------------------------------------------

def _watch_file(root):
    return home(root) / "看进度.json"


def watching(root):
    """{record_id: since} of the owner's own items 小清 keeps an eye on."""
    try:
        data = json.loads(_watch_file(root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def watch(root, rid):
    _plan_file(root, rid)   # checks the id
    data = watching(root)
    data.setdefault(rid, _now())
    _write(_watch_file(root), json.dumps(data, ensure_ascii=False, indent=1))


def unwatch(root, rid):
    data = watching(root)
    if data.pop(rid, None) is not None:
        _write(_watch_file(root), json.dumps(data, ensure_ascii=False, indent=1))


def owner_version(row):
    """What the owner's own item is about, as a fingerprint: a new one means the brief is looked at again."""
    from hashlib import sha256
    keys = ("标题", "完成标准", "补充材料", "退回意见", "截止日")
    return sha256(json.dumps([str(row.get(k) or "") for k in keys], ensure_ascii=False).encode("utf-8")).hexdigest()


def plan_revision(record):
    from hashlib import sha256
    fields = [record.get(k) for k in ("version", "rounds", "plan")]
    return sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def view(root, rid, version=None):
    """What the item page shows: the plan, its state, and whether it waits for the owner."""
    p = plan_of(root, rid)
    if not p:
        return None
    out = {"state": p.get("state"), "at": str(p.get("at") or "")[5:16].replace("T", " "), "rounds": p.get("rounds") or 1}
    # an older plan has no hand-off: it is an AI-does-it-all plan
    out["revision"] = plan_revision(p)
    if version is not None and p.get("version") != version:
        out["stale"] = True
    if p.get("state") == "skipped":
        out["why"] = p.get("why") or ""
    if isinstance(p.get("plan"), dict):
        out.update(p["plan"])
    c = p.get("check") or {}
    if c:
        out["check"] = {"state": c.get("state"), "round": c.get("round"), "summary": c.get("summary") or "", "problems": c.get("problems") or []}
        result = c.get("result") if isinstance(c.get("result"), dict) else {}
        if isinstance(result.get("done_when"), list):
            out["evidence"] = [{k: str(e.get(k) or "")[:120] for k in ("item", "status", "where", "why")}
                               for e in result["done_when"] if isinstance(e, dict)][:MAX_DONE_WHEN]
    return out


# ---- 交回来先核对 -----------------------------------------------------------------------------------------------

MAX_CHECKS = 2
EVIDENCE = ("做到", "没做到", "没法验证")


def needs_check(plan_record):
    """A planned item is checked by 小清 before the owner sees it, except the small ones (直接做)."""
    p = (plan_record or {}).get("plan") or {}
    return (plan_record or {}).get("state") == "ok" and p.get("tier") in ("计划后直接做", "先给你看")


def evidence_problem(plan, result):
    """结果.json 的 done_when：计划里每一条都要说做到没有、在交付哪里；没做到、没法验证的要写原因。"""
    want = list((plan or {}).get("done_when") or [])
    if not want:
        return None
    got = result.get("done_when") if isinstance(result, dict) else None
    form = ('结果.json 要加 done_when：计划里「做到这些才算完」每条一项，'
            '[{"item": "照抄那一条", "status": "做到|没做到|没法验证", "where": "交付.md 哪一节或链接", "why": "没做到、没法验证时写原因"}]。')
    if not isinstance(got, list):
        return form
    def criterion_key(text):
        return " ".join(text.split()).rstrip("。.")

    seen = {criterion_key(e["item"]): e for e in got if isinstance(e, dict) and isinstance(e.get("item"), str)}
    missing = [w for w in want if criterion_key(w) not in seen]
    if missing:
        return "done_when 少了这几条（照抄计划里的原文）：" + "；".join(missing[:4]) + "。" + form
    for w in want:
        e = seen[criterion_key(w)]
        if e.get("status") not in EVIDENCE:
            return f"done_when「{w[:20]}」的 status 只能是：做到、没做到、没法验证。"
        if e["status"] == "做到" and not str(e.get("where") or "").strip():
            return f"done_when「{w[:20]}」写了做到，要写在交付.md 哪一节或哪个链接。"
        if e["status"] != "做到" and not str(e.get("why") or "").strip():
            return f"done_when「{w[:20]}」{e['status']}，要写原因。"
    return None


def request_check(root, rid, version, result):
    """The deliverable waits for 小清 before the owner sees it. The result is kept here until it passes."""
    p = plan_of(root, rid)
    if not p:
        return None
    old = p.get("check") or {}
    p["check"] = {"state": "pending", "version": version, "round": int(old.get("round") or 0) + 1 if old.get("version") == version else 1,
                  "at": _now(), "result": result, "history": (old.get("history") or [])[-4:]}
    _write(_plan_file(root, rid), json.dumps(p, ensure_ascii=False, indent=1))
    return p["check"]


def checks_due(root):
    out = []
    for f in sorted((home(root) / "计划").glob("*.json")):
        try:
            p = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (p.get("check") or {}).get("state") == "pending":
            out.append((f.stem, p["check"]["version"]))
    return out


def check_done(root, rid, state, summary="", problems=()):
    """state: passed (go to the owner), rework (back to the AI that did it), failed (sent on with the problems said)."""
    p = plan_of(root, rid)
    if not p or not p.get("check"):
        return None
    c = p["check"]
    c["history"] = [*(c.get("history") or []), {"round": c.get("round"), "state": state, "summary": summary, "problems": list(problems)}][-6:]
    c.update(state=state, summary=str(summary)[:80], problems=[str(x)[:160] for x in problems][:5], checked_at=_now())
    _write(_plan_file(root, rid), json.dumps(p, ensure_ascii=False, indent=1))
    return c


def rework_text(root, rid, version):
    """What 小清 sent back, for the next round of the AI that did it; "" when nothing waits."""
    c = (plan_of(root, rid) or {}).get("check") or {}
    if c.get("state") != "rework" or c.get("version") != version:
        return ""
    return "\n".join(f"- {x}" for x in c.get("problems") or [])


# ---- 本人验收时的一键反馈：能直接用 / 还要改 / 去别处做了 —— 衡量小清和执行的 AI 做得怎样 --------------------------

VERDICTS = {"usable": "能直接用", "revise": "还要改", "elsewhere": "我去别处做了"}


def feedback(root, rid, verdict):
    if verdict not in VERDICTS:
        raise ValueError("只能是：" + "、".join(VERDICTS.values()))
    p = plan_of(root, rid) or {}
    line = {"rid": rid, "at": _now(), "verdict": verdict, "tier": (p.get("plan") or {}).get("tier"),
            "project": ((p.get("plan") or {}).get("project") or {}).get("name"), "checks": (p.get("check") or {}).get("round") or 0}
    with open(home(root) / "反馈.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    return line


def scores(root, days=30):
    """直接可用率 and the rest, over the last month: what the owner said when each deliverable reached them."""
    cut = datetime.now(TZ).timestamp() - days * 86400
    latest = {}
    try:
        lines = (home(root) / "反馈.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for ln in lines:
        try:
            e = json.loads(ln)
            if datetime.fromisoformat(e["at"]).timestamp() >= cut:
                latest[e["rid"]] = e   # the owner may change their mind: the last word counts
        except (ValueError, KeyError, TypeError):
            continue
    n = len(latest)
    count = {k: sum(1 for e in latest.values() if e["verdict"] == k) for k in VERDICTS}
    return {"n": n, **count, "usable_rate": round(count["usable"] / n * 100) if n else None}


# ---- 档案 -----------------------------------------------------------------------------------------------------

from .project_memory import dossier_path as _dossier_path


def dossiers(root):
    """Unified project/client/routine dossiers: merges Markdown files under state/xiaobo/档案 with active projects
    (including any bound local folder) so plan.md & triage.md always see one consistent project list."""
    from . import projects as proj_store
    proj_by_name = {}
    try:
        for p in proj_store.all(root):
            proj_by_name[p["name"]] = p
    except Exception:
        pass
    out, seen = [], set()
    for f in sorted((home(root) / "档案").glob("*.md")):
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        m = re.search(r"^类型[:：]\s*(\S+)", text, re.M)
        lines = [ln.strip("# ").strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("类型")]
        entry = {"name": f.stem, "kind": m.group(1) if m else "项目", "path": str(f),
                 "summary": " ".join(lines[1:4])[:160], "updated": datetime.fromtimestamp(f.stat().st_mtime, TZ).strftime("%m-%d")}
        if f.stem in proj_by_name and proj_by_name[f.stem].get("folder"):
            entry["folder"] = proj_by_name[f.stem]["folder"]
        out.append(entry)
        seen.add(f.stem)
    for name, p in proj_by_name.items():
        if name not in seen:
            entry = {"name": name, "kind": "项目", "path": str(_dossier_path(root, name)),
                     "summary": "（尚未沉淀背景，可在本轮补充）", "updated": ""}
            if p.get("folder"):
                entry["folder"] = p["folder"]
            out.append(entry)
    from . import project_memory
    known = {c["name"]: c for c in project_memory.cards(root)}
    for entry in out:
        facts = known.get(entry["name"])
        if facts and entry["kind"] == "项目":
            entry["project_memory"] = project_memory.as_text(facts)
            entry["summary"] = facts["summary"]
    return out


def rename_dossier(root, old, new):
    """A renamed project keeps its 档案 (and its history): the file moves to the new name unless one is there already."""
    src, dst = _dossier_path(root, old), _dossier_path(root, new)
    if src.is_file() and not dst.is_file():
        src.rename(dst)
        hist, dst_hist = src.parent / ".history" / src.stem, dst.parent / ".history" / dst.stem
        if hist.is_dir() and not dst_hist.exists():
            hist.rename(dst_hist)


def write_dossier(root, name, kind, text):
    """One 档案 per project / customer / routine; the version before is kept under 档案/.history so a bad change can be undone."""
    path = _dossier_path(root, name)
    body = str(text or "").strip()
    if not body:
        return None
    if not re.search(r"^类型[:：]", body, re.M):
        body = f"类型：{kind if kind in KINDS else '项目'}\n\n" + body
    if path.is_file():
        old = path.read_text(encoding="utf-8")
        if old.strip() == body:
            return path
        keep = path.parent / ".history" / path.stem
        keep.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, keep / (datetime.now(TZ).strftime("%Y%m%d-%H%M%S") + ".md"))
    _write(path, body + "\n")
    return path


# ---- 本机已经装好的技能 ------------------------------------------------------------------------------------------

def _skill_roots():
    h = Path.home()
    return [("Claude", h / ".claude" / "skills"), ("通用", h / ".agents" / "skills"), ("Codex", h / ".codex" / "skills"),
            ("Gemini", h / ".gemini" / "skills")]


def _front(text):
    """name / description from a SKILL.md's front matter."""
    m = re.match(r"\s*---\s*\n(.*?)\n---", text, re.S)
    head = m.group(1) if m else ""
    def field(key):
        f = re.search(rf"^{key}\s*:\s*(.+?)\s*$", head, re.M)
        v = f.group(1).strip() if f else ""
        if v in (">", "|", ">-", "|-"):   # folded on the next lines
            rest = head[f.end():]
            v = " ".join(ln.strip() for ln in rest.splitlines() if ln.startswith((" ", "\t")))
        return v.strip("'\"")
    return field("name"), field("description")


def installed_skills(roots=None, plugins=True):
    """[{name, description, path, where: [Claude, Codex, …]}]: skills already on this computer, used as they are.
    Nothing is installed or changed here; an owner who has used skills for a long time keeps exactly what they have."""
    found = {}
    places = list(roots or _skill_roots())
    if plugins and roots is None:
        base = Path.home() / ".claude" / "plugins"
        try:
            for f in base.glob("**/skills/*/SKILL.md") if base.is_dir() else []:
                if len(f.relative_to(base).parts) <= 8:
                    places.append(("Claude 插件", f.parent.parent))
        except OSError:
            pass
    for label, base in places:
        try:
            entries = sorted(base.iterdir()) if base.is_dir() else []
        except OSError:
            continue
        for d in entries:
            f = d / "SKILL.md"
            try:
                if not f.is_file():
                    continue
                name, desc = _front(f.read_text(encoding="utf-8", errors="replace")[:4000])
            except OSError:
                continue
            name = name or d.name
            item = found.setdefault(name, {"name": name, "description": desc[:300], "path": str(f), "where": []})
            if label not in item["where"]:
                item["where"].append(label)
    return sorted(found.values(), key=lambda s: s["name"].lower())


_CACHE = {"at": 0.0, "skills": []}


def installed_skills_cached(seconds=300):
    """The same list, looked up at most every few minutes (the page asks often)."""
    import time
    if time.monotonic() - _CACHE["at"] > seconds or not _CACHE["at"]:
        _CACHE.update(at=time.monotonic(), skills=installed_skills())
    return _CACHE["skills"]


# ---- 本人允许小清看的项目文件夹，和那里的 AI 会话 ------------------------------------------------------------------

def access(root):
    """Did the owner let 小清 read everything (the project folders here, their conversations with other AIs)?"""
    from .thread import setting
    value = setting(Path(root), "xiaobo_access", None)
    return bool(isinstance(value, dict) and value.get("all"))


def set_access(root, on):
    from .thread import set_setting
    set_setting(Path(root), "xiaobo_access", {"all": bool(on), "at": _now()})
    return access(root)


def _discovered(root, max_age_hours=24):
    """The project folders found on this computer (discover.scan), looked up at most once a day."""
    cache = home(root) / "本机项目.json"
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        if (datetime.now(TZ) - datetime.fromisoformat(data["at"])).total_seconds() < max_age_hours * 3600:
            return data["folders"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    from . import discover
    try:
        found = [p["path"] for p in discover.scan().get("projects") or []]
    except Exception:
        found = []
    _write(cache, json.dumps({"at": _now(), "folders": found}, ensure_ascii=False))
    return found


def folders(root):
    """The folders 小清 may read (never write): the owner's own picks, the folders bound to a project, and with
    everything allowed the project folders found on this computer."""
    from .thread import setting
    from . import projects as proj_store
    value = setting(Path(root), "xiaobo_folders", [])
    own = [str(p) for p in value if isinstance(p, str)] if isinstance(value, list) else []
    bound = [p["folder"] for p in proj_store.all(root) if p.get("folder") and Path(p["folder"]).is_dir()]
    return list(dict.fromkeys([*own, *bound, *(_discovered(root) if access(root) else [])]))


def set_folders(root, paths):
    from .thread import set_setting
    clean = list(dict.fromkeys(str(Path(str(p).strip().strip('"').strip("'")).expanduser()) for p in paths or []
                               if str(p or "").strip()))
    clean = [p for p in clean if Path(p).is_dir()][:30]   # only folders that are there
    set_setting(Path(root), "xiaobo_folders", clean)
    return clean


def allowed(root, path, picked=None):
    """Is this path inside a folder the owner let 小清 look at? With everything allowed: any folder of the owner's,
    except private ones (system folders, credentials) and 小清's own work folders."""
    if picked is None and access(root):
        from . import discover
        try:
            p = Path(os.path.realpath(str(path)))
        except OSError:
            return False
        return p.is_absolute() and not discover._private(p) and ".agent-matrix" not in p.parts
    picked = folders(root) if picked is None else picked
    try:
        p = os.path.realpath(str(path))
    except OSError:
        return False
    return any(p == os.path.realpath(f) or p.startswith(os.path.realpath(f) + os.sep) for f in picked)


def folder_index(root):
    """文件夹.json: the picked folders, with the rule files each one has (an AI reads those first)."""
    out = []
    for f in folders(root):
        p = Path(f)
        if not p.is_dir():
            continue
        rules = [n for n in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "README.md") if (p / n).is_file()]
        try:
            mtime = p.stat().st_mtime
        except OSError:
            mtime = 0
        out.append({"path": f, "name": p.name, "rules": rules, "changed": datetime.fromtimestamp(mtime, TZ).strftime("%m-%d") if mtime else ""})
    return out


def _encoded(path):
    """How Claude Code names a folder's conversations under ~/.claude/projects."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def _first_user_line(f, read_lines=400):
    """The owner's first real message in a conversation log (Claude Code or Codex), cut short; "" if none."""
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for k, line in enumerate(fh):
                if k >= read_lines:
                    break
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                text = ""
                msg = e.get("message") if isinstance(e.get("message"), dict) else None
                if e.get("type") == "user" and msg and msg.get("role") == "user":
                    c = msg.get("content")
                    text = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict) and x.get("type") == "text")
                pay = e.get("payload") if isinstance(e.get("payload"), dict) else None
                if pay and pay.get("type") == "message" and pay.get("role") == "user":
                    text = " ".join(x.get("text", "") for x in pay.get("content") or [] if isinstance(x, dict))
                text = " ".join(text.split())
                if text and not text.startswith("<") and not text.startswith("Caveat:"):
                    return text[:80]
    except OSError:
        pass
    return ""


def _codex_cwd(f):
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            return ((json.loads(fh.readline()) or {}).get("payload") or {}).get("cwd") or ""
    except (OSError, ValueError, AttributeError):
        return ""


def _all_claude_logs(cut):
    """Every Claude Code conversation since `cut`, with the folder it was in (from the log itself)."""
    base = Path.home() / ".claude" / "projects"
    out = []
    try:
        dirs = [d for d in base.iterdir() if d.is_dir() and "agent-matrix" not in d.name] if base.is_dir() else []
    except OSError:
        return out
    for d in dirs:
        for log in d.glob("*.jsonl"):
            try:
                at = log.stat().st_mtime
            except OSError:
                continue
            if at >= cut:
                out.append({"ai": "Claude Code", "dir": str(d), "path": str(log), "at": at})
    return out


def _cwd_of(log):
    try:
        with open(log, encoding="utf-8", errors="replace") as fh:
            for k, line in enumerate(fh):
                if k > 40:
                    break
                try:
                    cwd = json.loads(line).get("cwd")
                except ValueError:
                    continue
                if cwd:
                    return cwd
    except OSError:
        pass
    return ""


def _all_cindy_sessions(cut, limit=30):
    """Read recent Cindy conversations (read-only SQLite) so 小清 can recall the owner's Cindy work memory."""
    from contextlib import closing
    import sqlite3
    from . import db as database
    base = Path.home() / "Library/Application Support/Cindy"
    if not base.is_dir():
        return [], []
    out, dbs = [], []
    cut_ms = int(cut * 1000)
    for p in sorted(base.glob("cindy-*.db")):
        try:
            with closing(database.read(p, timeout=0.2)) as db:
                cols = {c[1] for c in db.execute("PRAGMA table_info(sessions)")}
                if not {"id", "title"}.issubset(cols):
                    continue
                pick = lambda name: name if name in cols else "NULL"
                rows = db.execute(f"""
                    SELECT id, title, {pick("working_dir")}, {pick("project_dir")}, {pick("summary")},
                           {pick("list_preview")}, coalesce({pick("last_activity_at")}, {pick("updated_at")}, 0)
                    FROM sessions
                    WHERE ({pick("hidden_at")} IS NULL)
                      AND coalesce({pick("last_activity_at")}, {pick("updated_at")}, 0) >= ?
                    ORDER BY coalesce({pick("last_activity_at")}, {pick("updated_at")}, 0) DESC LIMIT ?
                """, (cut_ms, limit)).fetchall()
                if rows:
                    dbs.append({"db": str(p), "count": len(rows), "latest": float(rows[0][6] or 0) / 1000})
                for sid, title, cwd, pdir, summary, preview, at_ms in rows:
                    at = float(at_ms or 0) / 1000
                    first = " ".join(str(summary or title or preview or "").split())[:100]
                    if not first:
                        continue
                    out.append({"ai": "Cindy", "folder": str(pdir or cwd or ""), "path": f"cindy://session/{sid}",
                                "db": str(p), "sid": str(sid), "at": at, "first": first})
        except (OSError, sqlite3.Error, ValueError, TypeError):
            continue
    return out, dbs


def session_dirs(root, days=90, limit=30):
    """会话目录.json: with everything allowed, where the owner's conversations with other AIs are, by folder: which AI,
    the folder they were in, how many, the latest, and the folder of logs to search by topic (grep)."""
    if not access(root):
        return []
    cut = datetime.now(TZ).timestamp() - days * 86400
    groups = {}
    for s in _all_claude_logs(cut):
        g = groups.setdefault(s["dir"], {"ai": "Claude Code", "logs": s["dir"], "count": 0, "latest": 0, "sample": s["path"]})
        g["count"] += 1
        if s["at"] > g["latest"]:
            g.update(latest=s["at"], sample=s["path"])
    out = sorted(groups.values(), key=lambda g: g["latest"], reverse=True)[:limit]
    for g in out:
        g["folder"] = _cwd_of(g.pop("sample")) or Path(g["logs"]).name
        g["latest"] = datetime.fromtimestamp(g["latest"], TZ).strftime("%m-%d")
    codex = Path.home() / ".codex" / "sessions"
    if codex.is_dir():
        out.append({"ai": "Codex", "logs": str(codex), "folder": "（每个会话第一行写着它在哪个文件夹）", "count": None, "latest": ""})
    _, cindy_dbs = _all_cindy_sessions(cut, limit=50)
    for info in cindy_dbs:
        out.append({"ai": "Cindy", "logs": info["db"], "folder": "（SQLite 只读：sessions / messages 表可按关键词查询）",
                    "count": info["count"], "latest": datetime.fromtimestamp(info["latest"], TZ).strftime("%m-%d") if info["latest"] else ""})
    return out


def sessions(root, limit=40, days=60):
    """会话.json: the owner's recent conversations with other AIs (Claude Code, Codex, Cindy), newest first:
    which AI, which folder, where the log is, when, and the first/summary line. Only listed; read only when needed."""
    cut = datetime.now(TZ).timestamp() - days * 86400
    if access(root):
        out = [{**s, "folder": ""} for s in _all_claude_logs(cut)]
        cindy_list, _ = _all_cindy_sessions(cut, limit=min(25, limit))
        out.extend(cindy_list)
        out.sort(key=lambda s: s["at"], reverse=True)
        out = out[:limit]
        for s in out:
            if s.get("ai") != "Cindy":
                s["folder"] = _cwd_of(s["path"])
                s["first"] = _first_user_line(s["path"])
            s["at"] = datetime.fromtimestamp(s["at"], TZ).strftime("%m-%d %H:%M")
            s.pop("dir", None)
        return [s for s in out if s.get("first")]
    picked = folders(root)
    if not picked:
        return []
    out = []
    claude = Path.home() / ".claude" / "projects"
    if claude.is_dir():
        for f in picked:
            names = {_encoded(f), _encoded(os.path.realpath(f))}   # the folder as typed, and as the system resolves it
            try:
                dirs = [d for d in claude.iterdir() if d.is_dir() and any(d.name == e or d.name.startswith(e + "-") for e in names)]
            except OSError:
                dirs = []
            for d in dirs:
                for log in d.glob("*.jsonl"):
                    try:
                        at = log.stat().st_mtime
                    except OSError:
                        continue
                    if at >= cut:
                        out.append({"ai": "Claude Code", "folder": f, "path": str(log), "at": at})
    codex = Path.home() / ".codex" / "sessions"
    if codex.is_dir():
        try:
            logs = sorted(codex.rglob("*.jsonl"), key=lambda x: x.stat().st_mtime, reverse=True)[:400]
        except OSError:
            logs = []
        for log in logs:
            try:
                at = log.stat().st_mtime
            except OSError:
                continue
            if at < cut:
                break
            cwd = _codex_cwd(log)
            if cwd and allowed(root, cwd, picked):
                out.append({"ai": "Codex", "folder": next(f for f in picked if allowed(root, cwd, [f])), "path": str(log), "at": at})
    out.sort(key=lambda s: s["at"], reverse=True)
    out = out[:limit]
    for s in out:
        s["first"] = _first_user_line(s["path"])
        s["at"] = datetime.fromtimestamp(s["at"], TZ).strftime("%m-%d %H:%M")
    return [s for s in out if s["first"]]

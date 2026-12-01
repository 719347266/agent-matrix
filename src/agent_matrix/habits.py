"""记忆模板：本人每一类交付怎么写，从本人自己的东西里提炼，每一句带出处，AI 做这一类时照着写、小清照着审。

一类一份（需求文档、方案、调研报告、数据汇总、周报……，名字用本人自己的叫法），固定几节：
    结构  必有内容  语气篇幅  依据怎么标  标题  读者  工具
每节若干句，每句写明出处：本人写的哪几份文档、哪几次纠正（退回、要改、聊天里说的）、和别的 AI 对话里交代的话、
会上的原话。只有本人的东西算出处：AI 写的稿（哪怕本人点过通过）、AI 自己说的话，一律不当素材。

存放（和「我的交付物」规格是同一处，不另起一套）：
    state/specs/<类型>.json    模板本身：{kind, like, aliases, needs_prototype, sections{节: [{text, from}]},
                               sources{出处编号: {...}}, examples[...], version, history[...]}；history 记每一版因为什么改了哪一句
    state/specs/<类型>.md      照 json 生成的可读版：交给 AI、小清，记忆页上给本人看、本人可改（改了按句并回 json）
    state/specs/范例/          本人写的范例原文的本机副本（AI 做事时直接读）
和别的记忆的分工：做事通用规矩（经验库）只放不分类型的；按类型的写法只进模板；「关于你」只写人和岗位。

三件事：
    collect   程序按规则找素材：本人是所有者、不是本系统建的飞书文档；本人对 AI 交付的退回 / 要改 / 补充；
              本机 Claude Code、Codex、Gemini、Cindy 对话里本人自己说的话；会上本人的原话；桌面文稿里本人的文件
    apply     提炼作业（drive 的 catalog）交回的 habits.json 校验后写进模板：没出处的句子、拿 AI 稿当范例的，退回重写
    amend     本人以后的一次反馈只改对应类型的对应一节的一句；在对话里说改了哪句，可以撤销（undo），每次都进版本记录

本人两条说法冲突时以哪条为准（decide，见下面「when two things the owner said disagree」）：范围更具体的优先，范围相同
较新的优先，两条都是本人原话又判断不了的标「待本人确认」（conflicts），记忆页提示一次，本人定（choose），可撤销。
"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import re

from . import db as database
from .timeutil import TZ

SECTIONS = ("结构", "必有内容", "语气篇幅", "依据怎么标", "标题", "读者", "动笔前先做", "工具")
SECTION_EN = {"结构": "Structure", "必有内容": "Must include", "语气篇幅": "Tone and length", "依据怎么标": "How sources are cited",
              "标题": "Titles", "读者": "Readers", "动笔前先做": "Before writing", "工具": "Tools"}
SECTION_WORDS = [   # a piece of feedback with no section named: where it most likely belongs (Chinese or English)
    ("动笔前先做", r"先搜|先查|先找|先看|动笔前|写之前|写前|(?i:before (?:you )?(?:write|start)|check .{0,20} first|look up)"),
    ("依据怎么标", r"引用|出处|依据|参考|来源|\[\d|【\d|注明|(?i:citation|cite|footnote|reference|source)"),
    ("标题", r"标题|题目|命名|起名|编号|(?i:title|heading|naming)"),
    ("必有内容", r"原型|线框|画|配图|设计图|示意|玩法|流程|埋点|必须有|要有|缺了|没写|(?i:mock-?up|wireframe|prototype|diagram|must (?:have|include)|missing)"),
    ("结构", r"框架|结构|章节|分几|顺序|先写|背景|目标|验收|大纲|模块|(?i:structure|framework|outline|sections?|order|background|goals?|start with|begin with|open with)"),
    ("读者", r"给谁|读者|老板|研发|开发|测试|设计师|评审|(?i:audience|reader|for my (?:boss|manager)|client|customer)"),
    ("工具", r"飞书|文档里|表格|画板|白板|figma|Figma|放在|知识库|多维表|(?i:google docs?|notion|sheet|slides?|deck|wiki)"),
    ("语气篇幅", r"篇幅|太长|太短|简洁|啰嗦|语气|口吻|术语|大白话|字数|(?i:too long|too short|concise|wordy|tone|jargon|plain)"),
]
SOURCE_ID = re.compile(r"[（(][^（）()]*(?<![A-Za-z0-9])[DTFAMO]\d{1,3}(?![0-9])[^（）()]*[)）]")
# what the owner said outright names its section: that section has to carry it (not just any section citing the words)
SAID_SECTION = {"结构": r"框架|结构|章节|大纲|(?i:framework|structure|outline)", "依据怎么标": r"引用|出处|(?i:citation|footnote)",
                "标题": r"标题|命名|(?i:\btitles?\b)", "必有内容": r"原型|线框|玩法|(?i:wireframe|mock-?up|prototype)"}
KINDS = {   # the built-in kinds and the words their documents are searched by: a fallback, the owner's own kinds come first
    "需求文档": ("需求", "PRD", "需求文档", "requirements", "spec"), "方案": ("方案", "规划", "proposal", "plan"),
    "调研报告": ("调研", "竞品", "分析报告", "research", "analysis"), "数据汇总": ("数据", "报表", "盘点", "report", "dashboard"),
    "周报": ("周报", "复盘", "月报", "weekly", "retro"), "会议材料": ("评审材料", "汇报", "deck", "review"),
    "验收清单": ("验收", "测试用例", "checklist"),
}
ROLE_KINDS = [   # the role (关于你) → the kinds people in it usually hand in, searched for when it is theirs
    (r"销售|商务|客户经理|(?i:sales|account (?:manager|executive)|\bbd\b|business development)",
     {"报价单": ("报价", "quote", "pricing"), "客户方案": ("客户方案", "proposal", "solution"), "跟进记录": ("跟进", "follow-up", "call notes")}),
    (r"设计|视觉|交互|(?i:design|\bux\b|\bui\b)",
     {"设计说明": ("设计说明", "design spec", "design doc"), "设计走查": ("走查", "design review", "qa")}),
    (r"研发|开发|工程师|技术|(?i:engineer|developer|\bdev\b|tech lead)",
     {"技术方案": ("技术方案", "design doc", "rfc"), "评审意见": ("评审", "code review", "review notes")}),
    (r"运营|市场|增长|(?i:operations|marketing|growth|community)",
     {"活动方案": ("活动方案", "campaign"), "运营复盘": ("复盘", "retro", "post-mortem")}),
    (r"行政|财务|人事|(?i:admin|finance|\bhr\b|accounting)",
     {"预算说明": ("预算", "budget"), "通知公告": ("通知", "announcement", "policy")}),
]


def role_kinds(role):
    """The kinds usual for this role ({kind: search words}); {} when the role says nothing."""
    out = {}
    for pattern, kinds_ in ROLE_KINDS:
        if re.search(pattern, str(role or "")):
            out.update(kinds_)
    return out
DOC_WORDS = re.compile(r"需求|PRD|prd|文档|方案|调研|周报|月报|复盘|报告|原型|线框|验收|标题|结构|框架|格式|引用|出处|写法|模板|章节|小标题|排版|篇幅|"
                       r"报价|走查|说明|(?i:\b(?:doc|document|spec|proposal|report|deck|quote|template|format|outline|structure|"
                       r"section|heading|title|citation|wireframe|mock-?up|draft|memo|brief)s?\b)")
SAYS_HOW = re.compile(r"要|别|不要|不用|应该|按|照|改成|写成|加上|去掉|必须|格式|框架|结构|标题|引用|原型|画|太|不对|不是|"
                      r"(?i:\b(?:should|must|always|never|don'?t|do not|please use|use|write it|instead|too|wrong|follow|"
                      r"wants?|prefers?|likes?|start with|end with|keep)\b)")
NOT_OWNER = re.compile(r"\[From Orca|Orca Lead|<system-reminder>|This session is being continued|结果\.json|交付\.md|超级清单|小清|"
                       r"你是本人的 AI 员工|本轮调用|<environment_context>|<user_instructions>|^\s*#|^\s*<|^\s*\[Schedule\]|"
                       r"^\s*Base directory for this skill|^\s*Caveat:|\[Request interrupted|^\s*\[客户端说明\]")
CLIENT_NOTE = re.compile(r"\[客户端说明\].*|<cindy-[a-z-]+>.*", re.S)   # what a chat app appends to every message: not the owner's words
AUTO_DOC = re.compile(r"^(智能纪要|文字记录|我的笔记)[：:]")
TASKY = re.compile(r"^(备材料|撰写|编写|起草|整理|准备|输出|写一份|帮我写|#\d+|(?i:write|draft|prepare|create) (?:a |an |the )?)")
TOKEN = re.compile(r"/(?:docx|docs|wiki)/([A-Za-z0-9]{16,})")
OWNER_GIVEN = {"你换了交付链接", "你加的交付"}   # deliverable versions the owner pointed at by hand: theirs, not the AI's
MIN_DOCS = 2
MAX_DOCS = 10


def _now():
    return datetime.now(TZ)


def _one(value):
    return value[0] if isinstance(value, list) and value else value


def _clip(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def folder(root):
    from .specs import folder as specs_folder
    return specs_folder(root)


def _cindy_db(home=None):
    """Cindy's local database (its conversations with the owner), or None."""
    found = sorted((Path(home or Path.home()) / "Library/Application Support/Cindy").glob("cindy-*.db"))
    return found[0] if found else None


def _json_path(root, kind):
    from .specs import _path
    return _path(root, kind, ".json")


# ---- the template itself ---------------------------------------------------------------------------------------------

def load(root, kind):
    """The template of one kind ({} when none)."""
    try:
        data = json.loads(_json_path(root, kind).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def kinds(root):
    """The kinds that have a template (the owner's own names)."""
    f = folder(root)
    out = []
    for p in sorted(f.glob("*.json")) if f.is_dir() else []:
        data = load(root, p.stem)
        if data.get("sections"):
            out.append(p.stem)
    return out


def resolve(root, kind):
    """The owner's own kind a kind of work is: its own template, one that says it is also called that, or the one closest
    to the built-in kind. "" stays ""."""
    kind = str(kind or "").strip()
    if not kind:
        return ""
    have = kinds(root)
    if kind in have:
        return kind
    for k in have:
        data = load(root, k)
        if kind in (data.get("aliases") or []) or data.get("like") == kind:
            return k
    from . import specs
    if specs.text(root, kind):
        return kind
    guessed = specs.guess(kind)
    for k in have:
        if guessed and load(root, k).get("like") == guessed:
            return k
    return kind


def source_label_en(src):
    """The same, for an owner who writes in English."""
    t, at, title = src.get("type"), str(src.get("at") or "")[5:10], src.get("title") or ""
    return {"doc": f"“{title}”", "file": f"local file “{title}”", "team": f"team {'example' if src.get('via') else 'guide'} “{title}”",
            "ai_memory": f"your {src.get('app') or 'AI'} {src.get('what') or 'memory'} “{title}”",
            "feedback": f"your correction{' on ' + src['item'] if src.get('item') else ''} ({at})",
            "ai_chat": f"what you told {src.get('app') or 'an AI'} ({at})", "meeting": f"what you said in “{_clip(title, 24)}”",
            "owner": f"your edit ({at})"}.get(t, "you")


def source_label(src):
    """「《纸月｜推送召回｜需求》」「本人 12-01 对 #176 的纠正」「本人在 Claude Code 里说的（11-28）」"""
    t, at = src.get("type"), str(src.get("at") or "")[5:10]
    if t == "doc":
        return f"《{src.get('title') or '本人的文档'}》"
    if t == "file":
        return f"本机文件《{src.get('title')}》"
    if t == "ai_memory":
        return f"本人在 {src.get('app') or 'AI'} 的{AI_TYPE.get(src.get('what'), '记忆')}《{src.get('title')}》"
    if t == "team":
        return f"团队{'范例' if src.get('via') else '规范'}《{src.get('title')}》"
    if t == "feedback":
        return f"本人 {at} " + (f"对 {src['item']} 的" if src.get("item") else "") + ("纠正" if src.get("verdict") != "通过" else "评价")
    if t == "ai_chat":
        return f"本人在 {src.get('app') or 'AI'} 里交代的（{at}）"
    if t == "meeting":
        return f"本人在「{_clip(src.get('title'), 18)}」会上说的"
    if t == "owner":
        return f"本人改的（{at}）"
    return "本人"


def _from_text(data, ids):
    label = source_label_en if data.get("lang") == "en" else source_label
    labels = list(dict.fromkeys(label(data.get("sources", {}).get(i) or {}) for i in ids if i in (data.get("sources") or {})))
    if data.get("lang") == "en":
        return "; ".join(labels[:4]) + (" and more" if len(labels) > 4 else "")
    return "；".join(labels[:4]) + ("等" if len(labels) > 4 else "")


def render(data, project=None):
    """The readable template: what AI and 小清 read, and what the owner sees and edits. A sentence for one project (or
    product line) only starts with 〔its name〕; given a project, only the shared sentences and that project's."""
    out = []
    en = data.get("lang") == "en"
    for name in SECTIONS:
        lines = [l for l in (data.get("sections") or {}).get(name) or []
                 if project is None or in_scope(l.get("scope"), project) and not _yields(l, project)]
        if not lines:
            continue
        out.append(f"## {SECTION_EN[name] if en else name}")
        for line in lines:
            where = _from_text(data, line.get("from") or [])
            scope = f"〔{line['scope']}〕" if line.get("scope") and project is None else ""
            pending = (" (to confirm)" if en else "（待本人确认）") if line.get("pending") else ""
            if line.get("yields_to") and project is None:
                pending += (" (except " + "".join(f"[{x}]" for x in line["yields_to"]) + ")") if en else \
                    ("（" + "".join(f"〔{x}〕" for x in line["yields_to"]) + "除外）")
            out.append(f"- {scope}{line['text']}{pending}" + ((f" (from {where})" if en else f"（来自{where}）") if where else ""))
        out.append("")
    if data.get("examples"):
        out.append("## Examples" if en else "## 范例")
        for x in data["examples"]:
            out.append(f"- 《{x.get('title')}》" + (f" {x['url']}" if x.get("url") else ""))
        out.append("")
    if data.get("team"):
        out.append("## Team guides (a supplement: where they differ from what you said or wrote, yours wins)" if en else f"## {TEAM_HEAD}")
        for x in data["team"]:
            out.append(f"- 《{x.get('title')}》" + (f" {x['url']}" if x.get("url") else ""))
        out.append("")
    return "\n".join(out).strip()


TEAM_HEAD = "团队规范（补充：和本人说的、本人写的冲突时，以本人为准）"


FROM = re.compile(r"（来自(?:[^（）]|（[^（）]*）)*）\s*$|\s\(from .*\)\s*$")   # a source label may hold its own （12-01）


def in_scope(scope, project):
    """Does a sentence for this scope (a project or product line, "" for all) hold for this project?"""
    if not scope or not project:
        return not scope or project == ""
    short = re.split(r"[\s｜|/·]+", str(project))[0]
    return scope in str(project) or (len(short) >= 2 and short in scope)


SCOPE = re.compile(r"^〔([^〕]{1,20})〕")


def parse(md):
    """{节: [句]} from an edited readable template (the 「（来自…）」 tails dropped; a 〔project〕 head kept)."""
    out, current = {}, None
    by_en = {v.lower(): k for k, v in SECTION_EN.items()}
    for line in str(md or "").splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            name = m.group(1)
            current = name if name in SECTIONS else by_en.get(name.lower())
            if current:
                out.setdefault(current, [])
            continue
        if current and re.match(r"^\s*[-*\d]", line):
            text = PENDING_TAIL.sub("", FROM.sub("", re.sub(r"^\s*(?:[-*]|\d+[.、])\s*(?:\[[ x]\]\s*)?", "", line))).strip()
            if text:
                out[current].append(text)
    return out


def _similar(a, b):
    from .textmatch import similarity
    return similarity(a, b)


def _write(root, kind, data, *, by):
    """Template json + its readable copy + the spec meta the rest of the app reads."""
    from . import specs
    folder(root).mkdir(parents=True, exist_ok=True)
    data["kind"] = kind
    _json_path(root, kind).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    specs._path(root, kind).write_text(render(data) + "\n", encoding="utf-8")
    meta = specs._meta(root, kind)
    examples = [{"title": x.get("title"), "url": x.get("url") or "", "path": x.get("path") or ""} for x in data.get("examples") or []]
    specs._set_meta(root, kind, by=by if meta.get("by") != "本人" or by == "本人" else "本人", like=data.get("like") or meta.get("like") or "",
                    examples=examples, formed=meta.get("formed") or _now().isoformat(timespec="seconds"),
                    template=True, needs_prototype=bool(data.get("needs_prototype")))


def _version(data, entry):
    data["version"] = int(data.get("version") or 0) + 1
    data.setdefault("history", []).append({"v": data["version"], "at": _now().isoformat(timespec="seconds"), **entry})
    return data["version"]


def amend(root, kind, section, new, *, old=None, why="", source=None, by="反馈", scope=""):
    """One piece of feedback changes one sentence in one section: replaces the sentence it is about (old, or the closest
    one), or adds a sentence. The rest of the template is untouched. Returns {kind, section, before, after, v} or None
    when it was already said.

    The newer word wins only within its own scope (decide): a sentence for one project is not replaced by a correction
    for everything (the new one is added beside it, and that project keeps its own); a 待本人确认 the new sentence is
    about is settled by it (newer, the owner's own words), its other sentences go."""
    kind = resolve(root, kind) or kind
    section = section if section in SECTIONS else section_of(new)
    new = " ".join(str(new or "").split()).strip("- ")
    scope = " ".join(str(scope or "").split())[:20]
    if not new:
        return None
    data = load(root, kind) or {"like": _like(kind), "aliases": [], "sections": {}, "sources": {}, "examples": [], "history": []}
    lines = data.setdefault("sections", {}).setdefault(section, [])
    sid = None
    if source:
        sid = _add_source(data, source)
    target = None
    if old:
        target = max(lines, key=lambda l: _similar(l["text"], old), default=None)
        if target is not None and _similar(target["text"], old) < 0.5:
            target = None
    if target is None:
        near = max(lines, key=lambda l: _similar(l["text"], new), default=None)
        if near is not None and _similar(near["text"], new) >= 0.85 and (near.get("scope") or "") == scope:
            return None   # said already
        if near is not None and _similar(near["text"], new) >= 0.5:
            target = near
    beside = None
    if target is not None and (target.get("scope") or "") != scope:
        beside, target = target, None   # another scope: a project's sentence holds for that project, the general one for the rest; side by side
    before = target["text"] if target else None
    snapshot = _snapshot(lines)
    settled, yielded = [], False
    if target is not None:
        cid = target.pop("pending", None)
        if cid:   # the owner's newer word on a 待本人确认: it decides it
            settled = [l for l in lines if l is not target and l.get("pending") == cid]
            data["sections"][section] = lines = [l for l in lines if l not in settled]
        target["text"] = new
        target["from"] = list(dict.fromkeys([*(target.get("from") or []), *([sid] if sid else [])]))
    else:
        lines.append({"text": new, "from": [sid] if sid else [], **({"scope": scope} if scope else {})})
        if beside is not None and not (scope and beside.get("scope")):   # general beside a project's own: it gives way there
            narrow, broad = (beside, lines[-1]) if beside.get("scope") else (lines[-1], beside)
            _yield(broad, narrow.get("scope"))
            yielded = True
    change = {"section": section, "before": before, "after": new}
    if settled or yielded:   # more than one sentence changed: 撤销 puts the whole section back
        change["lines"] = {"before": snapshot, "after": _snapshot(lines)}
        change["before"] = "\n".join([before or "", *[l["text"] for l in settled]]).strip()
    v = _version(data, {"by": by, "why": _clip(why, 200), "source": sid, "changes": [change]})
    _write(root, kind, data, by="habits")
    return {"kind": kind, "section": section, "before": before, "after": new, "v": v, "settled": [l["text"] for l in settled]}


def undo(root, kind, v):
    """Take back what version v changed (the sentences still as it left them). Returns the new version, or None."""
    data = load(root, kind)
    entry = next((h for h in data.get("history") or [] if h.get("v") == int(v)), None)
    if not entry or entry.get("undone") or entry.get("undoes"):
        return None
    back = []
    for change in reversed(entry.get("changes") or []):
        lines = data.setdefault("sections", {}).setdefault(change["section"], [])
        whole = change.get("lines")
        if whole:   # a distilled section: back to what it was, unless it has been changed since
            if [l["text"] for l in lines] != [l["text"] for l in whole["after"]]:
                continue
            data["sections"][change["section"]] = [dict(l) for l in whole["before"]]
            back.append({"section": change["section"], "before": change.get("after"), "after": change.get("before"),
                         "lines": {"before": whole["after"], "after": whole["before"]}})
            continue
        at = next((l for l in lines if l["text"] == change["after"]), None)
        if at is None:
            continue
        if change.get("before"):
            at["text"] = change["before"]
        else:
            lines.remove(at)
        back.append({"section": change["section"], "before": change["after"], "after": change.get("before")})
    data["sections"] = {k: l for k, l in data.get("sections", {}).items() if l}
    entry["undone"] = True
    new = _version(data, {"by": "本人", "why": f"撤销了第 {entry['v']} 版的修改", "undoes": entry["v"], "changes": back})
    from . import specs
    retired = entry.get("retired") or []
    data["aliases"] = [a for a in data.get("aliases") or [] if a not in {r["kind"] for r in retired}]
    if not data["sections"]:   # nothing left of it (the first distillation taken back): no template for this kind
        for suffix in (".json", ".md"):
            specs._path(root, kind, suffix).unlink(missing_ok=True)
        specs._set_meta(root, kind, template=False, by="")
    else:
        _write(root, kind, data, by=("本人" if _owned(root, kind) else "habits"))
    for r in retired:   # the specs it had taken the place of, as they were
        if r["kind"] == kind and data["sections"]:
            continue
        specs._path(root, r["kind"]).write_text(r["text"] + "\n", encoding="utf-8")
        specs._set_meta(root, r["kind"], **{**(r.get("meta") or {}), "replaced_by": "", "template": False})
    return new


def _owned(root, kind):
    from . import specs
    return specs._meta(root, kind).get("by") == "本人"


def owner_edit(root, kind, md):
    """The owner edited the readable template: their sentences replace the section's, the sources of unchanged sentences
    stay, new ones are 「本人改的」. One version for the whole edit. False when this kind has no template (or the text is
    not one): specs.save keeps it as written."""
    data = load(root, kind)
    if not data:
        return False
    edited = parse(md)
    if not edited:
        return False
    sid = _add_source(data, {"type": "owner", "at": _now().isoformat(timespec="seconds")})
    changes = []
    for name in SECTIONS:
        if name not in edited:
            continue
        old = data.setdefault("sections", {}).get(name) or []
        by_text = {l["text"]: l for l in old}
        kept = []
        for text in edited[name]:
            m = SCOPE.match(text)
            scope, text = (m.group(1), text[m.end():].strip()) if m else ("", text)
            if any(k["text"] == text and (k.get("scope") or "") == scope for k in kept):
                continue   # the same sentence twice in one section: once
            line = dict(by_text.get(text) or {"text": text, "from": [sid]})
            if scope:
                line["scope"] = scope
            else:
                line.pop("scope", None)
            kept.append(line)
        before, after = [l["text"] for l in old], [l["text"] for l in kept]
        if before != after:
            gone = [t for t in before if t not in after]
            added = [t for t in after if t not in before]
            for i in range(max(len(gone), len(added))):
                changes.append({"section": name, "before": gone[i] if i < len(gone) else None, "after": added[i] if i < len(added) else None})
            if not gone and not added:   # only the order, or a sentence that was there twice: 撤销 puts the section back
                changes.append({"section": name, "before": "\n".join(before), "after": "\n".join(after),
                                "lines": {"before": _snapshot(old), "after": _snapshot(kept)}})
        data["sections"][name] = kept
    if changes:
        _version(data, {"by": "本人", "why": "你在记忆页上改了模板", "changes": changes})
        _write(root, kind, data, by="本人")
    from . import specs
    specs._set_meta(root, kind, reviewed=_now().isoformat(timespec="seconds"), by="本人")
    return True


def _add_source(data, src):
    sources = data.setdefault("sources", {})
    for k, v in sources.items():   # the same thing named twice is one source
        if v.get("type") == src.get("type") and (v.get("url") and v.get("url") == src.get("url") or
                                                 v.get("text") and v.get("text") == src.get("text") and v.get("at") == src.get("at")):
            return k
    prefix = {"doc": "D", "file": "D", "team": "T", "feedback": "F", "ai_chat": "A", "ai_memory": "R", "meeting": "M",
              "owner": "O"}.get(src.get("type"), "S")
    n = 1 + max([int(k[1:]) for k in sources if k[1:].isdigit() and k[0] == prefix] or [0])
    sources[f"{prefix}{n}"] = {k: v for k, v in src.items() if v not in (None, "")}
    return f"{prefix}{n}"


def _like(kind):
    from . import specs
    return kind if kind in specs.TYPES else specs.guess(kind)


def section_of(text):
    """Which section a piece of feedback is about, by its words (结构 when nothing fits): the one named first, as a
    sentence names its subject first (「验收逐条编号」 is about the acceptance list, not about titles)."""
    text = str(text or "")
    found = [(m.start(), i, name) for i, (name, pattern) in enumerate(SECTION_WORDS) for m in [re.search(pattern, text)] if m]
    return min(found)[2] if found else "结构"


# ---- when two things the owner said disagree ------------------------------------------------------------------------
# One rule everywhere (templates, the owner's other AIs' project memory, what they say on an item; the AI doing the work
# and 小清 checking it are told the same words):
#   1. the narrower scope holds: this item only > this project > the owner in general;
#   2. the same scope: the newer holds;
#   3. both the owner's own words and still undecided: neither is picked; both stay, marked 待本人确认, and the memory
#      page says so once.

PRECEDENCE = ("本人的两条说法冲突时以哪条为准：① 作用范围更具体的为准（只这件事的 > 这个项目的 > 个人通用的写法）；"
              "② 范围相同，较新的为准；③ 两条都是本人原话、又判断不了的，不要自己挑：照更贴这件事的一种做，在结果里写出两句请本人定。")
PRECEDENCE_EN = ("When two things the owner said disagree: (1) the narrower scope wins (this item only > this project > the "
                 "owner's general way); (2) the same scope: the newer wins; (3) both in the owner's own words and still "
                 "undecided: do not pick one silently; follow the one that fits this item and name both in the result for the owner to decide.")
SCOPE_RANK = {"item": 3, "project": 2, "personal": 1}
SAID_TYPES = ("feedback", "ai_chat", "meeting", "owner")   # the owner's own words (原话), not read off a document
PENDING = "待本人确认"
PENDING_TAIL = re.compile(r"(?:\s*(?:（待本人确认）|\(to confirm\)|（(?:〔[^〕]{1,20}〕)+除外）|\(except (?:\[[^\]]{1,20}\])+\)))+\s*$")


def _rank(scope):
    """item / project / personal; a project's or product line's name is project level, "" is the owner in general."""
    s = str(scope or "").strip()
    return SCOPE_RANK.get(s, SCOPE_RANK["project"] if s else SCOPE_RANK["personal"])


def _moment(at):
    """(day, exact time or None) of a source's time; None when it has none. Most sources only know their day."""
    from datetime import date
    s = str(at or "").strip()
    if not s:
        return None
    try:
        if len(s) <= 10:
            return date.fromisoformat(s[:10]), None
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        t = (t if t.tzinfo else t.replace(tzinfo=TZ)).astimezone(TZ)
        return t.date(), t
    except ValueError:
        return None


def _newer(a, b):
    """1 when a is newer, -1 when b is, 0 when it cannot be told (a time missing, or the same day without the hour)."""
    ta, tb = _moment(a), _moment(b)
    if not ta or not tb:
        return 0
    if ta[0] != tb[0]:
        return 1 if ta[0] > tb[0] else -1
    if ta[1] and tb[1] and ta[1] != tb[1]:
        return 1 if ta[1] > tb[1] else -1
    return 0


def decide(a, b):
    """Which of two things the owner said holds, by the rule. a, b: {scope, at, said} (scope "item" / "project" or a
    project's name / "" for everything; at its time; said: in the owner's own words). Returns {"keep": "a" | "b" | None,
    "why": …}; keep None is 待本人确认."""
    ra, rb = _rank(a.get("scope")), _rank(b.get("scope"))
    if ra != rb:
        return {"keep": "a" if ra > rb else "b", "why": "作用范围更具体的为准"}
    newer = _newer(a.get("at"), b.get("at"))
    if newer:
        return {"keep": "a" if newer > 0 else "b", "why": "范围相同，较新的为准"}
    if bool(a.get("said")) != bool(b.get("said")):   # not both the owner's own words: the said one over the one read off a document
        return {"keep": "a" if a.get("said") else "b", "why": "分不出先后，以本人原话为准"}
    return {"keep": None, "why": PENDING}


def claim(data, line):
    """A template sentence as decide() reads it: its scope, its newest source's time, whether the owner said it."""
    srcs = [(data.get("sources") or {}).get(i) or {} for i in line.get("from") or []]
    times = [s.get("at") for s in srcs if _moment(s.get("at"))]
    newest = max(times, key=lambda t: (_moment(t)[0], _moment(t)[1] or datetime.min.replace(tzinfo=TZ)), default="")
    return {"scope": line.get("scope") or "", "at": newest, "said": any(s.get("type") in SAID_TYPES for s in srcs)}


def conflicts(data):
    """The open 待本人确认 of a template: [{id, section, lines: [text, …], told}]. One is open while at least two of its
    sentences are still there (an edit or an undo that takes one away closes it; an undo that brings it back reopens it)."""
    out = []
    for c in data.get("conflicts") or []:
        lines = [l["text"] for l in (data.get("sections") or {}).get(c.get("section")) or [] if l.get("pending") == c.get("id")]
        if len(lines) >= 2:
            out.append({"id": c["id"], "section": c["section"], "lines": lines, "told": bool(c.get("told")), "at": c.get("at") or ""})
    return out


def _open_conflict(data, section, lines):
    """Mark these sentences of one section 待本人确认 as one conflict. Returns its id."""
    known = data.setdefault("conflicts", [])
    cid = f"C{1 + max([int(str(c.get('id'))[1:]) for c in known if str(c.get('id', ''))[1:].isdigit()] or [0])}"
    known.append({"id": cid, "section": section, "at": _now().isoformat(timespec="seconds"), "told": False})
    for l in lines:
        l["pending"] = cid
    return cid


def settle(data, section, a, b, lines=None):
    """Two sentences of one section that disagree (line dicts {text, from, scope?}), settled by the rule: the one that
    loses leaves the section, or both stay marked 待本人确认. A sentence already there that says the same as one of them is
    that one (its sources joined). lines: the section's lines to settle in (default: the template's own). Returns
    (the section's lines, what happened in words)."""
    if lines is None:
        lines = data.setdefault("sections", {}).setdefault(section, [])
    placed = []
    for x in (a, b):
        same = next((l for l in lines if (l.get("scope") or "") == (x.get("scope") or "") and
                     (l["text"] == x["text"] or _similar(l["text"], x["text"]) >= 0.85)), None)
        if same is None:
            same = dict(x)
            lines.append(same)
        else:
            same["from"] = list(dict.fromkeys([*(same.get("from") or []), *(x.get("from") or [])]))
        placed.append(same)
    a, b = placed
    if a is b or (a.get("scope") and b.get("scope") and a["scope"] != b["scope"]):
        return lines, ""   # two projects' own ways: each holds in its own project
    if _rank(a.get("scope")) != _rank(b.get("scope")):   # the narrower holds where it is for; the general one everywhere else
        narrow, broad = (a, b) if _rank(a.get("scope")) > _rank(b.get("scope")) else (b, a)
        _yield(broad, narrow["scope"])
        return lines, f"「{_clip(broad['text'], 30)}」和〔{narrow['scope']}〕的「{_clip(narrow['text'], 30)}」冲突：作用范围更具体的为准，〔{narrow['scope']}〕照它自己的，其余照通用的"
    verdict = decide(claim(data, a), claim(data, b))
    if verdict["keep"] is None:
        _open_conflict(data, section, [a, b])
        return lines, f"「{_clip(a['text'], 30)}」和「{_clip(b['text'], 30)}」冲突、分不出以哪条为准：两句都留着，标为待本人确认"
    keep, drop = (a, b) if verdict["keep"] == "a" else (b, a)
    lines.remove(drop)
    keep.pop("pending", None)
    return lines, f"「{_clip(drop['text'], 30)}」和「{_clip(keep['text'], 30)}」冲突，{verdict['why']}，留后一句"


def _snapshot(lines):
    return [{**l, **({"yields_to": list(l["yields_to"])} if l.get("yields_to") else {})} for l in lines]


def _yield(line, scope):
    """A general sentence that a project's own says otherwise about: it holds everywhere but there."""
    if scope and scope not in (line.get("yields_to") or []):
        line["yields_to"] = [*(line.get("yields_to") or []), scope]


def _yields(line, project):
    """Does this general sentence give way to the project's own in this project?"""
    return bool(project) and any(in_scope(s, project) for s in line.get("yields_to") or [])


def choose(root, kind, cid, keep):
    """The owner settles one 待本人确认: keep is the index of the sentence that holds (the others go), or "both" (they do
    not really disagree: both stay, unmarked). One version, undone like any other. Returns the version, or None."""
    data = load(root, kind)
    c = next((x for x in conflicts(data) if x["id"] == cid), None)
    if not c:
        return None
    lines = data["sections"][c["section"]]
    before = _snapshot(lines)
    mine = [l for l in lines if l.get("pending") == cid]
    if keep == "both":
        for l in mine:
            l.pop("pending", None)
        why, gone = "你看过了，这几句不冲突，都留着", []
    else:
        try:
            kept = mine[int(keep)]
        except (ValueError, IndexError, TypeError):
            return None
        gone = [l for l in mine if l is not kept]
        data["sections"][c["section"]] = [l for l in lines if l not in gone]
        kept.pop("pending", None)
        why = f"你定了：以「{_clip(kept['text'], 40)}」为准"
    after = data["sections"][c["section"]]
    changes = [{"section": c["section"], "before": "\n".join(l["text"] for l in gone) or None,
                "after": None if gone else "\n".join(l["text"] for l in mine), "lines": {"before": before, "after": _snapshot(after)}}]
    v = _version(data, {"by": "本人", "why": why, "changes": changes})
    _write(root, kind, data, by="本人" if _owned(root, kind) else "habits")
    return v


def seen_conflicts(root, kind, ids):
    """The memory page showed these 待本人确认: they are not announced again (they stay marked in the template)."""
    data = load(root, kind)
    hit = False
    for c in data.get("conflicts") or []:
        if c.get("id") in ids and not c.get("told"):
            c["told"] = True
            hit = True
    if hit:
        _json_path(root, kind).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return hit


def dedupe(root, kind, *, why="同一节里同一句写了两遍，留一句，出处合在一起"):
    """The same sentence twice in one section (the same scope): one stays, with the sources of both. One version that
    撤销 puts back. Returns {kind, v, removed: [(section, text)]} or None when there is nothing twice."""
    data = load(root, kind)
    changes, removed = [], []
    for name, lines in list((data.get("sections") or {}).items()):
        kept = []
        for l in lines:
            twin = next((k for k in kept if (k.get("scope") or "") == (l.get("scope") or "") and
                         (k["text"] == l["text"] or _similar(k["text"], l["text"]) >= 0.95)), None)
            if twin is None:
                kept.append(dict(l))
                continue
            twin["from"] = list(dict.fromkeys([*(twin.get("from") or []), *(l.get("from") or [])]))
            removed.append((name, l["text"]))
        if len(kept) != len(lines):
            changes.append({"section": name, "before": "\n".join(l["text"] for l in lines), "after": "\n".join(l["text"] for l in kept),
                            "lines": {"before": _snapshot(lines), "after": _snapshot(kept)}})
            data["sections"][name] = kept
    if not changes:
        return None
    v = _version(data, {"by": "整理", "why": why, "changes": changes})
    _write(root, kind, data, by="本人" if _owned(root, kind) else "habits")
    return {"kind": kind, "v": v, "removed": removed}


# ---- where the owner's own things are -------------------------------------------------------------------------------

def _first_ai_day(root):
    """When this system began writing for the owner (its first recorded write); None when it never did."""
    try:
        s = database.read(Path(root) / "state/state.db")
        try:
            at = s.execute("SELECT min(at) FROM operations").fetchone()[0]
        finally:
            s.close()
    except Exception:
        at = None
    return str(at)[:10] if at else None


def system_made(root):
    """(doc tokens this system created or an AI delivered, normalized titles of the items AI worked on): what is not the
    owner's own writing even though Feishu says the owner owns it (the AI writes as the owner)."""
    tokens, titles = set(), set()
    root = Path(root)
    try:
        s = database.read(root / "state/state.db")
        try:
            for (receipt,) in s.execute("SELECT receipt FROM operations WHERE receipt LIKE '%/docx/%' OR receipt LIKE '%/wiki/%'"):
                tokens |= set(TOKEN.findall(receipt or ""))
        finally:
            s.close()
    except Exception:
        pass
    try:
        x = database.read(root / "state/xinxiang.db")
        try:
            for (url,) in x.execute("SELECT url FROM messages WHERE sender IN ('ai','system') AND url IS NOT NULL"):
                tokens |= set(TOKEN.findall(url or ""))
            for url, summary in x.execute("SELECT url, summary FROM deliverables WHERE url IS NOT NULL"):
                if (summary or "") not in OWNER_GIVEN:
                    tokens |= set(TOKEN.findall(url or ""))
        finally:
            x.close()
    except Exception:
        pass
    try:
        from . import itemstore
        for r in itemstore.rows(root):
            if "AI" in str(r.get("执行方")):
                titles.add(_norm(_one(r.get("标题"))))
    except Exception:
        pass
    return tokens, {t for t in titles if len(t) >= 4}


def _norm(title):
    return re.sub(r"^(备材料|撰写|编写|起草|整理|准备|输出)[：:]?|[\s｜|：:，,。.（）()【】\[\]#]", "", str(title or ""))


def ai_made(title, token, created, made, first_ai_day):
    """Is this doc the AI's (or not the owner's writing at all), though the owner owns it?"""
    tokens, titles = made
    if token in tokens or AUTO_DOC.search(title or ""):
        return True
    after = bool(first_ai_day) and str(created or "")[:10] >= first_ai_day
    if after and TASKY.search(title or ""):
        return True
    t = _norm(title)
    return after and any(t and (t == x or (len(x) >= 6 and x in t)) for x in titles)


def kind_of_title(root, title):
    """The kind a document is, by its title: one of the owner's template kinds (or their other names), else built-in."""
    from . import specs
    for k in kinds(root):
        data = load(root, k)
        if any(w and w in str(title or "") for w in [k, *(data.get("aliases") or [])]):
            return k
    return specs.guess(title)


def _clean_doc(md):
    md = re.sub(r'<cite type="user"[^>]*user-name="([^"]+)"[^>]*></cite>', r"@\1", md or "")
    md = re.sub(r"!\[[^\]]{30,}\]\(", "![图](", md)   # long image descriptions say little; the image is still counted
    md = re.sub(r"<title>(.*?)</title>", r"# \1", md)
    return md.strip()


def ai_since(home=None):
    """The first day the owner used an AI on this computer (Cindy, Claude Code, Codex): documents from before it are surely
    their own writing; later ones may have had an AI's hand in them (still theirs if they own and kept them)."""
    home = Path(home or Path.home())
    days = []
    try:
        path = _cindy_db(home)
        if path:
            db = database.read(path)
            try:
                first = db.execute("SELECT min(created_at) FROM sessions").fetchone()[0]
            finally:
                db.close()
            if first:
                days.append(datetime.fromtimestamp(int(first) / 1000, TZ).date().isoformat())
    except Exception:
        pass
    for base, pattern in ((home / ".claude" / "projects", "*/*.jsonl"), (home / ".codex" / "sessions", "**/*.jsonl")):
        try:
            stamps = [p.stat().st_mtime for p in base.glob(pattern)]
        except OSError:
            stamps = []
        if stamps:
            days.append(datetime.fromtimestamp(min(stamps), TZ).date().isoformat())
    return min(days) if days else None


def feishu_docs(root, client, owner_id, *, queries, made, first_ai_day, fetch_limit=MAX_DOCS, before_ai=None):
    """The owner's own Feishu documents by kind: [{type: doc, title, url, token, at, kind, text, images}]."""
    from .models import MatrixError
    found = {}
    for kind, words in queries.items():
        for q in words:
            try:
                data = client._exec(["docs", "+search", "--query", q, "--page-size", "20", "--as", "user", "--format", "json"])
            except MatrixError:
                continue
            for r in data.get("results") or []:
                m = r.get("result_meta") or {}
                title = re.sub(r"<[^>]+>", "", r.get("title_highlighted") or m.get("title") or "")
                token = m.get("token") or ""
                if (m.get("owner_id") != owner_id or str(m.get("doc_types") or "").upper() not in ("DOCX", "DOC") or not token
                        or token in found or _doc_token(m) in made[0] or ai_made(title, token, m.get("create_time_iso"), made, first_ai_day)):
                    continue
                k = kind_of_title(root, title) or kind
                found[token] = {"type": "doc", "title": title, "url": m.get("url"), "token": token,
                                "at": (m.get("create_time_iso") or "")[:10], "updated": (m.get("update_time_iso") or "")[:10], "kind": k}
    out = []
    for d in found.values():
        d["era"] = "用 AI 之前" if before_ai and d["at"] and d["at"] < before_ai else "用 AI 之后"
    for kind in {d["kind"] for d in found.values()}:
        docs = sorted((d for d in found.values() if d["kind"] == kind),
                      key=lambda d: ("模板" in d["title"], d["era"] == "用 AI 之前", d["updated"]), reverse=True)
        for d in docs[:fetch_limit]:
            try:
                got = client._exec(["docs", "+fetch", "--doc", d["url"], "--doc-format", "markdown", "--as", "user"])
            except MatrixError:
                continue
            doc = got.get("document") or got
            text = _clean_doc(doc.get("content") or doc.get("markdown") or "")
            if len(text) < 200 and "模板" not in d["title"]:
                continue
            out.append({**d, "text": text[:15000], "images": len(re.findall(r"!\[|<image|<img", text))})
    return out


GUIDE = re.compile(r"模板|规范|范例|样例|示例|索引|目录|指南")
HUB = re.compile(r"规范|索引|目录")   # a page that points at the team's documents: examples are often only found from here
DOC_LINK = re.compile(r"\[([^\]\n]{2,80})\]\((https://[^)\s]+?/(?:docx|wiki)/([A-Za-z0-9]{16,}))[^)\s]*\)")
TEAM_LIMIT, TEAM_FOLLOW = 8, 6


def team_docs(root, client, *, kinds_, made, limit=TEAM_LIMIT, follow=TEAM_FOLLOW):
    """The team's own templates, specs and examples in Feishu, whoever wrote them: searched by 模板 / 规范 / 范例 and
    「<kind>模板」, then followed from the specs, indexes and catalogues among them (an example is often linked only
    there, a search does not find it). [{type: team, title, url, token, at, by, kind, text, via}]."""
    from .models import MatrixError
    tokens = made[0]
    found = {}
    for q in ["模板", "规范", "范例", *[f"{k}模板" for k in kinds_]]:
        try:
            data = client._exec(["docs", "+search", "--query", q, "--page-size", "20", "--as", "user", "--format", "json"])
        except MatrixError:
            continue
        for r in data.get("results") or []:
            m = r.get("result_meta") or {}
            title = re.sub(r"<[^>]+>", "", r.get("title_highlighted") or m.get("title") or "")
            token = m.get("token") or ""
            if (not token or token in found or token in tokens or _doc_token(m) in tokens or not GUIDE.search(title)
                    or str(m.get("doc_types") or "").upper() not in ("DOCX", "DOC")):
                continue
            found[token] = {"type": "team", "title": title, "url": m.get("url") or "", "token": token, "by": m.get("owner_name") or "",
                            "at": (m.get("update_time_iso") or m.get("create_time_iso") or "")[:10], "kind": kind_of_title(root, title)}
    ranked = sorted(found.values(), key=lambda d: (bool(d["kind"]) or bool(HUB.search(d["title"])), d["at"]), reverse=True)[:limit]
    out, linked = [], {}
    for d in ranked:
        text = _fetch(client, d["url"])
        if text is None:
            continue
        out.append({**d, "text": text[:15000]})
        if not HUB.search(d["title"]):
            continue
        for m in DOC_LINK.finditer(text):   # what the spec or index points at as this kind's documents
            title, url, token = m.group(1), m.group(2), m.group(3)
            if (token not in found and token not in linked   # listed by the team's own spec: approved, whoever wrote it first
                    and (kind_of_title(root, title) or re.search("范例|示例|模板", title))):
                linked[token] = {"type": "team", "title": title, "url": url, "token": token, "by": "", "at": "",
                                 "kind": kind_of_title(root, title), "via": d["title"]}
    for d in list(linked.values())[:follow]:
        text = _fetch(client, d["url"])
        if text and len(text) >= 200:
            out.append({**d, "text": text[:15000]})
    return out


def _doc_token(meta):
    """A wiki page's own document token (a search gives the page's; a create receipt the document's)."""
    try:
        return json.loads(meta.get("icon_info") or "{}").get("token") or ""
    except (TypeError, ValueError):
        return ""


def _fetch(client, url):
    from .models import MatrixError
    try:
        got = client._exec(["docs", "+fetch", "--doc", url, "--doc-format", "markdown", "--as", "user"])
    except MatrixError:
        return None
    doc = got.get("document") or got
    return _clean_doc(doc.get("content") or doc.get("markdown") or "")


def _owner_says(text):
    text = CLIENT_NOTE.sub("", str(text or "")).strip()
    return 6 <= len(text) <= 3000 and not NOT_OWNER.search(text) and bool(DOC_WORDS.search(text)) and bool(SAYS_HOW.search(text))


def ai_chats(root, consent, *, home=None, days=120, limit=40):
    """What the owner told other AIs on this computer about writing things (their words only):
    [{type: ai_chat, app, title, at, text}], one per conversation and day (a long conversation runs for weeks: what was
    said on each day stays, not only its last words), newest first."""
    home = Path(home or Path.home())
    cut = _now() - timedelta(days=days)
    said = []   # (app, conversation, title, day, text)
    work = str(home / ".agent-matrix")
    if "ai:claude" in consent:
        for p in _recent(home / ".claude" / "projects", "*/*.jsonl", cut):
            mine, cwd = [], ""
            for row in _jsonl(p):
                cwd = row.get("cwd") or cwd
                if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain"):
                    continue
                content = (row.get("message") or {}).get("content")
                text = content if isinstance(content, str) else " ".join(x.get("text", "") for x in content or [] if isinstance(x, dict) and x.get("type") == "text")
                if _owner_says(text):
                    mine.append(("Claude Code", p.stem, "", str(row.get("timestamp") or "")[:10], CLIENT_NOTE.sub("", text).strip()))
            if work not in cwd:
                said += mine
    if "ai:codex" in consent:
        for p in _recent(home / ".codex" / "sessions", "**/*.jsonl", cut):
            mine, cwd = [], ""
            for row in _jsonl(p):
                payload = row.get("payload") or {}
                cwd = payload.get("cwd") or cwd
                if payload.get("type") != "message" or payload.get("role") != "user":
                    continue
                text = " ".join(x.get("text", "") for x in payload.get("content") or [] if isinstance(x, dict))
                if _owner_says(text):
                    mine.append(("Codex", p.stem, "", str(row.get("timestamp") or "")[:10], CLIENT_NOTE.sub("", text).strip()))
            if work not in cwd:
                said += mine
    if "ai:cindy" in consent:   # Cindy: the owner's own sessions (not the ones an AI lead drives, nor what a worker reports)
        path = _cindy_db(home)
        if path:
            try:
                db = database.read(path)
                try:
                    rows = db.execute("SELECT s.id, s.title, m.content, m.created_at FROM messages m JOIN sessions s ON s.id=m.session_id "
                                      "WHERE m.role='user' AND coalesce(s.orca_role,'')!='worker' AND coalesce(s.source,'') NOT IN ('scheduler','bot') "
                                      "AND m.created_at>=? ORDER BY m.created_at",
                                      (int(cut.timestamp() * 1000),)).fetchall()
                finally:
                    db.close()
            except Exception:
                rows = []
            for sid, title, content, created in rows:
                text = _message_text(content)
                if _owner_says(text) and not str(title or "").startswith("[Schedule]"):
                    day = datetime.fromtimestamp(int(created) / 1000, TZ).date().isoformat() if str(created).isdigit() else str(created)[:10]
                    said.append(("Cindy", sid, title or "", day, CLIENT_NOTE.sub("", text).strip()))
    groups = {}
    for app, conv, title, day, text in said:
        g = groups.setdefault((app, conv, day), {"type": "ai_chat", "app": app, "title": title, "at": day, "said": []})
        g["said"].append(text)
    out = []
    for g in groups.values():
        lines = g.pop("said")
        keep = [t for t in lines if EXPLICIT.search(t)][-8:] or lines[-6:]   # how to write it, before anything else said that day
        g["title"] = _clip(g["title"] or keep[0], 30)
        g["text"] = "\n".join(f"- {_said_part(t)}" for t in keep)
        out.append(g)
    out.sort(key=lambda x: x["at"], reverse=True)
    return out[:limit]


CREATE = re.compile(r"docs\s+\+(?:create|import)\b|drive\s+\+import\b|wiki\s+\+?(?:node-create|move)\b")
CREATED = re.compile(r'"(?:document_id|obj_token|node_token|doc_token)"\s*:\s*"([A-Za-z0-9]{16,})"')
CALL_ID = re.compile(r'"(?:id|call_id|toolUseId|tool_use_id)"\s*:\s*"([A-Za-z0-9_\-]{8,})"')


def ai_created(consent, *, home=None, days=120):
    """Feishu documents another AI on this computer created for the owner (Claude Code, Codex, Cindy): the tokens in the
    receipt of each create command. The owner owns them, but they are the AI's drafts, not the owner's writing."""
    home = Path(home or Path.home())
    cut = _now() - timedelta(days=days)
    tokens = set()

    def scan(lines):
        waiting = set()
        for line in lines:
            if CREATE.search(line) and "--help" not in line and "--dry-run" not in line:
                waiting |= set(CALL_ID.findall(line))
            elif waiting and any(i in line for i in waiting):
                tokens.update(TOKEN.findall(line), CREATED.findall(line))

    def lines_of(path):
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                yield from fh
        except OSError:
            return

    if "ai:claude" in consent:
        for p in _recent(home / ".claude" / "projects", "*/*.jsonl", cut):
            scan(lines_of(p))
    if "ai:codex" in consent:
        for p in _recent(home / ".codex" / "sessions", "**/*.jsonl", cut):
            scan(lines_of(p))
    if "ai:cindy" in consent:
        path = _cindy_db(home)
        if path:
            try:
                db = database.read(path)
                try:   # only the create commands, then only their receipts: the database holds every tool call
                    uses = [c for (c,) in db.execute(
                        "SELECT content FROM messages WHERE role='tool_use' AND created_at>=? AND (content LIKE '%+create%' "
                        "OR content LIKE '%+import%' OR content LIKE '%node-create%' OR content LIKE '%wiki +move%')",
                        (int(cut.timestamp() * 1000),))]
                    ids = [i for c in uses if CREATE.search(c) and "--help" not in c and "--dry-run" not in c for i in CALL_ID.findall(c)][:500]
                    results = db.execute(f"SELECT tool_use_id, content FROM messages WHERE role='tool_result' AND tool_use_id IN "
                                         f"({','.join('?' * len(ids))})", ids).fetchall() if ids else []
                finally:
                    db.close()
            except Exception:
                uses, results = [], []
            scan([*uses, *(f'"tool_use_id":"{use}" {content}' for use, content in results)])
    return tokens


def _said_part(text, limit=700):
    """A long message cut to what matters here: the clauses saying how to write (with the ones around them), not just
    its first lines; a short one whole."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    clauses = [c for c in re.split(r"(?<=[。！？!?])|\s{1,}", text) if c.strip()]
    picked = set()
    for i, c in enumerate(clauses):
        if EXPLICIT.search(c) and DOC_WORDS.search(" ".join(clauses[max(0, i - 1):i + 2])):
            picked.update(range(max(0, i - 2), min(len(clauses), i + 3)))
    if not picked:
        return _clip(text, limit)
    out, last = [], -2
    for i in sorted(picked):
        out.append(("…" if i != last + 1 else "") + clauses[i])
        last = i
    return _clip(" ".join(out), limit)


def _message_text(content):
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return str(content or "")
    if isinstance(data, str):
        return data
    if isinstance(data, list):
        return " ".join(x.get("text", "") for x in data if isinstance(x, dict) and x.get("type") in (None, "text"))
    if isinstance(data, dict):
        if data.get("orcaSource"):   # relayed by an AI lead or worker: not the owner's words
            return ""
        return str(data.get("text") or data.get("content") or "")
    return ""


def _recent(base, pattern, cut):
    try:
        return sorted((p for p in base.glob(pattern) if p.is_file() and p.stat().st_mtime >= cut.timestamp()),
                      key=lambda p: p.stat().st_mtime, reverse=True)[:200]
    except OSError:
        return []


def _jsonl(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def meetings(root, owner_names, *, limit=10):
    """What the owner said in meetings about how things are to be written: [{type: meeting, title, at, text}]."""
    out = []
    base = Path(root) / "state" / "meeting-transcripts"
    for p in sorted(base.glob("*/transcript.md"), key=lambda p: p.stat().st_mtime, reverse=True) if base.is_dir() else []:
        text = p.read_text(encoding="utf-8", errors="ignore")
        title = (re.search(r"^#\s+(.+)$", text, re.M) or [None, p.parent.name])[1]
        said = []
        for name, body in re.findall(r'user-name="([^"]+)"></cite>[^\n]*\n(.*?)(?=\n<cite|\Z)', text, re.S):
            body = " ".join(body.split())
            if name in owner_names and DOC_WORDS.search(body) and SAYS_HOW.search(body) and len(body) >= 8:
                said.append(body)
        if said:
            day = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", title or "")
            out.append({"type": "meeting", "title": re.sub(r"^文字记录：", "", title), "at": f"{day[1]}-{int(day[2]):02d}-{int(day[3]):02d}" if day else "",
                        "text": "\n".join(f"- {_clip(s, 300)}" for s in said[:5])})
        if len(out) >= limit:
            break
    return out


def feedback(root, *, days=180, limit=40):
    """The owner's corrections on AI deliverables and in 小清's chat: [{type: feedback, item, kind, verdict, at, text}]."""
    from . import memory
    out, root = [], Path(root)
    cut = (_now() - timedelta(days=days)).isoformat()
    numbers = {}
    try:
        from . import itemstore
        numbers = {r["record_id"]: (r.get("编号"), _one(r.get("标题"))) for r in itemstore.rows(root)}
    except Exception:
        pass
    label = lambda rid: f"#{numbers[rid][0]}「{_clip(numbers[rid][1], 16)}」" if rid in numbers else ""
    for o in memory.outcomes(root):
        if o["verdict"] in ("退回", "要改") and o.get("reason") and o["at"] >= cut:
            out.append({"type": "feedback", "item": label(o["record_id"]), "kind": o.get("template") or "", "verdict": o["verdict"],
                        "at": o["at"][:10], "text": _clip(o["reason"], 500)})
    try:
        x = database.read(root / "state/xinxiang.db")
        try:
            rows = x.execute("SELECT record_id, at, text FROM messages WHERE sender='me' AND kind='feedback' AND at>=? ORDER BY at", (cut,)).fetchall()
        finally:
            x.close()
    except Exception:
        rows = []
    for rid, at, text in rows:
        if DOC_WORDS.search(text or "") and len(text or "") >= 6:
            out.append({"type": "feedback", "item": label(rid), "kind": memory.item_kind(root, rid) or "", "verdict": "要改", "at": at[:10],
                        "text": _clip(text, 500)})
    chat = root / "state" / "xiaobo"
    for p in sorted(chat.glob("对话*.jsonl")) + sorted((chat / "对话").glob("*.jsonl")) if chat.is_dir() else []:
        for row in _jsonl(p):
            text = str(row.get("text") or "")
            if row.get("from") == "me" and str(row.get("at") or "") >= cut and _owner_says(text):
                out.append({"type": "feedback", "item": "", "kind": "", "verdict": "聊天", "at": str(row.get("at"))[:10], "text": _clip(text, 500)})
    out.sort(key=lambda x: x["at"], reverse=True)
    return out[:limit]


EXPLICIT = re.compile(r"框架|结构|格式|模板|按.{0,14}写|应该.{0,10}写|要写|写成|这样写|怎么写|标题|小标题|引用|出处|原型|线框|画图|配图|篇幅|太长|不要写|"
                      r"(?i:framework|structure|format|template|outline|should (?:be )?writ|write it|heading|citation|footnote|"
                      r"wireframe|mock-?up|too long|don'?t write|always (?:use|start|put|include))")
KIND_WORDS = {"需求文档": "需求|PRD|prd", "方案": "方案", "调研报告": "调研|竞品", "周报": "周报|复盘|月报", "数据汇总": "数据|报表",
              "会议材料": "会议材料|汇报", "验收清单": "验收清单|测试用例"}


def explicit(index, folder_in):
    """The owner's own sentences saying how a kind of thing is to be written ({id, text}), from their corrections, their
    words to other AIs and in meetings: what a template has to carry, whatever the documents show."""
    out = []
    for sid, src in index.items():
        if src.get("type") not in ("feedback", "ai_chat", "meeting") and not (src.get("type") == "ai_memory" and src.get("what") == "memory"):
            continue
        try:
            text = (Path(folder_in) / src["file"]).read_text(encoding="utf-8")
        except (OSError, KeyError):
            continue
        text = CLIENT_NOTE.sub("", re.sub(r"<!--.*?-->", "", text, flags=re.S))
        clauses = [c.strip("- ").strip() for c in re.split(r"[。！？!?\n]+|\s+", text) if c.strip("- ").strip()]
        taken = -1
        for i, c in enumerate(clauses):   # each clause that says how to write, with the clauses around it
            if i <= taken or not EXPLICIT.search(c):
                continue
            window = " ".join(clauses[max(0, i - 2):i + 3])
            if DOC_WORDS.search(window) and len(window) >= 8:
                out.append({"id": sid, "text": window[:240]})
                taken = i + 2
    return out


def _about(text, names):
    words = "|".join(re.escape(n) for n in names if n) or "$^"
    extra = "|".join(KIND_WORDS.get(n, "") for n in names if KIND_WORDS.get(n))
    return bool(re.search(words + ("|" + extra if extra else ""), text))


def old_specs(root):
    """The kinds' specs from before memory templates (the old 我的交付物 job, or written while doing), not the owner's own:
    {kind: {by, like, text}}. A template that covers one takes its place (apply: retired, its name an alias)."""
    from . import specs
    out = {}
    for k in specs.kinds(root):
        meta = specs._meta(root, k)
        text = specs.text(root, k)
        if text and not meta.get("template") and meta.get("by") != "本人":
            out[k] = {"by": meta.get("by") or "", "like": specs.like(root, k), "text": text[:1500]}
    return out


AI_TYPE = {"memory": "记忆", "rules": "规则", "skill": "技能"}


def ai_material(root, kinds_, *, limit=14):
    """What the owner's other AIs keep about how they work (aisources index: memories, rules, skills), about writing
    these kinds: [{type: ai_memory, tool, app, what, title, path, at, text}]. A skill counts only when it is about the
    owner's own work (names one of their projects): an installed public skill is not their habit."""
    try:
        from . import aisources, projects
        words = {**KINDS, **{k: w for pattern, kw in ROLE_KINDS for k, w in kw.items()}}
        hits = aisources.search(root, [w for k in kinds_ for w in [k, *words.get(k, ())]], types=list(AI_TYPE), limit=60)
        names = {w for p in projects.all(root) for w in re.split(r"[\s｜|/·]+", str(p.get("name") or "")) if len(w) >= 2 and w.lower() != "app"}
    except Exception:
        return []
    out = []
    for h in hits:
        text = str(h.get("text") or "")
        if h["type"] == "skill" and not any(n in text or n in str(h.get("title")) for n in names):
            continue
        if h["type"] != "skill" and not (DOC_WORDS.search(text) and SAYS_HOW.search(text)):
            continue
        at = datetime.fromtimestamp(float(h["mtime"]), TZ).date().isoformat() if str(h.get("mtime") or "").replace(".", "").isdigit() else ""
        out.append({"type": "ai_memory", "tool": h["tool"], "app": h.get("tool_name") or h["tool"], "what": h["type"],
                    "title": _clip(h.get("title") or Path(h["path"]).stem, 60), "path": h["path"], "at": at, "text": text[:4000]})
        if len(out) >= limit:
            break
    return out


def forget(root, key):
    """The owner switched one of their other AIs (or a project) off: what it taught the templates goes, a sentence that
    came only from it goes with it. Each template that changes gets a version saying why."""
    app = ""
    try:
        from . import aisources
        app = next((t["name"] for t in aisources.tools_list() if t["key"] == key), "")
    except Exception:
        pass
    project = key.split(":", 1)[1] if key.startswith("project:") else ""
    changed = []
    for kind in kinds(root):
        data = load(root, kind)
        gone = {sid for sid, src in (data.get("sources") or {}).items()
                if src.get("tool") == key or (app and src.get("type") == "ai_chat" and src.get("app") == app)
                or (project and str(src.get("path") or "").startswith(project))}
        if not gone:
            continue
        changes = []
        for sec, lines in list((data.get("sections") or {}).items()):
            kept = []
            for line in lines:
                left = [i for i in line.get("from") or [] if i not in gone]
                if left:
                    kept.append({**line, "from": left})
                else:
                    changes.append({"section": sec, "before": line["text"], "after": None})
            data["sections"][sec] = kept
        data["sections"] = {k: v for k, v in data["sections"].items() if v}
        data["sources"] = {k: v for k, v in data["sources"].items() if k not in gone}
        _version(data, {"by": "本人", "why": f"你关掉了「{app or project or key}」：它的出处从模板里拿掉了", "changes": changes})
        _write(root, kind, data, by=("本人" if _owned(root, kind) else "habits"))
        changed.append(kind)
    return changed


def collect(root, config, out_dir, *, client=None, consent=(), home=None):
    """Everything the extraction may read, written into out_dir: 素材/<id>.md, 素材.json (the index) and 已有模板.json.
    Returns the index {id: source}."""
    from . import specs
    out_dir = Path(out_dir)
    (out_dir / "素材").mkdir(parents=True, exist_ok=True)
    first = _first_ai_day(root)
    made = system_made(root)
    made = (made[0] | ai_created(consent, home=home), made[1])
    before = ai_since(home)
    found = []
    role = ""
    try:
        from . import memory
        role = memory.profile(root).get("text", "")
    except Exception:
        pass
    queries = {k: list(w) for k, w in {**KINDS, **role_kinds(role)}.items()}   # the owner's role decides what else to look for
    for k in kinds(root) + [k for k in specs.kinds(root) if k not in specs.TYPES]:
        queries.setdefault(k, [k])
    from . import owndocs   # the owner's own documents wherever they keep them: Feishu, other services, this computer
    found += owndocs.documents(root, config, consent, queries=queries, made=made, first_ai_day=first, before_ai=before,
                               client=client, home=home, feishu=feishu_docs, kind_of=lambda t: kind_of_title(root, t),
                               judge=lambda title, token, created: ai_made(title, token, created, made, first))
    if client is not None and getattr(config, "owner_open_id", "") and ("feishu" in consent or not consent):
        own = {d.get("token") for d in found}
        found += [d for d in team_docs(root, client, kinds_=list(queries), made=made) if d["token"] not in own]
    found += ai_chats(root, consent, home=home)
    found += ai_material(root, list(queries) + [k for k in kinds(root) if k not in queries])   # the role's kinds too
    names = {getattr(config, "owner_name", "") or "", *(getattr(config, "owner_aliases", None) or [])} - {""}
    found += meetings(root, names)
    found += feedback(root)
    index = {}
    for src in found:
        prefix = {"doc": "D", "file": "D", "team": "T", "ai_chat": "A", "ai_memory": "R", "meeting": "M", "feedback": "F"}[src["type"]]
        sid = f"{prefix}{1 + sum(1 for k in index if k[0] == prefix)}"
        text = src.pop("text", "")
        (out_dir / "素材" / f"{sid}.md").write_text(f"<!-- {source_label(src)} -->\n{text}\n", encoding="utf-8")
        index[sid] = {**src, "file": f"素材/{sid}.md", "chars": len(text)}
    (out_dir / "素材.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    said = explicit(index, out_dir)
    (out_dir / "本人明确说过.md").write_text("# 本人明确说过的写法要求（每条都要落进对应类型的模板，出处写方括号里的编号）\n\n"
                                          + "\n".join(f"- [{x['id']}] {x['text']}" for x in said) + "\n", encoding="utf-8")
    have = {k: {"sections": load(root, k).get("sections"), "sources": load(root, k).get("sources"), "by": specs._meta(root, k).get("by")}
            for k in kinds(root)}
    (out_dir / "已有模板.json").write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "已有规格.json").write_text(json.dumps(old_specs(root), ensure_ascii=False, indent=1), encoding="utf-8")
    return index


# ---- what the extraction hands in --------------------------------------------------------------------------------

def check(data, index, said=(), old=None):
    """(clean kinds, problems): every sentence has a source the index has; examples are the owner's own documents; what
    the owner said outright about a kind (said: explicit()) is in that kind's template."""
    problems, clean = [], []
    from . import specs
    for e in (data.get("kinds") if isinstance(data, dict) else None) or []:
        if not isinstance(e, dict):
            continue
        name = " ".join(str(e.get("name") or "").split())
        if not specs.valid(name):
            problems.append(f"「{name}」：类型名 1–20 个字，不能有符号")
            continue
        sections, bad = {}, []
        for sec, lines in (e.get("sections") or {}).items():
            if sec not in SECTIONS:
                bad.append(f"没有「{sec}」这一节（只用 {'、'.join(SECTIONS)}）")
                continue
            kept = []
            for line in lines or []:
                text = " ".join(str((line or {}).get("text") or "").split()) if isinstance(line, dict) else ""
                text = SOURCE_ID.sub("", text).strip()   # a material number belongs in from, not in the sentence
                ids = [i for i in (line.get("from") or []) if i in index] if isinstance(line, dict) else []
                if not text:
                    continue
                if not ids:
                    bad.append(f"「{_clip(text, 20)}」没写出处（from 要写素材编号）")
                    continue
                twin = next((k for k in kept if _similar(k["text"], text) >= 0.9), None)
                if twin:   # the same sentence twice: one, with both sources
                    twin["from"] = list(dict.fromkeys([*twin["from"], *ids]))
                    continue
                scope = " ".join(str(line.get("scope") or "").split())[:20]
                always = _clip(line.get("always"), 120) if line.get("always") else ""
                said_only = [i for i in ids if index[i].get("type") in ("feedback", "ai_chat", "meeting")]
                if len(said_only) == len(ids) == 1 and not always:   # said once, about one thing: it stays with that thing
                    bad.append(f"「{_clip(text, 24)}」只来自一次（{ids[0]}）：一次性的要求只记在那件事里，不进模板；"
                               "同类说过 2 次以上，或本人说了「以后都这样」（写进 always，引他的原话）才写")
                    continue
                kept.append({"text": text, "from": ids, **({"scope": scope} if scope else {}), **({"always": always} if always else {})})
            if kept:
                sections[sec] = kept
        disagree = []   # two sentences of the owner's that disagree: the program settles them by the rule (decide), not the AI
        for c in e.get("conflicts") or []:
            sides = [c.get(k) for k in ("a", "b")] if isinstance(c, dict) else []
            sides = [{"text": SOURCE_ID.sub("", " ".join(str(s.get("text") or "").split())).strip(),
                      "from": [i for i in s.get("from") or [] if i in index],
                      **({"scope": " ".join(str(s.get("scope")).split())[:20]} if s.get("scope") else {})}
                     for s in sides if isinstance(s, dict)]
            if not isinstance(c, dict) or c.get("section") not in SECTIONS or len(sides) != 2 or not all(s["text"] and s["from"] for s in sides):
                bad.append("conflicts 每条要写 section（七节之一）和 a、b 两句，每句有 text 和 from（素材编号）")
                continue
            disagree.append({"section": c["section"], "a": sides[0], "b": sides[1]})
        examples = [i for i in e.get("examples") or [] if index.get(i, {}).get("type") in ("doc", "file")]
        team = [i for i in e.get("team") or [] if index.get(i, {}).get("type") == "team"][:2]
        docs = {i for lines in sections.values() for line in lines for i in line["from"] if index[i]["type"] in ("doc", "file")}
        if "结构" not in sections:
            bad.append("要有「结构」一节")
        if len(docs) < MIN_DOCS and not examples:
            bad.append(f"至少要有 {MIN_DOCS} 份本人自己的文档作出处")
        if not examples:
            bad.append("examples 要写 1–2 份本人自己写的文档（D 开头的编号）")
        names = {name, str(e.get("like") or ""), *[str(a) for a in e.get("aliases") or []]} - {""}
        early = [i for i, v in index.items() if v.get("era") == "用 AI 之前" and v.get("kind") in names]
        if early and examples and not any(index[i].get("era") == "用 AI 之前" for i in examples):
            bad.append(f"有本人用 AI 之前亲手写的同类（{'、'.join(early[:3])}），范例至少要有一份是那时的")
        cited = {i for lines in sections.values() for line in lines for i in line["from"]} | \
                {i for c in disagree for s in (c["a"], c["b"]) for i in s["from"]}
        skipped = {str((x or {}).get("id")) for x in (data.get("skipped") or []) if isinstance(x, dict) and str((x or {}).get("why") or "").strip()}
        names_ = [name, str(e.get("like") or ""), *[str(a) for a in e.get("aliases") or []]]
        missed = [x for x in said if x["id"] not in cited | skipped and _about(x["text"], names_)]
        if missed:
            bad.append("本人明确说过、却没写进模板：" + "；".join(f"{x['id']}「{_clip(x['text'], 60)}」" for x in missed[:4])
                       + "（放进对应那一节的第一句；确实和这一类的写法无关的，写进 skipped 并说明为什么）")
        where = {}
        for sec, lines in [*sections.items(), *[(c["section"], [c["a"], c["b"]]) for c in disagree]]:
            for line in lines:
                for i in line["from"]:
                    where.setdefault(i, set()).add(sec)
        misplaced = [(x, sec) for x in said if x["id"] in cited and x["id"] not in skipped and _about(x["text"], names_)
                     for sec, pattern in SAID_SECTION.items() if re.search(pattern, x["text"]) and sec not in where.get(x["id"], set())]
        if misplaced:
            bad.append("本人明确说过的话没落到它说的那一节：" + "；".join(f"{x['id']}「{_clip(x['text'], 50)}」说的是「{sec}」，要写进「{sec}」那一节（第一句）"
                                                         for x, sec in misplaced[:4]))
        if bad:
            problems.append(f"「{name}」：" + "；".join(dict.fromkeys(bad)))
            continue
        clean.append({"name": name, "like": e.get("like") if e.get("like") in specs.TYPES else _like(name),
                      "aliases": [str(a) for a in e.get("aliases") or [] if specs.valid(str(a))][:6],
                      "needs_prototype": bool(e.get("needs_prototype")), "sections": sections, "examples": examples[:2], "team": team,
                      "conflicts": disagree,
                      "lang": "en" if str(data.get("lang") or e.get("lang") or "") == "en" else "zh",
                      "replaces": [str(k) for k in e.get("replaces") or [] if old and str(k) in old and str(k) != name][:4]})
    return clean, problems


def apply(root, clean, index, folder_in):
    """The extraction's kinds into their templates. A sentence the owner wrote stays; the rest follows the new evidence.
    Returns [(kind, what changed)]."""
    done = []
    for e in clean:
        kind = e["name"]
        data = load(root, kind) or {"sections": {}, "sources": {}, "history": []}
        old_sources = data.get("sources") or {}
        mapping = {}
        settling = e.get("conflicts") or []
        for sid in ({i for lines in e["sections"].values() for line in lines for i in line["from"]} | set(e["examples"]) | set(e.get("team") or [])
                    | {i for c in settling for s in (c["a"], c["b"]) for i in s["from"]}):
            src = {k: v for k, v in index[sid].items() if k not in ("file", "chars")}
            if src.get("type") in ("feedback", "ai_chat", "meeting", "ai_memory") and not src.get("text"):   # the owner's own words, to check against
                src["text"] = _said_text(Path(folder_in), index[sid])
            mapping[sid] = _add_source(data, src)
        changes, notes = [], []
        for sec in SECTIONS:
            before = _snapshot(data.get("sections", {}).get(sec) or [])   # as it was, for 撤销 (settle may touch these lines)
            mine = [dict(l) for l in before if any((old_sources.get(i) or {}).get("type") == "owner" for i in l.get("from") or [])]
            after = mine + [{**l, "from": [mapping[i] for i in l["from"]]} for l in e["sections"].get(sec, [])
                             if all(_similar(l["text"], m["text"]) < 0.85 for m in mine)]
            for c in settling:   # what disagrees: by the rule, the one that holds stays (or both, 待本人确认)
                if c["section"] == sec:
                    after, note = settle(data, sec, *[{**s, "from": [mapping[i] for i in s["from"]]} for s in (c["a"], c["b"])], lines=after)
                    if note:
                        notes.append(note)
            if [(l["text"], l.get("pending")) for l in before] != [(l["text"], l.get("pending")) for l in after]:
                changes.append({"section": sec, "before": "\n".join(l["text"] for l in before) or None, "after": "\n".join(l["text"] for l in after) or None,
                                "lines": {"before": before, "after": _snapshot(after)}})   # the whole section: 撤销 puts it back
            if after:
                data.setdefault("sections", {})[sec] = after
            else:
                data.get("sections", {}).pop(sec, None)
        data.update(like=e["like"], aliases=sorted(set(data.get("aliases") or []) | set(e["aliases"])), needs_prototype=e["needs_prototype"],
                    lang=e.get("lang") or data.get("lang") or "zh")
        data["examples"] = [_example(root, index[sid], Path(folder_in), sid, mapping[sid]) for sid in e["examples"]]
        data["team"] = [_example(root, index[sid], Path(folder_in), sid, mapping[sid]) for sid in e.get("team") or []]
        from . import specs
        retired = []
        for k in [kind, *(e.get("replaces") or [])]:   # the old spec of this name, and the ones it covers: one memory, not two
            meta = specs._meta(root, k)
            if specs.text(root, k) and not meta.get("template") and meta.get("by") != "本人":
                retired.append({"kind": k, "text": specs.text(root, k), "meta": meta})
        data["aliases"] = sorted(set(data["aliases"]) | {r["kind"] for r in retired if r["kind"] != kind})
        if not changes and not retired and data.get("version"):
            continue
        docs = sum(1 for s in data["sources"].values() if s.get("type") in ("doc", "file"))
        team = sum(1 for s in data["sources"].values() if s.get("type") == "team")
        said = sum(1 for s in data["sources"].values() if s.get("type") in ("feedback", "ai_chat", "meeting"))
        why = f"从你自己写的 {docs} 份文档、{said} 次纠正和交代" + (f"、{team} 份团队规范" if team else "") + "里提炼"
        if retired:
            why += "；并入了原来的「" + "」「".join(r["kind"] for r in retired) + "」规格"
        if notes:
            why += "；说法冲突的：" + "；".join(notes)
        _version(data, {"by": "提炼", "why": why, "changes": changes, "retired": retired})
        _write(root, kind, data, by="habits")
        for r in retired:
            if r["kind"] != kind:
                specs._path(root, r["kind"]).unlink(missing_ok=True)
                specs._set_meta(root, r["kind"], replaced_by=kind)
        done.append((kind, f"{len(changes)} 节有变化"))
    return done


def _said_text(folder_in, src):
    """What the owner said in this piece of material (its file without the header line), cut short."""
    try:
        text = (folder_in / src["file"]).read_text(encoding="utf-8")
    except (OSError, KeyError):
        return ""
    return _clip(CLIENT_NOTE.sub("", re.sub(r"<!--.*?-->", "", text, flags=re.S)), 300)


def _example(root, src, folder_in, sid, new_id):
    """An example the AI reads in full: its text kept beside the templates."""
    keep = folder(root) / "范例"
    keep.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", src.get("title") or sid)[:40] + ".md"
    try:
        (keep / name).write_text((folder_in / src["file"]).read_text(encoding="utf-8"), encoding="utf-8")
    except (OSError, KeyError):
        name = ""
    return {"source": new_id, "title": src.get("title"), "url": src.get("url") or "", "path": str(keep / name) if name else src.get("path", "")}


# ---- what an AI doing (or checking) one item is given --------------------------------------------------------------

STARTERS = {   # no history of the owner's own to learn from: the usual way for the role, said plainly to be only that
    "需求文档": "## 结构\n- 背景（为什么做、现在的问题）→ 目标（做到什么算成）→ 需求（每个功能：用户在哪、点什么、看到什么、规则）→ 验收标准（每条需求能逐条验）\n"
               "## 必有内容\n- 有界面的需求，每个关键状态配一张低保真原型图，插在对应需求下面\n- 玩法、流程类的需求写清流程\n"
               "## 依据怎么标\n- 正文不放引用编号；依据放在表格的「依据」列，或文末「参考」列链接\n## 标题\n- 用产品和功能名起标题，不用任务名\n",
    "方案": "## 结构\n- 结论和建议放第一屏 → 为什么 → 怎么做（分步、谁、何时）→ 风险和备选\n## 依据怎么标\n- 依据放文末参考，正文不放引用编号\n",
    "调研报告": "## 结构\n- 结论先行 → 对象与方法 → 发现（每条附出处）→ 对我们的建议\n## 依据怎么标\n- 每条发现后写来源名称和链接，不用 [1] 这类编号\n",
    # other roles: what people in them usually hand in
    "报价单": "## 结构\n- 客户和项目 → 报价明细表（项目、数量、单价、小计）→ 合计和税费 → 付款方式和有效期 → 不含的内容\n## 必有内容\n- 有效期和付款条件写清\n",
    "客户方案": "## 结构\n- 客户的问题 → 我们的方案 → 价值和案例 → 实施步骤和时间 → 价格 → 下一步\n## 读者\n- 客户的决策人：少用内部说法\n",
    "跟进记录": "## 结构\n- 日期和对方 → 说了什么 → 对方关心的点 → 约定的下一步（谁、何时）\n",
    "设计说明": "## 结构\n- 背景和目标 → 用户和场景 → 设计方案（每个页面：截图、交互、状态）→ 规范（颜色、字体、间距）→ 待确认\n## 必有内容\n- 每个关键状态一张图\n",
    "设计走查": "## 结构\n- 走查范围和版本 → 问题表（页面、问题、截图、严重程度、建议）→ 结论\n",
    "技术方案": "## 结构\n- 背景和目标 → 现状 → 方案（架构、接口、数据）→ 备选和取舍 → 风险 → 排期\n",
    "评审意见": "## 结构\n- 结论（通过、改后通过、不通过）→ 必改问题 → 建议 → 依据\n",
    "活动方案": "## 结构\n- 目标和指标 → 人群 → 玩法和流程 → 物料和渠道 → 排期和分工 → 预算 → 复盘口径\n",
    "运营复盘": "## 结构\n- 一句话结论 → 指标对比表（目标、实际、差距）→ 做对的 → 要改的 → 下一步\n",
    "预算说明": "## 结构\n- 用途 → 明细表（项目、金额、依据）→ 合计 → 审批人和时间\n",
    "通知公告": "## 结构\n- 一句话说清是什么 → 适用对象和时间 → 具体要求 → 联系人\n",
}
STARTERS_EN = {   # the same for an owner who writes in English
    "需求文档": "## Structure\n- Background → Goals → Requirements (for each feature: where the user is, what they tap, what they see, the rules) → "
               "Acceptance criteria (one testable line per requirement)\n## Must include\n- A low-fi wireframe for each key screen state\n"
               "## How sources are cited\n- No [1]-style markers in the text; sources in a column or a references list\n",
    "方案": "## Structure\n- Recommendation first → Why → How (steps, owners, dates) → Risks and alternatives\n",
    "调研报告": "## Structure\n- Findings first → Scope and method → Findings with sources → What it means for us\n",
    "报价单": "## Structure\n- Client and project → Line items (item, qty, unit price, subtotal) → Total and tax → Payment terms and validity → Not included\n",
    "客户方案": "## Structure\n- The client's problem → Our solution → Value and proof (case studies) → Rollout and timeline → Pricing → Next steps\n"
               "## Readers\n- The client's decision maker: no internal jargon\n",
    "跟进记录": "## Structure\n- Date and who → What was said → What they care about → Agreed next step (who, when)\n",
    "设计说明": "## Structure\n- Background and goals → Users and scenarios → Design (each screen: image, interaction, states) → Specs → Open questions\n",
    "技术方案": "## Structure\n- Background and goals → Current state → Design (architecture, APIs, data) → Alternatives → Risks → Timeline\n",
    "活动方案": "## Structure\n- Goal and metrics → Audience → Mechanics → Channels → Timeline and owners → Budget → How it will be reviewed\n",
    "周报": "## Structure\n- Done this week → In progress → Next week → Risks and asks\n",
}


def _not_theirs(items, data, project):
    """Examples / team documents for this project: the ones whose title names another of the template's projects go."""
    others = {l.get("scope") for lines in (data.get("sections") or {}).values() for l in lines
              if l.get("scope") and not in_scope(l.get("scope"), project)}
    kept = [x for x in items if not any(o in str(x.get("title") or "") for o in others)]
    return kept or items


def block(root, kind, *, examples=True, project=None, data=None):
    """The section an AI is given for this kind: the owner's template with where it comes from and one or two of their
    own documents, or (none yet) the usual way for the role, said to be only that. "" when the kind is unknown.
    project: the item's project; the template's sentences for other projects (and their examples) are left out.
    data: the template as a change would make it (improve.verify replays with it), instead of the one kept."""
    kind = resolve(root, kind)
    if not kind:
        return ""
    data = load(root, kind) if data is None else data
    if data.get("sections") and project:
        data = {**data, "examples": _not_theirs(data.get("examples") or [], data, project),
                "team": _not_theirs(data.get("team") or [], data, project)}
    if data.get("sections"):
        docs = [s for s in (data.get("sources") or {}).values() if s.get("type") in ("doc", "file")]
        said = [s for s in (data.get("sources") or {}).values() if s.get("type") in ("feedback", "ai_chat", "meeting", "owner")]
        names = "、".join(f"《{s['title']}》" for s in docs[:3])
        out = [f"## 本人的「{kind}」写法（照这个写）",
               f"这是从本人自己写的{names}{'等' if len(docs) > 3 else ''} {len(docs)} 份文档，和他 {len(said)} 次纠正、交代里提炼的，"
               "不是通用模板。结构、必有内容、标题、依据的标法都照它；它和计划冲突时以本人这份写法为准，冲突处在结果里说一句。"
               + (f"这件事属于「{project}」，下面只列共通的和这个项目的写法。" if project else ""), "", render(data, project or None),
               "", PRECEDENCE_EN if data.get("lang") == "en" else PRECEDENCE]
        open_ = [c for c in conflicts(data) if all(in_scope(l.get("scope"), project) if project else True
                                                    for l in data["sections"][c["section"]] if l.get("pending") == c["id"])]
        if open_:
            out.append("标了「待本人确认」的几句，本人说过的两种说法还没定以哪种为准："
                       + "；".join(f"「{c['section']}」里" + " 和 ".join(f"「{_clip(t, 50)}」" for t in c["lines"]) for c in open_)
                       + "。这次照更贴这件事的一种做，并在结果的 summary 里写一句你选了哪种、请本人定。")
        if examples:
            for x in (data.get("examples") or [])[:2]:
                path = Path(x.get("path") or "")
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                out += ["", f"### 本人自己写的范例：《{x.get('title')}》（全文：`{path}`）", "",
                        *[f"> {l}".rstrip() for l in text[:1800].splitlines()], "> ……"]
            for x in (data.get("team") or [])[:2]:   # the team's own template or spec, in its own words
                path = Path(x.get("path") or "")
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                out += ["", f"### 团队规范原文：《{x.get('title')}》（补充：和上面本人的写法冲突时以本人为准；全文：`{path}`）", "",
                        *[f"> {l}".rstrip() for l in text[:4000].splitlines()], *(["> ……"] if len(text) > 4000 else [])]
        return "\n".join(out)
    from . import specs
    like = _like(kind)
    role, profile = "", ""
    try:
        from . import memory
        profile = memory.profile(root).get("text", "")
        role = _clip(profile.split("## 岗位和职责", 1)[-1].split("##", 1)[0], 60)
    except Exception:
        pass
    en = lang_of(profile) == "en"
    starter = (STARTERS_EN if en else STARTERS).get(kind) or (STARTERS_EN if en else STARTERS).get(like)
    if not starter or not specs.valid(kind):
        return ""
    if en:
        return "\n".join([f"## Starting way to write「{kind}」(the owner has none of their own to learn from yet: the usual way"
                          f"{' for their role (' + role + ')' if role else ''})", "Follow it; the owner's corrections will refine it.", "",
                          starter.strip()])
    return "\n".join([f"## 「{kind}」的起步写法（本人还没有自己写的这类文档可学，按{'他的岗位（' + role + '）' if role else '这类文档'}常见的写法）",
                      "照这个写；本人以后的纠正会改进这份写法。", "", starter.strip()])


def lang_of(text):
    """"en" when the owner writes in English (most letters Latin), else "zh"."""
    text = re.sub(r"[\s\d\W_]+", "", str(text or ""))
    if not text:
        return "zh"
    latin = sum(1 for c in text if c.isascii())
    return "en" if latin / len(text) > 0.7 else "zh"


FLOOR = """## 交付的底线（不分类型，都要做到）
- 正文里不出现 [1]、[1、5]、【3】、[7「…」] 这类引用编号。要注明依据：表格里加「依据」列，或在文末「参考」列出链接和出处。
- 交付的标题是成品文档的标题（产品、功能、主题），不是任务名，不写「撰写／编写／整理……」，也不带别的文档里的章节编号（如「五、」）。
- 只写成品内容，不写做的过程：不写「本稿已……」「我核对了……」「上一轮」「回填」「交给小清」这类话，这些写进结果.json。
- 有界面的需求要配原型图：每个关键状态一张低保真线框，插在对应需求下面（做法见「怎么画原型」）。"""

WIREFRAME_HOWTO = """## 怎么画原型（有界面就要画）
1. 每个关键状态写一个 HTML 文件，放在这件事自己文件夹的 `原型/` 下（如 `原型/01-默认.html`）：手机宽 390px，灰白低保真线框，只画布局、文字和按钮，用真实文案，不用图片和外链。
2. 运行 `cd "$XINXIANG_ITEM_DIR" && {cmd} wireframe 原型/01-默认.html` 出图（得到同名 .png，按画出的内容裁掉四周空白）；画好看一眼，不对就改 HTML 再出。用别的办法出的图，跑一次 `{cmd} wireframe --crop 原型/*.png` 裁掉空白。
3. 在 `交付.md` 对应需求下面插图：`![默认状态：……](原型/01-默认.png)`。发布时图片会一起插进文档。"""


# a citation number after some text: [1] [1、5] [1–3] 【3】 [7「…」]; not a date ([2026-12-01]) and not a list numbered 【1】 at a line's start
CITATION_MARK = re.compile(r"\[\d{1,3}(?:[、,，\-–—]\s*\d{1,3})*(?:「[^」]{0,40}」)?\]|【\d{1,3}(?:[、,，\-–—]\d{1,3})*】|\[\d{1,3}「")
LINE_START = re.compile(r"^[\s>*\-+#|]*$")
CHAPTER = re.compile(r"^#{1,3}\s*(?:[一二三四五六七八九十]+、|第[一二三四五六七八九十\d]+[章节部分]|\d+[.、]\s)")
# how the work went, said in the document (words a product document itself may use, like 这一轮 or 自查, are not in it)
PROCESS = re.compile(r"本稿已|本版已|本稿由|已按本人|按本人.{0,6}要求(?:改|写)|(?:交给?|由)小清|小清回填|我核对了|回填(?:到|至)(?:飞书|原文|原稿|文档|方案)")


def doc_title(text):
    m = re.search(r"^#\s+(.+?)\s*$", str(text or ""), re.M)
    return m.group(1).strip() if m else ""


def floor_problems(text, task_title=""):
    """What breaks the floor in a delivered document (empty list: fine)."""
    text = str(text or "")
    out = []
    marks = [m.group(0) for m in CITATION_MARK.finditer(text)
             if not LINE_START.match(text[text.rfind("\n", 0, m.start()) + 1:m.start()])]
    if marks:
        out.append(f"正文里有引用编号（如 {marks[0]}），共 {len(marks)} 处：删掉，依据写在对应段落里，用文档名加链接")
    title = doc_title(text)
    heads = [l for l in text.splitlines() if re.match(r"^#{1,3}\s", l)]
    if not title:
        if len(heads) >= 2 or len(text) >= 600:   # a short answer is not a document: no title asked of it
            out.append("第一行要写成品文档的标题（# 标题）")
    else:
        if TASKY.search(title) or (task_title and _norm(title) == _norm(task_title) and TASKY.search(str(task_title))):
            out.append(f"标题「{title}」是任务名，改成成品文档的标题")
        if re.match(r"^(?:[一二三四五六七八九十]+、|第[一二三四五六七八九十\d]+[章节])", title):
            out.append(f"标题「{title}」带了别处的章节编号，去掉")
    numbered = [h for h in heads if CHAPTER.match(h)]
    if numbered and not re.match(r"^#{1,3}\s*(?:一、|第一|1[.、])", numbered[0]):
        out.append(f"小标题「{numbered[0].lstrip('# ')}」从别的文档的章节编号接着往下编，改成这份文档自己的结构")
    process = PROCESS.findall(text)
    if process:
        out.append(f"正文写了做的过程（如「{process[0]}」），这些写进结果.json，正文只留成品内容")
    links = [_page(u) for u in LINK.findall(text)]
    repeated = sorted({u for u in links if links.count(u) > 1}, key=links.index)
    if repeated:
        out.append(f"同一个网页链了不止一次（如 {repeated[0]} 出现 {links.count(repeated[0])} 次，共 {len(repeated)} 个）："
                   "同一个网页只链一次，后面再提只写名字")
    crowded = [l for l in text.splitlines() if len({_page(u) for u in LINK.findall(l)}) >= CROWDED_LINKS]
    if crowded:
        out.append(f"有 {len(crowded)} 段一段里放了 {CROWDED_LINKS} 个以上链接（如「{_clip(LINK.sub('', crowded[0]).strip(' -|'), 24)}」）："
                   "每段只链最关键的一两个，其余写名字")
    return out


LINK = re.compile(r"https?://[^\s)\]>」，。；（）、`|*]+")
CROWDED_LINKS = 3   # links in one paragraph (a line, a list item, a table row) from which it reads as a pile of links


def _page(url):
    """The page a link points at: without its #anchor or ?query, without a trailing /."""
    return re.sub(r"[#?].*$", "", url).rstrip("/")


IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
# a length the owner asked for in their template: 「正文目标 1 万字左右」「控制在 8000 字以内」「keep it under 1,500 words」
TARGET_LENGTH = re.compile(r"(\d+(?:\.\d+)?)\s*(万)?\s*字(?:左右|以内|内)|(?:目标|控制在|不超过)\D{0,4}(\d+(?:\.\d+)?)\s*(万)?\s*字"
                           r"|(?i:(?:under|about|around|at most)\s+([\d,]+)\s+words)")


def target_length(root, kind):
    """(number, "字" | "words") the owner wants a document of this kind to stay around, from their template; or None."""
    kind = resolve(root, kind)
    if not kind:
        return None
    lines = [l.get("text") or "" for l in (load(root, kind).get("sections") or {}).get("语气篇幅") or []]
    for line in lines:
        m = TARGET_LENGTH.search(FROM.sub("", line))
        if m:
            if m.group(5):
                return int(m.group(5).replace(",", "")), "words"
            n, wan = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            return int(float(n) * (10000 if wan else 1)), "字"
    return None


def length_problem(root, kind, text):
    """A document well over the length the owner asked for (the text itself: not its code, charts, pictures or links)."""
    target = target_length(root, kind)
    if not target:
        return ""
    body = re.sub(r"```.*?```", "", str(text or ""), flags=re.S)
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)|https?://\S+", "", body)
    n, unit = target
    size = len(re.findall(r"[A-Za-z']+", body)) if unit == "words" else len(re.sub(r"\s", "", body))
    if size <= n * 1.3:
        return ""
    return (f"正文约 {size} {unit}，本人要的是 {n} {unit}左右：先删重复、背景和平台通用说明，已有能力只写一句"
            if unit == "字" else f"about {size} words; the owner wants about {n}: cut repetition, background and general platform notes")


def prototype_problem(text, workdir, needed):
    """A document that should carry prototypes and does not (or points at pictures that are not there)."""
    if not needed:
        return ""
    refs = [r for r in IMAGE.findall(str(text or "")) if not r.startswith("http")]
    if not refs:
        return "这类文档本人都配原型图：每个关键状态画一张低保真线框插在对应需求下（见「怎么画原型」）"
    missing = [r for r in refs if not (Path(workdir) / r).is_file()]
    if missing:
        return f"原型图 {missing[0]} 不在文件夹里"
    from .wireframe import blank_share
    empty = [r for r in refs[:60] if r.lower().endswith(".png") and (blank_share(Path(workdir) / r) or 0) > 0.4]
    if empty:
        return (f"原型图 {empty[0]} 等 {len(empty)} 张四周有大片空白：用 wireframe --crop 原型/*.png 按内容裁掉"
                if len(empty) > 1 else f"原型图 {empty[0]} 四周有大片空白：用 wireframe --crop {empty[0]} 按内容裁掉")
    return ""


def needs_prototype(root, kind):
    kind = resolve(root, kind)
    return bool(kind and load(root, kind).get("needs_prototype"))


def prototype_wanted(root, kind):
    """Draw prototypes for this kind: the owner's documents of it carry them, or (no template yet) it is a requirements
    document, where screens are the point."""
    kind = resolve(root, kind)
    if not kind:
        return False
    data = load(root, kind)
    return bool(data.get("needs_prototype")) if data.get("sections") else _like(kind) == "需求文档"


SCREENS = re.compile(r"页面|界面|按钮|弹窗|点击|点开|卡片|入口|小组件|首页|浮层|输入框|列表页|详情页|状态栏|"
                     r"(?i:\b(?:screen|page|button|modal|pop-?up|tap|click|widget|tab bar|input field)s?\b)")


def has_screens(text):
    """Does this document describe screens (where prototypes belong)?"""
    return len(SCREENS.findall(str(text or ""))) >= 3


# ---- telling the owner what changed -------------------------------------------------------------------------------

UNDO = "spec-undo:"   # the link a template change carries in a conversation: the page shows it as 「撤销」


def said(change):
    """「改了「需求文档」模板「必有内容」这一句：原来「…」，现在「…」」"""
    head = f"改了「{change['kind']}」记忆模板的「{change['section']}」"
    if change.get("settled"):   # it decided a 待本人确认: the other sentences went
        return (f"{head}：以你这次说的「{_clip(change['after'], 80)}」为准，原来待你确认的"
                + "、".join(f"「{_clip(t, 40)}」" for t in [change.get("before"), *change["settled"]] if t) + "不再用")
    if change.get("before"):
        return f"{head}：原来「{_clip(change['before'], 80)}」，现在「{_clip(change['after'], 80)}」"
    return f"{head}，加了一句：「{_clip(change['after'], 80)}」"


def told(change):
    """What the owner reads about a change: the sentence, and that 撤销 takes it back."""
    return said(change) + "。不对的话点「撤销」改回去。"


def tell(root, change, *, record_id=None, home=True):
    """Say it in the conversation the feedback came from (the item's), with 撤销. With no item, 小清 says it in its own chat
    the next time that is opened (xiaobo_chat reads `unsaid`); home=False when that chat is where it was asked."""
    from . import thread
    if record_id:
        thread.add(root, record_id, "system", "say", told(change), url=f"{UNDO}{change['kind']}:{change['v']}",
                   dedupe=f"template:{change['kind']}:{change['v']}")
    elif home:
        waiting = thread.setting(root, "template_unsaid", [])
        thread.set_setting(root, "template_unsaid", ([w for w in waiting if isinstance(w, dict)] + [
            {"kind": change["kind"], "v": change["v"], "text": told(change)}])[-20:])


def unsaid(root):
    """The template changes still to be said in 小清's own chat ([{kind, v, text}]), taken: each is said once."""
    from . import thread
    waiting = thread.setting(root, "template_unsaid", [])
    if waiting:
        thread.set_setting(root, "template_unsaid", [])
    return [w for w in waiting or [] if isinstance(w, dict) and w.get("text")]


def undo_link(url):
    """{kind, v} from a 撤销 link, or None."""
    m = re.fullmatch(re.escape(UNDO) + r"(.+):(\d+)", str(url or ""))
    return {"kind": m.group(1), "v": int(m.group(2))} if m else None


def item_rid(root, item):
    """The record id of 「#158」 / 158 (or the record id itself), or None."""
    if re.fullmatch(r"rec[A-Za-z0-9]{6,}", str(item or "").strip()):
        return str(item).strip()
    m = re.search(r"\d+", str(item or ""))
    if not m:
        return None
    try:
        from . import itemstore
        return next((r["record_id"] for r in itemstore.rows(root) if str(r.get("编号")) == m.group(0)), None)
    except Exception:
        return None


def item_label(root, item):
    """「#176」 for an item named by its number or its record id, as the owner sees it."""
    item = str(item or "").strip()
    if not re.fullmatch(r"rec[A-Za-z0-9]{6,}", item):
        return item
    try:
        from . import itemstore
        n = next((r.get("编号") for r in itemstore.rows(root) if r.get("record_id") == item), None)
    except Exception:
        n = None
    return f"#{n}" if n else "这件事"


def overview(root, kind):
    """What the memory page shows for one template: its sources and its versions (newest first)."""
    data = load(root, kind)
    if not data.get("sections"):
        return None
    sources = [{"id": k, "label": source_label(v), "url": v.get("url") or "", "type": v.get("type"), "at": str(v.get("at") or "")[:10],
                "text": _clip(v.get("text"), 300) if v.get("type") in ("feedback", "ai_chat", "meeting", "ai_memory") else ""}
               for k, v in (data.get("sources") or {}).items()]
    history = [{"v": h["v"], "at": str(h.get("at") or "")[5:16].replace("T", " "), "by": h.get("by"), "why": h.get("why"),
                "undone": bool(h.get("undone")), "undoes": h.get("undoes"), "changes": [{"section": c["section"], "before": c.get("before"), "after": c.get("after")}
                                                             for c in h.get("changes") or []][:6]}
               for h in reversed(data.get("history") or [])][:20]
    return {"version": data.get("version") or 0, "sources": sources, "history": history, "needs_prototype": bool(data.get("needs_prototype")),
            "aliases": data.get("aliases") or [], "conflicts": conflicts(data)}


def draft_problem(d):
    """What is wrong with a template change a learning round handed in ("" when fine)."""
    from . import specs
    if not specs.valid(str(d.get("kind") or "")):
        return "template 要写 kind：哪一类交付（模板/ 里的名字）"
    if d.get("section") not in SECTIONS:
        return f"template 的 section 只能是 {'、'.join(SECTIONS)} 之一"
    if not str(d.get("with") or "").strip():
        return "template 要写 with：改成的那一句"
    if not str(d.get("why") or "").strip():
        return "template 要写 why：本人的原话"
    return ""

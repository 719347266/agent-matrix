"""记忆：本人看得懂的三类，读和写都经过这里。

    关于人     本人画像（state/profile.md，memory.py）+ 联系人（state/people，contacts.py）
    关于做法   经验库（state/memory，library.py）+ 交付规格（state/specs，specs.py）+ 范例（pastwork.py，按评审现算）
    关于事情   经历、决定、在等（moments、reminders、expected）、小清档案、评审：跟着事项和项目走，从不当成规矩

底层各自的表和文件不动。

读：AI 作业开头放什么由 `head` 决定，按作业类型只取用得上的几条：
    分拣、提取（triage、chat、meeting、donecheck、organize）  画像摘要 + 通用规矩 + 和这个动作有关的几节经验
    小清写计划、学规矩、整理记忆（plan、learn、tidy）             整个经验库（目录 + 正文快照）+ 画像
    做事（item）                                                 这类活的做法（最多 3 节）+ 这类交付的要求 + 相关的人
    其他                                                         画像 + 共同规矩
  同一条只出现一次：没走计划的事项，做法和相关的人在 事件.md 里（eventbrief 也从这里取），开头不再放目录。

写：AI 改「做法」只走 `learn`（做事交的 memory_drafts、学规矩、整理记忆、和小清聊天时的「记住」）：
    1. 事实（日期、单号、版本号、在等谁、会上定了什么）不进经验库：写进那件事的对话；找不到是哪件事，记一条动态。
    2. 只对一类交付有效的（草稿带 kind），写进那一类的交付规格的「要求」；没有那一类的规格才留在经验库。
    3. 已经有的不再加：几乎一样的跳过，相近的在原处小改那一节；一份经验最多 MAX_SECTIONS 节。
    4. 直接生效、可以撤销（tidy.save），不等本人确认。

迁移（`python -m agent_matrix.memories migrate` / `rollback <备份目录>`）：先整份备份，再把已有数据理成上面的样子。

混元检索增强（hymem.py）是可选的：开了才在背景里附「参考」，和这里并存。
"""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import sys

from .timeutil import TZ

PEOPLE, WAYS, MATTERS = "关于人", "关于做法", "关于事情"

SORTING = {"triage", "chat", "meeting", "mentions", "donecheck", "organize"}
WHOLE = {"plan", "learn", "tidy"}
ACTIONS = {   # what a sorting job does, said the way the 经验库 says when to open a memory (「做什么动作时打开」)
    "triage": "判断新事项要不要做、归谁负责、收进待办",
    "chat": "从聊天里提取待办、判断谁负责、哪些消息该收进待办",
    "meeting": "从会议逐字稿里提取待办、判断谁负责、收进待办",
    "donecheck": "判断事项是不是已经办完",
    "mentions": "判断文档里点名本人的待办是不是已有事项",
    "organize": "把事项归到项目和版本",
}
SORT_WORDS = ("待办", "收进", "收录", "提取", "承接", "负责", "归谁", "分拣", "办完", "群聊", "聊天", "会议", "点名", "交办", "归到项目")
KIND_ACTIONS = {
    "文档": "写文档、写需求、写方案、写周报、写报告",
    "回复": "回复同事、回复客户、发通知、写消息",
    "代码": "读代码、改代码、发 PR、写 SQL、查线上数据",
    "调研": "上网调研、查资料、核对数据、做竞品分析",
    "想法": "构思玩法、想方向、写文案、出点子",
}
WAYS_MAX, WAYS_CAP, MATCH = 3, 4000, 0.3
PROFILE_BRIEF = ("岗位和职责", "公司与产品", "常一起干活的人", "术语表")
PROFILE_BRIEF_CAP = 1200
SPEC_RULES_CAP = 1200
MAX_SECTIONS = 12
SCOPED = re.compile(r"（只在(?:做)?「?([^」）]{1,20})」?时?）")


# ---- 读 ----------------------------------------------------------------------------------------------------

def _similar(a, b):
    from .textmatch import similarity
    return similarity(a, b) if a and b else 0.0


def _scope(title):
    m = SCOPED.search(title)
    return m.group(1).strip() if m else ""


def _same_kind(scope, kind):
    from . import specs
    if not scope:
        return True
    return bool(kind) and (scope == kind or specs.guess(scope) == specs.guess(kind) != "")


def ways(root, *, topic="", actions="", words=(), kind="", limit=WAYS_MAX):
    """[(memory name, section title, section text)]: every section of the general rules, then at most `limit` sections
    of the other memories that are for this action or about this topic. A section kept for one kind of deliverable
    （只在做「需求文档」时） comes only for that kind."""
    general, scored = ranked(root, topic=topic, actions=actions, words=words, kind=kind)
    return general + [x for _, x in scored[:limit]]


def ranked(root, *, topic="", actions="", words=(), kind=""):
    """(general sections, [(score, section)] best first): what `ways` picks from, with the scores (tools/memory_cases.py)."""
    from . import library
    general, scored = [], []
    for e in library.entries(Path(root)):
        for title, text in e["sections"]:
            if not _same_kind(_scope(title), kind):
                continue
            if e["name"] == library.GENERAL:
                general.append((e["name"], title, text))
                continue
            head = f"{title} {e['description']}"
            score = max(_similar(topic, head), _similar(title, topic), _similar(actions, e["description"]), _similar(actions, title))
            if words and any(w in head for w in words):
                score = max(score, MATCH)
            if score >= MATCH:
                scored.append((score, (e["name"], title, text)))
    return general, sorted(scored, key=lambda s: -s[0])


def ways_lines(picked, cap=WAYS_CAP):
    """The picked sections in full, grouped by memory, their headings one level down so a brief's own stay intact."""
    by_file, used = {}, 0
    for name, _, text in picked:
        if used + len(text) > cap:
            break
        by_file.setdefault(name, []).append(re.sub(r"^## ", "### ", text, flags=re.M))
        used += len(text)
    return [f"**{name}**\n\n" + "\n\n".join(texts) for name, texts in by_file.items()]


def ways_block(picked, heading, where=None):
    lines = ways_lines(picked)
    if not lines:
        return ""
    rest = f"\n\n其余经验在 `{where}` 里（`目录.md` 是目录），做到别的动作时再翻。" if where else ""
    return f"## {heading}\n\n" + "\n\n".join(lines) + rest + "\n\n"


def profile_brief(root):
    """关于你 cut to what sorting needs: the job, the products, the people, the words."""
    from . import memory
    text = memory.profile(root)["text"].strip()
    if not text:
        return ""
    parts = re.split(r"(?m)^(?=## )", text)
    kept = [p.strip() for p in parts if p.startswith("## ") and p[3:].split("\n", 1)[0].strip() in PROFILE_BRIEF]
    body = "\n\n".join(kept) if kept else text
    if len(body) > PROFILE_BRIEF_CAP:
        body = body[:PROFILE_BRIEF_CAP].rsplit("\n", 1)[0] + "\n…"
    return "## 本人是谁、在做什么（摘要：岗位、产品、身边的人、常用说法）\n" + body + "\n\n"


def spec_kind(root, kind):
    """The kind whose spec holds the rules for this kind of deliverable: itself when it has one, else the owner's own
    kind of the same sort (需求文档 → 产品需求). "" when there is none."""
    from . import specs
    if not kind:
        return ""
    if specs.text(root, kind):
        return kind
    sort = specs.guess(kind)
    return next((k for k in specs.kinds(root) if sort and specs.guess(k) == sort and specs.text(root, k)), "")


def spec_rules(root, kind):
    """The 「要求」 of this kind's spec: the rules learned for one kind of deliverable, without its template."""
    from . import specs
    kind = spec_kind(root, kind)
    if not kind:
        return ""
    text = specs.text(root, kind)
    m = re.search(r"(?ms)^## 要求\s*\n(.*?)(?=^## |\Z)", text)
    body = m.group(1).strip() if m else ""
    return f"## 「{kind}」这类交付的要求（本人通过和退回过的同类交付里学来的）\n{body[:SPEC_RULES_CAP]}\n\n" if body else ""


def people_lines(root, text, first=()):
    """What 小清 understands about the people this is about (the owner's words first), at most three."""
    from . import contacts
    try:
        known = contacts.about(root, contacts.mentioned(root, text, first))
    except Exception:
        known = []
    return known + source_lines(root, text, first)


def replace_source(root, owner, source, records):
    """One consistent provider snapshot. Local notes and other identities remain independent."""
    from contextlib import closing
    from . import db
    with closing(db.open(root, "xinxiang")) as con, con:
        params = (owner, source)
        for table in ("source_context", "source_refs"):
            con.execute("DELETE FROM " + table + " WHERE owner=? AND source=?", params)
        con.executemany("INSERT INTO source_context VALUES (?,?,?,?,?,?)",
                        ((*params, r["id"], r["kind"], r["name"], json.dumps(r, ensure_ascii=False)) for r in records))
        con.executemany("INSERT OR IGNORE INTO source_refs VALUES (?,?,?,?)",
                        ((*params, r["id"], link) for r in records for link in r["refs"]))


def _source_related(con, owner, source, record):
    if record["kind"] != "person":
        return []
    companies = [k for k in record["refs"] if k.startswith("company:")]
    rows = con.execute("""SELECT name FROM source_context c WHERE owner=? AND source=? AND (
        (kind='company' AND id IN (SELECT value FROM json_each(?))) OR
        id IN (SELECT id FROM source_refs WHERE owner=c.owner AND source=c.source AND target=?) OR
        (kind='deal' AND id IN (SELECT id FROM source_refs WHERE owner=c.owner AND source=c.source
        AND target IN (SELECT value FROM json_each(?))))) ORDER BY kind,name LIMIT 12""",
                       (owner, source, json.dumps(companies), record["id"], json.dumps(companies)))
    return [r[0] for r in rows]


def source_page(root, owner, tab, offset=0):
    from contextlib import closing
    from . import db
    from .sources.context_readers import LABELS
    predicate = "kind='person'" if tab == "people" else "kind!='person'"
    with closing(db.open(root, "xinxiang")) as con:
        rows = con.execute("SELECT source,data FROM source_context WHERE owner=? AND " + predicate
                           + " ORDER BY name,source,id LIMIT 31 OFFSET ?", (owner, offset)).fetchall()
        result = []
        for source, raw in rows[:30]:
            record = json.loads(raw)
            result.append(dict(record, source=LABELS[source], related=_source_related(con, owner, source, record)))
        return {"rows": result, "more": len(rows) > 30}


def _visible_source_owner(root):
    from . import account_gate
    from .sources.context_auth import store_path
    if store_path(root).is_file():
        gate = account_gate.status(root, verify=False)
        if gate["allowed"]:
            return gate["user"]
    return None


def source_lines(root, text, first=()):
    from contextlib import closing
    from . import db
    from .sources.context_readers import LABELS
    owner = _visible_source_owner(root)
    if not owner:
        return []
    with closing(db.open(root, "xinxiang")) as con:
        rows = con.execute("""SELECT source,data FROM source_context WHERE owner=?
            AND kind IN ('person','company','project','deal') AND length(name)>1 AND instr(?,name)>0
            AND name IN (SELECT name FROM source_context WHERE owner=? GROUP BY name HAVING count(*)=1)
            ORDER BY length(name) DESC LIMIT 3""", (owner, " ".join([str(text or ""), *map(str, first)]), owner))
        lines = []
        for source, raw in rows:
            record = json.loads(raw)
            related = _source_related(con, owner, source, record)
            body = "\n".join([record["text"][:600], *related])
            lines.append(f"来源资料（{LABELS[source]}）· {record['name']}\n{body}")
        return lines


def source_events(root):
    from contextlib import closing
    from . import db
    from .sources import context_auth
    owner = _visible_source_owner(root)
    if not owner:
        return []
    active = context_auth.enabled(root)
    with closing(db.open(root, "xinxiang")) as con:
        rows = con.execute("SELECT source,data FROM source_context WHERE owner=? AND kind='event'", (owner,))
        events = []
        for source, raw in rows:
            if source not in active:
                continue
            r = json.loads(raw)
            def stamp(s):
                return {"date" if len(s) == 10 else "datetime": s}
            events.append({"event_id": source + ":" + r["id"], "summary": r["name"], "start_time": stamp(r["start"]),
                           "end_time": stamp(r["end"]), "attendees": r["attendees"], "source": source})
        return events


def _row(root, rid):
    from .snapshot import _snapshot
    return next((r for r in _snapshot(Path(root)).get("rows") or [] if r.get("record_id") == rid), None)


def _one(value):
    from .background import _one
    return _one(value)


def item_topic(row):
    return f"{_one(row.get('标题'))} {_one(row.get('下一步动作'))}"


def item_kinds(root, row, work_kind=None):
    """(kind of work, kind of deliverable) for an item: 小清's plan says the first, the words the second."""
    from . import specs
    from .pastwork import work_kind as guess_work
    words = (_one(row.get("标题")), _one(row.get("下一步动作")))
    return work_kind or guess_work(row), specs.own_kind(root, *words) or specs.guess(*words)


def item_ways(root, row, work_kind=None):
    """(sections, kind of deliverable) for an item. The kind of work brings the lessons for its actions only when it is
    known (小清's plan said it, or the words say what is delivered): a guess of 「文档」 for anything says too little."""
    from .pastwork import work_kind as guess_work
    work, deliverable = item_kinds(root, row, work_kind)
    known = bool(work_kind) or bool(deliverable) or guess_work(row) != "文档"
    return ways(root, topic=item_topic(row), actions=KIND_ACTIONS.get(work, "") if known else "", kind=deliverable), deliverable


def head(root, job, common="", version=""):
    """What goes on top of an AI job's instructions, by the kind of job (see the module's table)."""
    from . import library, memory
    kind, folder = job.get("kind"), job.get("folder")
    room = folder if folder and Path(folder).is_dir() else None
    if kind in WHOLE:
        return library.memory_text(root, room) + memory.profile_text(root) + common + version
    if kind in SORTING:
        block = ways_block(ways(root, actions=ACTIONS.get(kind, ""), words=SORT_WORDS),
                           "你的经验里和这个动作有关的（本人审过的做法，照着判断）")
        return profile_brief(root) + block + common + version
    if kind in {"item", "check"}:
        rid = (job.get("ref") or {}).get("record_id")
        row = _row(root, rid) if rid else None
        where = str(library.snapshot(root, room)) if room and library.entries(root) else None
        report = library.ITEM_MEMORY_REPORT.format(where=where or library.folder(root)) if kind == "item" and where else ""
        if kind == "item" and not job.get("planned"):   # the ways and the people are in 事件.md, right below
            pointer = (f"## 经验库\n\n和这件事有关的经验已经放进下面的事件简报；其余在 `{where}` 里（`目录.md` 是目录），"
                       "做到别的动作时再翻。\n\n" if where else "")
            rules = ""
            if row:   # the spec of its own kind comes in full further down (its 交付规格); the owner's like kind's rules here
                from . import specs
                deliverable = ((specs.read_plan(room) or {}).get("kind") if room else "") or item_kinds(root, row)[1]   # as _stage chose
                rules = "" if specs.text(root, deliverable) else spec_rules(root, deliverable)
            return memory.profile_text(root) + common + version + pointer + rules + report
        block = ""
        if row:
            picked, deliverable = item_ways(root, row, job.get("work_kind"))
            block = ways_block(picked, "你的经验里和这件事相关的（本人审过的做法，照着做；交付时在结果的 memory 里写用了哪几条）", where)
            block += spec_rules(root, deliverable)
            who = people_lines(root, f"{item_topic(row)} {_one(row.get('原话引用'))}")
            if who:
                block += "## 相关的人（小清对TA们的理解；「本人写的」为准。写给TA的东西照TA在意的写）\n\n" + "\n\n".join(who) + "\n\n"
        brief = profile_brief(root) if kind == "check" else ""
        return brief + common + version + block + report
    return memory.profile_text(root) + common + version


# ---- 写 ----------------------------------------------------------------------------------------------------

FACTS = (
    (re.compile(r"(?<!\d)(?:20\d\d[-/.年])?(?:1[0-2]|0?[1-9])-(?:[12]\d|3[01]|0[1-9])(?!\d)|\d{1,2}月\d{1,2}日|20\d\d年"), "日期"),
    (re.compile(r"#\d+|(?<![A-Za-z])[A-Z][A-Z0-9]{1,9}-\d+"), "单号"),
    (re.compile(r"(?<![\d.])\d+\.\d+(?:\.\d+)?\s*(?:版本|版)|(?<![A-Za-z])[vV]\d+(?:\.\d+)+"), "版本号"),
    (re.compile(r"在等|等(?:TA|他|她|对方|[一-龥]{1,4})(?:回复|回来|确认|返岗|反馈|拍板)"), "在等的事"),
    (re.compile(r"会上(?:已经)?(?:定了|定下|决定)|已转发|经办人是|已经上线|已上线"), "已经发生的事"),
)
LABELS = ("**Why:**", "**How to apply:**")


def _rule_lines(text):
    """The do-part of a section: its heading and what to do, without the Why / How to apply lines (they may cite)."""
    return [l for l in str(text or "").splitlines() if l.strip() and not l.strip().startswith(LABELS)]


def fact_in(text):
    """Which fact this rule carries (日期 / 单号 / 版本号 / 在等的事 / 已经发生的事), "" when it is a way of working."""
    said = "\n".join(_rule_lines(text))
    return next((label for pattern, label in FACTS if pattern.search(said)), "")


def _rid_of(root, record_id, why):
    if record_id:
        return record_id
    numbers = set(re.findall(r"#(\d+)", str(why or "")))
    if len(numbers) != 1:
        return None
    from .snapshot import _snapshot
    n = numbers.pop()
    return next((r.get("record_id") for r in _snapshot(Path(root)).get("rows") or [] if str(r.get("编号")) == n), None)


def _park_fact(root, d, label, record_id, job):
    """A fact is the item's, not a way of working: into that item's conversation, or a line in 动态 when there is none."""
    from . import activity, thread
    rule = " ".join(_rule_lines(d.get("body")) or [str(d.get("body") or "")]).replace("## ", "")[:300]
    rid = _rid_of(root, record_id, d.get("why"))
    if rid:
        from hashlib import sha1
        thread.add(root, rid, "ai", "say", f"记下这件事的一条情况（是{label}，不进经验库）：{rule}", driver="小清",
                   dedupe=f"fact:{sha1(rule.encode('utf-8')).hexdigest()[:16]}")
        return f"「{rule[:40]}」是{label}，记进了这件事的对话"
    activity.log(root, "learn", f"没记进经验库：「{rule[:60]}」说的是{label}，找不到是哪件事，没有存", detail=str(d.get("why") or "")[:200])
    return f"「{rule[:40]}」是{label}，找不到是哪件事，没有存"


def _split(text):
    """(heading, do lines, why, how) of one `## ` section."""
    lines = str(text or "").strip().splitlines()
    heading, rest = (lines[0], lines[1:]) if lines and lines[0].startswith("## ") else ("", lines)
    do, why, how = [], "", ""
    for l in rest:
        s = l.strip()
        if s.startswith("**Why:**"):
            why = s[len("**Why:**"):].strip()
        elif s.startswith("**How to apply:**"):
            how = s[len("**How to apply:**"):].strip()
        elif s:
            do.append(l.rstrip())
    return heading, do, why, how


def merge(old, new):
    """The old section with what the new one adds: new do-lines it does not already say, its reason and use joined on."""
    from .textmatch import STRONG
    heading, do, why, how = _split(old)
    _, new_do, new_why, new_how = _split(new)
    for line in new_do:
        if not any(_similar(line, x) >= STRONG or line.strip() == x.strip() for x in do):
            do.append(line)
    join = lambda a, b: a if not b or _similar(a, b) >= STRONG or b in a else (f"{a}；{b}" if a else b)
    why, how = join(why, new_why), join(how, new_how)
    out = "\n".join([heading, *do])
    if why or how:
        out += "\n" + ("\n" if do else "") + "\n".join(x for x in (f"**Why:** {why}" if why else "", f"**How to apply:** {how}" if how else "") if x)
    return out.strip()


def _key_of(title, text):
    do = _rule_lines(text)
    return f"{title} {do[1] if len(do) > 1 else ''}"


def _nearest(entry, title, text):
    """(score, old section text) of the section in this memory that says the closest thing, or (0, None)."""
    best = (0.0, None)
    for t, body in entry["sections"]:
        score = max(_similar(title, t), _similar(_key_of(title, text), _key_of(t, body)))
        if score > best[0]:
            best = (score, body)
    return best


def _shape(root, d):
    """One draft as the drafts to make, and what happened to the rest: nothing new where it is already said, the old
    section revised in place where something close is there, a new section or memory only for what is new."""
    from . import library
    from .textmatch import POSSIBLE, STRONG
    mode = d.get("mode")
    if mode not in ("create", "append") or not str(d.get("body") or "").strip():
        return [d], []
    entries = library.entries(Path(root))
    target = next((e for e in entries if e["name"] == d.get("name")), None) if mode == "append" else None
    new = library.sections(str(d["body"]))
    if mode == "create":   # a memory that is already for this action takes it, instead of one more memory
        desc = str(d.get("description") or "")
        by_desc = max(entries, key=lambda e: _similar(desc, e["description"]), default=None)
        if by_desc and _similar(desc, by_desc["description"]) >= POSSIBLE:
            target = by_desc
        else:
            score = lambda e: max((_nearest(e, t, x)[0] for t, x in new), default=0.0)
            near = max(entries, key=score, default=None)
            target = near if near and score(near) >= POSSIBLE else None
    if target is None:
        return [d], []
    notes, revised, fresh = [], {}, []
    for title, text in new:
        score, old = _nearest(target, title, text)
        if old is not None and score >= STRONG and not set(_split(text)[1]) - set(_split(old)[1]):
            notes.append(f"「{title}」「{target['name']}」里已经有了")
        elif old is not None and score >= POSSIBLE:
            revised[old] = merge(revised.get(old, old), text)
        else:
            fresh.append(text)
    if fresh and len(target["sections"]) + len(fresh) > MAX_SECTIONS:   # full: what is new goes into the closest section
        for text in fresh:
            title = _split(text)[0][3:]
            score, old = _nearest(target, title, text)
            if old is None:
                notes.append(f"「{target['name']}」已经有 {MAX_SECTIONS} 节，「{title}」没加进去")
                continue
            revised[old] = merge(revised.get(old, old), text)
        fresh = []
    why = d.get("why")
    out = []
    for old, body in revised.items():
        if body.strip() == old.strip():
            notes.append(f"「{_split(old)[0][3:]}」「{target['name']}」里已经有了")
        else:
            out.append({"mode": "revise", "name": target["name"], "old_text": old, "body": body, "why": why})
            notes.append(f"在「{target['name']}」原处改了「{_split(old)[0][3:]}」")
    if fresh:
        out.append({"mode": "append", "name": target["name"], "body": "\n\n".join(fresh), "why": why})
    return out, notes


def _to_spec(root, kind, d, job, record_id=None):
    """A lesson for one kind of deliverable goes into the 「要求」 of that kind's spec(s). [] of kinds written. A change to a
    memory template is said in the item's conversation, else in 小清's chat (habits.tell)."""
    from . import specs, tidy
    target = [k for k in specs.kinds(root) if specs.text(root, k) and (k == kind or specs.guess(k) == specs.guess(kind) != "")]
    target = [k for k in target if (specs._meta(root, k).get("by") or "") != "本人"]   # the owner's own spec is theirs
    lines = [l for l in _rule_lines(d.get("body")) if not l.startswith("## ")] or [l[3:] for l in _rule_lines(d.get("body"))]
    rule = "- " + "".join(x.lstrip("- ").strip() for x in lines[:2])
    done = []
    from . import habits
    for k in target:
        if habits.load(root, k).get("sections"):   # a memory template: the right section, one sentence (habits.amend)
            change = habits.amend(root, k, habits.section_of(rule), rule[2:], why=str(d.get("why") or ""),
                                  source={"type": "feedback", "verdict": "要改", "at": datetime.now(TZ).isoformat(timespec="seconds"),
                                          "text": str(d.get("why") or "")[:300]})
            if change:
                habits.tell(root, change, record_id=record_id or habits.item_rid(root, d.get("item")), home=job != "xiaobo-chat")
            done.append(k)
            continue
        before = specs.text(root, k)
        if rule[2:] in before:
            done.append(k)
            continue
        after = add_requirement(before, rule)
        specs._path(root, k).write_text(after + "\n", encoding="utf-8")
        tidy.record_spec(root, k, f"「{k}」的要求加了一条：{rule[2:60]}", str(d.get("why") or "")[:200], before, after)
        done.append(k)
    return done


def add_requirement(text, rule):
    """The spec with one more line under 「## 要求」 (the section is made when there is none)."""
    m = re.search(r"(?ms)^## 要求[ \t]*\n(.*?)(?=^## |\Z)", text)
    if not m:
        return text.rstrip() + f"\n\n## 要求\n{rule}"
    body, tail = m.group(1).rstrip("\n"), text[m.end(1):]
    return text[:m.start(1)] + (body + "\n" if body.strip() else "") + rule + ("\n\n" + tail.lstrip("\n") if tail.strip() else "")


def _scoped(root, kind, d, record_id):
    """A correction for one project goes into that project's own memory in the AIs the owner uses there (nativemem);
    one for this item only stays on the item. Said on the item either way. Returns what happened, in words."""
    from . import thread
    rule = " ".join(str(d.get("with") or d.get("body") or "").split())
    why = str(d.get("why") or "")
    if not rule:
        return "没记：没写要记的那句"
    if d.get("scope") == "item" or not record_id:
        if record_id:
            thread.add(root, record_id, "system", "say", f"只记在这件事上（不进记忆）：{rule}", dedupe=f"item-note:{rule[:80]}")
        return f"只记在这件事上：{rule[:40]}"
    from . import nativemem, ownerdir
    folder = ownerdir.work_folder(root, record_id)
    done = nativemem.remember(root, folder, title=f"{kind or '这个项目'}：{rule[:30]}", rule=rule, why=why,
                              how=f"在这个项目里写「{kind}」时照做" if kind else "在这个项目里做事时照做")
    if not done:
        text = f"这是这个项目的要求，但你在 {folder} 里还没用过 Claude 或 Cindy，没有可写的项目记忆，先只记在这件事上：{rule}"
    else:
        where = "；".join(f"Claude 的项目记忆 {x['path']}" if x["ai"] == "Claude" else f"排进了「待写回 Cindy」，每天整理时段等她在这个文件夹的对话空闲时交给她（{x['message']}）"
                         for x in done)
        text = f"记进了这个项目自己的记忆：{where}"
    thread.add(root, record_id, "system", "say", text, dedupe=f"project-note:{rule[:80]}")
    return text


def learn(root, drafts, job="", *, record_id=None):
    """The one way an AI changes 关于做法. Returns {"added": changes made, "said": what happened, in words}."""
    from . import library, tidy
    proposals, said, specs_written = [], [], 0
    for d in list(drafts or []):
        if not isinstance(d, dict):
            continue
        d = dict(d)
        kind = " ".join(str(d.pop("kind", "") or "").split())
        if d.get("mode") == "template" and d.get("scope") in ("project", "item"):   # not the owner's habit: where it belongs
            from . import habits
            said.append(_scoped(root, kind, d, record_id or habits.item_rid(root, d.get("item"))))
            specs_written += 1
            continue
        if d.get("mode") == "template":   # how one kind is written: that sentence of that section of its template, nothing else
            from . import habits
            change = habits.amend(root, kind, str(d.get("section") or ""), d.get("with") or d.get("body"), old=d.get("replace") or None,
                                  why=str(d.get("why") or ""), by="反馈",
                                  source={"type": "feedback", "verdict": "要改", "item": habits.item_label(root, d.get("item") or record_id or ""),
                                          "at": datetime.now(TZ).isoformat(timespec="seconds"), "text": str(d.get("why") or "")[:300]})
            if change:
                said.append(habits.said(change))
                specs_written += 1
                habits.tell(root, change, record_id=record_id or habits.item_rid(root, d.get("item")),
                            home=job != "xiaobo-chat")   # asked in 小清's chat: its answer says it (with 撤销)
            else:
                said.append(f"「{kind}」的模板里已经有这句了")
            continue
        if d.get("mode") in ("create", "append", "revise"):
            label = fact_in(d.get("body"))
            if label:
                said.append(_park_fact(root, d, label, record_id, job))
                continue
        if kind and d.get("mode") in ("create", "append") and job.startswith("item-"):
            from . import habits   # what the working AI noticed is its own word, not the owner's: never into their template
            if habits.load(root, habits.resolve(root, kind)).get("sections"):
                kind = ""
        if kind and d.get("mode") in ("create", "append"):
            written = _to_spec(root, kind, d, job, record_id)
            if written:
                said.append(f"写进了「{'」「'.join(written)}」的要求")
                specs_written += 1
                continue
            d["body"] = re.sub(r"(?m)^(## .+?)\s*$", lambda m: m.group(1) if SCOPED.search(m.group(1)) else f"{m.group(1)}（只在做「{kind}」时）",
                               str(d.get("body") or ""))
        shaped, notes = _shape(root, d)
        said += notes
        for x in shaped:
            try:
                _, summary, data = library.check_draft(root, x)
            except ValueError as exc:
                said.append(f"没记进去：{exc}")
                continue
            proposals.append(("memory", summary, data["why"], data))
    added = tidy.save(root, proposals, job) if proposals else 0
    return {"added": added + specs_written, "said": said}


# ---- 迁移 ----------------------------------------------------------------------------------------------------

BACKUP = "backup-memory-merge-"
MERGED = "memory:merged"


def _now():
    return datetime.now(TZ)


def backup(root):
    """Copy everything the merge may touch into state/backup-memory-merge-<time>/. Returns its folder."""
    state = Path(root) / "state"
    dest = state / (BACKUP + _now().strftime("%Y%m%d-%H%M%S"))
    dest.mkdir(parents=True)
    copied = []
    for name in ("memory", "specs", "people", "xiaobo/档案"):
        src = state / name
        if src.is_dir():
            shutil.copytree(src, dest / name)
            copied.append(name)
    for name in ("profile.md", "profile_draft.md", "profile_draft.json"):
        if (state / name).is_file():
            shutil.copy2(state / name, dest / name)
            copied.append(name)
    if (state / "xinxiang.db").is_file():   # a consistent copy even while others write (VACUUM INTO)
        from . import db as database
        conn = database.open(root, "xinxiang")
        try:
            conn.execute("VACUUM INTO ?", (str(dest / "xinxiang.db"),))
        finally:
            conn.close()
        copied.append("xinxiang.db")
    (dest / "manifest.json").write_text(json.dumps({"at": _now().isoformat(timespec="seconds"), "copied": copied},
                                                   ensure_ascii=False, indent=1), encoding="utf-8")
    return dest


def _move_scoped(root, log):
    """Sections kept for one kind of deliverable（只在做「需求文档」时） → the 「要求」 of that kind's spec(s)."""
    from . import library, specs
    for e in library.entries(Path(root)):
        for title, text in e["sections"]:
            scope = _scope(title)
            if not scope:
                continue
            target = [k for k in specs.kinds(root) if specs.text(root, k) and specs.guess(k) == specs.guess(scope) != ""
                      and (specs._meta(root, k).get("by") or "") != "本人"]
            if not target:
                log.append(f"经验库「{e['name']}」的「{title}」：没有「{scope}」这类交付的规格，留在经验库")
                continue
            plain = SCOPED.sub("", title).strip()
            do = [l for l in _rule_lines(text) if not l.startswith("## ")]
            rule = "- " + (" ".join(x.lstrip("- ").strip() for x in do) or plain)
            for k in target:
                before = specs.text(root, k)
                if rule[2:] not in before:
                    specs._path(root, k).write_text(add_requirement(before, rule) + "\n", encoding="utf-8")
            entry = library.get(root, e["name"])
            left = entry["body"].replace(text, "").strip()
            left = re.sub(r"\n{3,}", "\n\n", left)
            if left:
                library.save(root, e["name"], library.render(e["name"], entry["description"], left), e["name"])
            else:
                library.delete(root, e["name"])
            log.append(f"经验库「{e['name']}」的「{plain}」搬进了「{'」「'.join(target)}」的要求")


def _people(root, log):
    from .contacts import strip_live
    folder = Path(root) / "state" / "people"
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        text = path.read_text(encoding="utf-8")
        left = strip_live(text)
        if left != text.strip():
            path.write_text(left + "\n", encoding="utf-8")
            log.append(f"联系人「{path.stem}」：「最近和本人在做的事」「接下来怎么跟进」改成展示时现算，文件里不再存")


def _profile(root, log):
    from . import memory
    text = memory.profile(root)["text"]
    first, _, rest = text.partition("\n")
    clean = re.sub(r"[｜|]\s*待本人确认的草稿\s*$", "", first).rstrip()
    if clean != first:
        memory.set_profile(root, clean + "\n" + rest)
        log.append("「关于你」标题去掉了「待本人确认的草稿」")
    for name in ("profile_draft.md", "profile_draft.json"):
        path = Path(root) / "state" / name
        if path.is_file():
            path.unlink()
            log.append(f"旧的「关于你」草稿 {name} 移进了备份")


def migrate(root, *, at=None):
    """Back everything up, then: the old rule table retired (it is already in the 经验库), sections for one kind of
    deliverable moved into that kind's spec, the two live sections out of the people files, the profile's title
    cleaned and its old draft put away. Nothing is deleted that the backup does not hold. Returns {backup, log}."""
    from . import thread
    root = Path(root)
    done = thread.setting(root, MERGED, None)
    if done:
        return {"backup": done.get("backup"), "log": ["已经合并过了"], "again": True}
    dest = backup(root)
    log = ["旧的规矩表停用：8 条有效规矩早已在经验库里，表留着不删，只是不再读"]
    _move_scoped(root, log)
    _people(root, log)
    _profile(root, log)
    thread.set_setting(root, "memory:preferences-retired", (at or _now()).isoformat(timespec="seconds"))
    thread.set_setting(root, MERGED, {"at": (at or _now()).isoformat(timespec="seconds"), "backup": str(dest)})
    (dest / "log.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    return {"backup": str(dest), "log": log}


def rollback(root, dest):
    """Put back what `migrate` changed, from its backup folder. The database is not replaced (the merge only wrote two
    settings, taken away here); its copy stays in the backup for a hand restore."""
    root, dest = Path(root), Path(dest)
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    state = root / "state"
    for name in manifest["copied"]:
        if name == "xinxiang.db":
            continue
        src, here = dest / name, state / name
        if src.is_dir():
            shutil.rmtree(here, ignore_errors=True)
            shutil.copytree(src, here)
        else:
            shutil.copy2(src, here)
    from . import db as database
    db = database.open(root, "xinxiang")
    try:
        with db:
            db.execute("DELETE FROM settings WHERE key IN (?, ?)", (MERGED, "memory:preferences-retired"))
    finally:
        db.close()
    return {"restored": [n for n in manifest["copied"] if n != "xinxiang.db"]}


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="python -m agent_matrix.memories", description="记忆合并：迁移和回退")
    p.add_argument("op", choices=("migrate", "rollback"))
    p.add_argument("backup", nargs="?", help="rollback 时写 migrate 留下的备份目录")
    p.add_argument("--root", default=".")
    a = p.parse_args(argv)
    out = migrate(a.root) if a.op == "migrate" else rollback(a.root, a.backup)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

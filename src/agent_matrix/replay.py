"""回放：拿做过的事，抹掉本人后来说的话，只给小清当初拿得到的材料，看它的计划能不能提前想到本人后来的要求。

tools/blindtest.py（本人手动跑几件看看）和每晚整理时段的自己改进（improve.py：改一句记忆前后各回放一次，比一比）都用这里。
只读：不改事项、不写飞书、不动小清的计划和档案；材料写进给它的文件夹。

    blind_row(row) / blind_brief(text) / came_in(row) / later_words(root, row)
    prepare(root, config, client, rows, row, folder, habits_text=None) → 给小清的说明（习惯.md 换成 habits_text 时就用它）
    score(plan, later) → 计划提前想到了本人后来要求里的几成（0..1；没有可比的 None）
"""
from datetime import datetime
import json
import re

LATER = ("退回意见", "交付物链接", "AI草稿链接", "验收结果", "交付情况", "完成时间", "预做结果摘要")
HIT = 0.5   # a demand counts as foreseen when this share of it is in one sentence of the plan


def blind_row(row):
    """The item as it was when it came in: the owner's later words and what was handed in are taken out; a meeting's
    own requirements merged into it stay (they came with the work, not after it)."""
    out = {k: v for k, v in row.items() if k not in LATER}
    extra = str(row.get("补充材料") or "")
    out["补充材料"] = "\n".join(ln for ln in extra.splitlines() if "并入（会议" in ln or "飞书任务说明" in ln)
    status = row.get("状态")
    out["状态"] = ["未开始"] if status else status
    return out


def blind_brief(text):
    """事件.md without what happened later: the owner's later words, where the work stands, what to do next."""
    keep, skip = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            skip = any(w in line for w in ("本人后来", "做到哪", "接下来", "退回"))
        if not skip:
            keep.append(line)
    return "\n".join(keep)


def came_in(row):
    """The day the item came in, as YYYY-MM-DD ("" if unknown)."""
    value = row.get("创建时间")
    if isinstance(value, (int, float)) and value > 1e11:
        return datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d")
    m = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return m.group(0) if m else ""


def later_words(root, row):
    """What the owner said about it after it came in: send-backs and their own words in its conversation."""
    from . import thread
    said = [ln.strip() for ln in str(row.get("退回意见") or "").splitlines() if ln.strip()]
    for m in (thread.history(root, [row["record_id"]]).get(row["record_id"]) or {}).get("messages", []):
        if m.get("from") == "me" and len(str(m.get("text") or "")) > 6 and not str(m.get("text")).startswith("验收通过"):
            said.append(str(m["text"]).replace("\n", " ")[:200])
    return list(dict.fromkeys(said))


def prepare(root, config, client, rows, row, folder, habits_text=None):
    """The folder 小清 plans in, as it was when the item came in (later documents and versions left out), and the
    instructions it gets. habits_text: the way of writing to give it (习惯.md) — the template as it is, or as a change
    would make it."""
    from . import background, eventbrief, promptfile, xiaobo
    from .drive import common_text
    from .library import memory_text
    from .memory import profile_text
    from .jobstore import now
    b = blind_row(row)
    rows_b = [b if r["record_id"] == row["record_id"] else r for r in rows]
    day = came_in(row)
    found = background.related_docs
    if day:   # documents written after the item came in (earlier rounds' deliverables) would give the answer away
        background.related_docs = lambda *a, **k: [d for d in found(*a, **k) if (d.get("updated") or "9999") < day]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "事件.md").write_text(blind_brief(eventbrief.build(root, row["record_id"], rows_b)), encoding="utf-8")
        (folder / "任务单.md").write_text(background.task_sheet(b, rows_b), encoding="utf-8")
        own = "/base/" + config.base_token if getattr(config, "base_token", "") else ""
        (folder / "背景.md").write_text(background.build(root, client, rows_b, background.with_parent_source(b, rows_b), now(),
                                                       notes="", skip_urls=[own], copy_to=folder), encoding="utf-8")
        if habits_text is not None:
            (folder / "习惯.md").write_text(habits_text + "\n", encoding="utf-8")
        dump = lambda name, data: (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        dump("档案.json", xiaobo.dossiers(root))
        dump("文件夹.json", xiaobo.folder_index(root))
        dump("会话.json", xiaobo.sessions(root))
        dump("会话目录.json", xiaobo.session_dirs(root))
        dump("技能.json", [{k: s[k] for k in ("name", "description", "where")} for s in xiaobo.installed_skills()])
    finally:
        background.related_docs = found
    head = memory_text(root, str(folder)) + profile_text(root) + common_text(root)   # what any job gets first (drive._open)
    replay = (f"\n\n## 这是一次回放\n这件事是 {day} 进来的。只用那天以前就有的资料：{day} 及以后新建或更新的文档、"
              "以及这件事后来交过的版本，一律不看、不引用。\n") if day else ""
    return head + promptfile.read(root, "plan.md") + replay


from .quality import clauses as _clauses  # noqa: E402  (one thing the owner said, clause by clause)


STOP = set("的了和与及或要须必需有写清楚个一张每这那就也都把被让请吧呢吗啊得地着过在是不没好做出给我你他她它们再先还很更最")


def _words(text):
    """The pairs of characters (and the latin words) that carry what a sentence is about, not how it is said."""
    text = str(text or "")
    pairs = {text[i:i + 2] for i in range(len(text) - 1)
             if all("一" <= ch <= "鿿" and ch not in STOP for ch in text[i:i + 2])}
    return pairs | {w.lower() for w in re.findall(r"[A-Za-z]{3,}", text)}


def score(plan, later):
    """How much of what the owner asked for later the plan already says: the share of their demands (each clause of
    what they said) whose words are mostly in the plan. None when there is nothing to compare."""
    text = plan if isinstance(plan, str) else json.dumps(plan or {}, ensure_ascii=False)
    have = _words(text)
    demands = [w for w in (_words(c) for x in later or [] for c in _clauses(x)) if w]
    if not demands or not have:
        return None
    hit = sum(1 for d in demands if len(d & have) / len(d) >= HIT)
    return round(hit / len(demands), 3)

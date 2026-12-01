"""自己改进：每晚整理时段里做一轮——找出拖后腿的记忆，提出改法，用过去的事项回放验证，确实更好才采用。
第二天早上小清在对话里说（tidytime 的整理小结），每条都能撤销；也在「记忆 → 近期自动记录」里。

    weak(root, rep, at_least=2)   拖后腿的记忆：同一类交付里，本人因为模板的同一节（结构、必有内容……）退回过 ≥ at_least 件事
                                   （同一件事退回几次只算一件：一件事上的要求是那件事的，不升格），
                                   而模板那一节没说到本人退回时要的 → 提议在那一节加一句：本人退回原话里说那一节的那句。
                                   带了很多次从没用上的记忆（quality: never_used）已经自动只给目录，这里只量、不再改。
    verify(root, cand, runner, …) 回放那几件被退回的事：只给小清当初的材料，现在的写法、改过的写法各让它写一次计划，
                                   比计划提前想到了几成本人后来的要求（replay.score）。改过的总分更高、而且没有一件变差才算过。
    run(root, config, …)          整理时段调：量 → 找 → 验 → 采用（habits.amend，一版可撤销）。没有能回放的 AI 时只找不改。

一个晚上最多试 MAX_TRIES 条、每条回放 MAX_ITEMS 件（回放要请 AI 写计划，费时间也费额度）。回放比的是计划写得好不好，
所以用设置里「规划用」的模型（和真实写计划时同一个）；一次回放最多 REPLAY_MINUTES 分钟，超时这条就算没试成：记一笔，
不采用，下一晚再试。
"""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil

from .timeutil import TZ

MAX_TRIES, MAX_ITEMS = 1, 2
REPLAY_MINUTES = 30
LAST = "improve:last"


class ReplayTimeout(Exception):
    """A replay ran out of time: this try did not happen (nothing is adopted; the next night tries again)."""


def _clip(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _proposal(section, said):
    """The sentence the owner's send-backs say about this section: the clause of theirs that names it, the most
    repeated one (else the latest)."""
    from . import habits, replay
    from .textmatch import similarity
    pattern = dict(habits.SECTION_WORDS).get(section)
    clauses = [c for s in said for c in replay._clauses(s["text"]) if not pattern or re.search(pattern, c)]
    clauses = [c for c in clauses if habits.SAYS_HOW.search(c)] or clauses   # what they said to do, before what they felt
    if not clauses:
        return ""
    best = max(clauses, key=lambda c: (sum(similarity(c, o) >= 0.5 for o in clauses), clauses.index(c)))
    return _clip(re.sub(r"^(?:\d+[）)、.]|[（(]?\d+[）)])\s*", "", best).strip(" ：:，,"), 90)


def weak(root, rep, at_least=2):
    """[{kind, section, sentence, said, items, why}]: the template sections the owner keeps sending work back for."""
    from . import habits
    from .textmatch import similarity
    out = []
    for section, c in rep["sendbacks"]["by"].items():
        if section not in habits.SECTIONS:
            continue   # 方向和范围 / 其他: about the plan, not the way of writing
        for kind in c["kinds"]:
            said = [s for s in c["said"] if s["kind"] == kind]
            items = list(dict.fromkeys(s["rid"] for s in said))
            if len(items) < at_least or not habits.load(root, kind).get("sections"):
                continue
            sentence = _proposal(section, said)
            have = [l["text"] for lines in habits.load(root, kind)["sections"].values() for l in lines]
            if not sentence or any(similarity(sentence, h) >= 0.5 for h in have):
                continue   # the template already says it (another kind of trouble, not one more sentence)
            out.append({"kind": kind, "section": section, "sentence": sentence, "said": said[-3:], "items": items[-MAX_ITEMS:],
                        "why": f"「{kind}」有 {len(items)} 件事因为「{section}」被退回，模板里没有说到"})
    return out


def _variant(root, kind, cand):
    """The template as the change would make it (in memory only)."""
    from . import habits
    data = json.loads(json.dumps(habits.load(root, kind)))
    data.setdefault("sections", {}).setdefault(cand["section"], []).append({"text": cand["sentence"], "from": []})
    return data


def _habits_text(root, kind, project, data=None):
    from . import habits
    return "\n\n".join(x for x in (habits.block(root, kind, project=project, examples=False, data=data), habits.FLOOR) if x)


def model_runner(root, config, minutes=REPLAY_MINUTES):
    """runner(prompt, folder) → 计划.json (or None): 小清 writes a plan with the model set for planning (设置 → 规划用),
    as the real plan job does (worker.run_job). Raises ReplayTimeout when it runs out of time."""
    from . import taskmodels
    from .engines import engine
    Run, cfg = taskmodels.resolve(Path(root), config, "plan", engine(root, "sort"))

    def run(prompt, folder):
        done = Run(cfg, folder, effort=cfg.extract_effort, timeout_minutes=minutes, ephemeral=True).run(prompt)
        if getattr(done, "timed_out", False):
            raise ReplayTimeout(f"回放超过 {minutes} 分钟")
        try:
            return json.loads((Path(folder) / "计划.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return run


def verify(root, cand, runner, *, config=None, client=None, rows=None, folder=None):
    """Replay the items sent back for it with the way of writing as it is, then as the change would make it.
    {"items": [{rid, old, new}], "old", "new", "better"}."""
    from . import projects, replay
    from .snapshot import _snapshot
    rows = rows if rows is not None else (_snapshot(Path(root)).get("rows") or [])
    folder = Path(folder or Path(root) / "state" / "xiaobo" / "盲测" / ("改进-" + datetime.now(TZ).strftime("%Y%m%d-%H%M")))
    out = []
    for rid in cand["items"][:MAX_ITEMS]:
        row = next((r for r in rows if r.get("record_id") == rid), None)
        if not row:
            continue
        later = replay.later_words(root, row)
        project = (projects.project_for_item(root, rid) or {}).get("name")
        got = {"rid": rid}
        for side, data in (("old", None), ("new", _variant(root, cand["kind"], cand))):
            where = folder / rid / side
            prompt = replay.prepare(root, config, client, rows, row, where, habits_text=_habits_text(root, cand["kind"], project, data))
            try:
                plan = runner(prompt, where)
            except ReplayTimeout as exc:   # this try did not happen: nothing is compared, nothing adopted
                return {"items": out, "old": None, "new": None, "better": False, "timed_out": str(exc), "folder": str(folder)}
            got[side] = replay.score(plan, later)
        if got["old"] is not None and got["new"] is not None:
            out.append(got)
    old, new = sum(x["old"] for x in out), sum(x["new"] for x in out)
    return {"items": out, "old": round(old / len(out), 3) if out else None, "new": round(new / len(out), 3) if out else None,
            "better": bool(out) and new > old and all(x["new"] >= x["old"] for x in out), "folder": str(folder)}


def adopt(root, cand, result):
    """The change, made: one sentence of the template (a version 撤销 takes back), listed with the night's changes."""
    from . import habits, tidy
    why = (f"每晚整理：{cand['why']}；回放 {len(result['items'])} 件，小清的计划提前想到本人后来要求的 "
           f"{result['old']:.0%} → {result['new']:.0%}")
    change = habits.amend(root, cand["kind"], cand["section"], cand["sentence"], why=why, by="整理",
                          source={"type": "feedback", "verdict": "要改", "at": datetime.now(TZ).isoformat(timespec="seconds"),
                                  "text": cand["said"][-1]["text"]})
    if change:
        tidy.record_template(root, change["kind"], change["v"], habits.said(change), why)
    return change


def run(root, config=None, *, runner=None, client=None, at_least=2, rows=None, folder=None, fetch=None, tries=MAX_TRIES):
    """One round of it (the nightly tidy-up calls this). Returns {report, candidates, verified, adopted}."""
    from . import activity, quality
    from .thread import set_setting
    rep = quality.report(root, fetch=fetch)
    quality.save(root, rep)
    cands = weak(root, rep, at_least)
    verified, adopted = [], []
    for cand in cands[:tries]:
        if runner is None:
            verified.append({**cand, "result": None})
            continue
        try:
            result = verify(root, cand, runner, config=config, client=client, rows=rows, folder=folder)
        except Exception as exc:
            activity.swallowed(root, "improve.verify", exc)
            continue
        verified.append({**cand, "result": result})
        if result.get("timed_out"):
            activity.log(root, "learn", f"每晚整理没试成：「{cand['kind']}」的「{cand['section']}」加一句「{_clip(cand['sentence'], 40)}」，"
                                        f"{result['timed_out']}，没改，下一晚再试")
            continue
        change = adopt(root, cand, result) if result["better"] else None
        if change:
            adopted.append(change)
        activity.log(root, "learn", (f"每晚整理试了一条：「{cand['kind']}」的「{cand['section']}」加一句「{_clip(cand['sentence'], 40)}」，"
                                     f"回放 {len(result['items'])} 件 {result['old']} → {result['new']}，"
                                     + ("更好，采用了（能撤销）" if change else "没更好，没改")))
    set_setting(root, LAST, {"at": datetime.now(TZ).isoformat(timespec="seconds"), "lines": quality.lines(rep),
                             "tried": [{k: v for k, v in c.items() if k != "said"} for c in verified],
                             "adopted": [{"kind": c["kind"], "v": c["v"]} for c in adopted]})
    return {"report": rep, "candidates": cands, "verified": verified, "adopted": adopted}


def tidy_hook(root):
    """整理时段里的这件事（tidytime.HOOK_LIST）：一轮做一次。0 = 做完了。"""
    from .config import load
    root = Path(root)
    config = load(root / "config.yaml")
    client = None
    try:
        from .feishu import Feishu
        from .itemstore import reads_feishu
        client = Feishu(config, root) if reads_feishu(config) else None
    except Exception:
        client = None
    run(root, config, runner=model_runner(root, config), client=client)
    return 0


def demo_copy(root, dest):
    """A copy of the data to try it on first: state/ without the big logs and the backups (nothing of the original is
    touched). Returns the copy's root."""
    dest = Path(dest)
    skip = shutil.ignore_patterns("backup*", "*.bak*", "*-wal", "*-shm", "hy_memory", "meeting-transcripts", "chat-batches", "cards", "盲测")
    shutil.copytree(Path(root) / "state", dest / "state", ignore=skip, dirs_exist_ok=True)
    from . import db as database
    for name in ("xinxiang", "items", "state"):   # a consistent copy of each database, its WAL included
        src = Path(root) / "state" / f"{name}.db"
        if src.is_file():
            (dest / "state" / f"{name}.db").unlink(missing_ok=True)
            database.backup(src, dest / "state" / f"{name}.db")
    return dest

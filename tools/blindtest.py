"""盲测：拿做过的事，抹掉本人后来说的话，只给小清当初拿得到的材料，看它的计划能不能提前想到本人后来的要求。

    python tools/blindtest.py --root <超级清单目录> 118 45 94       (按编号；用本机 Claude 跑小清的计划)

只读：不改事项、不写飞书、不动小清的计划和档案。结果写在 <超级清单目录>/state/xiaobo/盲测/ 下（本机，不进仓库）：
每件一个文件夹（小清拿到的材料、它写的 计划.json），加一份 结果.json：每件的计划要点，和本人后来说的话放在一起对照。
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

LATER = ("退回意见", "交付物链接", "AI草稿链接", "验收结果", "交付情况", "完成时间", "预做结果摘要")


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
    from agent_matrix import thread
    said = [ln.strip() for ln in str(row.get("退回意见") or "").splitlines() if ln.strip()]
    for m in (thread.history(root).get(row["record_id"]) or {}).get("messages", []):
        if m.get("from") == "me" and len(str(m.get("text") or "")) > 6 and not str(m.get("text")).startswith("验收通过"):
            said.append(str(m["text"]).replace("\n", " ")[:200])
    return list(dict.fromkeys(said))


def prepare(root, config, client, rows, row, folder):
    from agent_matrix import background, eventbrief, xiaobo
    from agent_matrix.drive import common_text
    from agent_matrix.library import memory_text
    from agent_matrix.memory import profile_text
    from agent_matrix import promptfile
    from agent_matrix.jobstore import now
    b = blind_row(row)
    rows_b = [b if r["record_id"] == row["record_id"] else r for r in rows]
    day = came_in(row)
    found = background.related_docs
    if day:   # documents written after the item came in (earlier rounds' deliverables) would give the answer away
        background.related_docs = lambda *a, **k: [d for d in found(*a, **k) if (d.get("updated") or "9999") < day]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "事件.md").write_text(blind_brief(eventbrief.build(root, row["record_id"], rows_b)), encoding="utf-8")
    (folder / "任务单.md").write_text(background.task_sheet(b, rows_b), encoding="utf-8")
    own = "/base/" + config.base_token if getattr(config, "base_token", "") else ""
    (folder / "背景.md").write_text(background.build(root, client, rows_b, background.with_parent_source(b, rows_b), now(),
                                                   notes="", skip_urls=[own], copy_to=folder), encoding="utf-8")
    dump = lambda name, data: (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    dump("档案.json", xiaobo.dossiers(root))
    dump("文件夹.json", xiaobo.folder_index(root))
    dump("会话.json", xiaobo.sessions(root))
    dump("会话目录.json", xiaobo.session_dirs(root))
    dump("技能.json", [{k: s[k] for k in ("name", "description", "where")} for s in xiaobo.installed_skills()])
    background.related_docs = found
    head = memory_text(root, str(folder)) + profile_text(root) + common_text(root)   # what any job gets first (drive._open)
    replay = (f"\n\n## 这是一次回放\n这件事是 {day} 进来的。只用那天以前就有的资料：{day} 及以后新建或更新的文档、"
              "以及这件事后来交过的版本，一律不看、不引用。\n") if day else ""
    return head + promptfile.read(root, "plan.md") + replay


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--engine", default="claude")
    ap.add_argument("--minutes", type=int, default=15)
    ap.add_argument("numbers", nargs="+", type=int)
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    from agent_matrix import xiaobo
    from agent_matrix.config import load
    from agent_matrix.engines import run_class
    from agent_matrix.workenv import project
    from agent_matrix.workflow import Gateway
    config = load(root / "config.yaml")
    with project(root, config) as (client, state):
        rows = Gateway(client, state).rows()
        by_n = {int(str(r.get("编号"))): r for r in rows if str(r.get("编号") or "").isdigit()}
        out_dir = root / "state" / "xiaobo" / "盲测" / datetime.now().strftime("%Y%m%d-%H%M")
        jobs = []
        for n in args.numbers:
            row = by_n.get(n)
            if not row:
                print(f"#{n} 没找到", flush=True)
                continue
            folder = out_dir / str(n)
            jobs.append((n, row, folder, prepare(root, config, client, rows, row, folder)))
    results = []
    for n, row, folder, prompt in jobs:
        print(f"#{n} 小清在写计划…", flush=True)
        run = run_class(args.engine)(config, folder, timeout_minutes=args.minutes, ephemeral=True).run(prompt)
        try:
            data = json.loads((folder / "计划.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        plan, problems = xiaobo.validate(data, skills=xiaobo.installed_skills(), folders_ok=lambda f: xiaobo.allowed(root, f))
        results.append({"n": n, "title": str(row.get("标题") or ""), "timed_out": bool(getattr(run, "timed_out", False)),
                        "problems": problems, "plan": plan if not problems else data, "later": later_words(root, row)})
        print(f"#{n} 完成：{'可用' if not problems else '有问题：' + '；'.join(problems)[:120]}", flush=True)
    (out_dir / "结果.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out_dir / "结果.json")


if __name__ == "__main__":
    main()

"""盲测：拿做过的事，抹掉本人后来说的话，只给小清当初拿得到的材料，看它的计划能不能提前想到本人后来的要求。

    python tools/blindtest.py --root <超级清单目录> 118 45 94       (按编号；用Claude 跑小清的计划)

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

from agent_matrix.replay import blind_brief, blind_row, came_in, later_words, prepare, score  # noqa: E402,F401  (the core lives in the package: the nightly self-improvement replays with it too)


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
        later = later_words(root, row)
        results.append({"n": n, "title": str(row.get("标题") or ""), "timed_out": bool(getattr(run, "timed_out", False)),
                        "problems": problems, "plan": plan if not problems else data, "later": later, "score": score(data, later)})
        print(f"#{n} 完成：{'可用' if not problems else '有问题：' + '；'.join(problems)[:120]}", flush=True)
    (out_dir / "结果.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out_dir / "结果.json")


if __name__ == "__main__":
    main()

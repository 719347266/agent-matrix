"""给记忆召回打分：拿一套人工标好答案的题跑召回，用 ranx 算标准检索指标。

    uv run --with ranx python tools/eval_recall.py --root <数据目录> golden.jsonl
    uv run --with ranx python tools/eval_recall.py --root <数据目录> golden.jsonl --min 0.3 0.34 0.4   (比较几个阈值)
    uv run --with ranx --with hy-memory==2.0.17 python tools/eval_recall.py --root <数据目录> golden.jsonl \\
        --hymem <评测用目录> [--index]                                                          (再评检索增强)

题库每行一道题，expected 是应该召回的 moments.id（人工标，不要用召回结果反推）：
    {"query": "退款审批要谁签字", "expected": [12, 47]}
    {"query": "Jira 同步频率", "expected": []}          ← 本该什么都不召回的题，单独算误召率

改相似度、阈值或排序后用同一个数据目录、同一份题库再跑一遍，比前后分数。

--hymem：在<评测用目录>里另建一个 Hy Memory 库（不碰线上 state/hy_memory），把数据目录里的会议记忆按线上同样的
写法写进去，每条带上 moments.id，检索结果靠它对回题库答案。写入要调本人配置的大模型和向量接口（每条大约一次
大模型调用），所以只有加 --index 才写；写过的记下来，下次只补新的。对不回 id 的结果算作答错，单独报个数。
"""
import argparse
import json
from pathlib import Path
import sys
import warnings

warnings.filterwarnings("ignore")  # ponytail: ranx/numba 导入时的 SyntaxWarning 等噪音，与结果无关
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ranx import Qrels, Run, evaluate  # noqa: E402

from agent_matrix import config as configfile, hymem, memory  # noqa: E402

METRICS = ["recall@{k}", "precision@{k}", "mrr", "ndcg@{k}"]


def load(path):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    for i, r in enumerate(rows):
        r["qid"] = f"q{i}"
    return rows


def score(rows, got, k):
    """got: qid → recalled moment ids (as strings), best first."""
    has = [r for r in rows if r["expected"]]
    empty = [r for r in rows if not r["expected"]]
    out = {}
    if has:
        qrels = Qrels({r["qid"]: {str(i): 1 for i in r["expected"]} for r in has})
        # ranx needs a score per doc and at least one doc per query: rank order becomes the score,
        # a query that recalled nothing gets a placeholder that can never be relevant
        run = Run({r["qid"]: {d: float(k - n) for n, d in enumerate(got[r["qid"]])} or {"_none": 0.0} for r in has})
        out = evaluate(qrels, run, [m.format(k=k) for m in METRICS])
    if empty:
        out["误召率"] = sum(bool(got[r["qid"]]) for r in empty) / len(empty)
    return out


def run_recall(root, rows, k):
    return {r["qid"]: [str(m["id"]) for m in memory.recall(root, r["query"], limit=k)] for r in rows}


def hy_client(root, cfg, where, index):
    """A Hy Memory store of its own under `where`, holding root's moments written the way backfill writes them."""
    client = hymem.client(where, cfg)   # its data lives in <where>/state/hy_memory
    Path(where).mkdir(parents=True, exist_ok=True)
    done_path = Path(where) / "indexed.json"
    done = set(json.loads(done_path.read_text())) if done_path.exists() else set()
    todo = [m for m in memory.moments(root, limit=100000) if m["id"] not in done]
    if todo and not index:
        sys.exit(f"Hy Memory 评测库还差 {len(todo)} 条会议记忆没写入（已写 {len(done)} 条）。"
                 f"写入要调大模型接口，确认后加 --index 再跑。")
    for n, m in enumerate(todo, 1):
        client.add(hymem.moment_text(m), user_id=hymem.USER, meta={"moment_id": m["id"]})
        done.add(m["id"])
        done_path.write_text(json.dumps(sorted(done)))   # after each one: an interrupted run resumes here
        print(f"\r写入 {n}/{len(todo)}", end="", flush=True)
    if todo:
        print()
    return client


def run_hymem(client, rows, k):
    """Same search call and result order as hymem.search; each hit mapped back to the moment(s) it came from."""
    got, unmatched = {}, 0
    for r in rows:
        ids = []
        for m in hymem.hits(client.search(r["query"][:500], user_ids=[hymem.USER], limit=k)):
            # meta is a list: one entry per write merged into this memory
            mine = [str(x["moment_id"]) for x in m.get("meta") or [] if isinstance(x, dict) and x.get("moment_id")]
            if not mine:
                unmatched += 1
                mine = [f"_hy:{m.get('memory_id')}"]   # counts as wrong
            ids += [d for d in mine if d not in ids]
        got[r["qid"]] = ids[:k]
    return got, unmatched


def report(name, rows, got, k, verbose):
    print(f"\n{name}  " + "  ".join(f"{m}={v:.3f}" for m, v in score(rows, got, k).items()))
    if verbose:
        for r in rows:
            want, have = {str(i) for i in r["expected"]}, got[r["qid"]]
            miss, wrong = want - set(have), [d for d in have if d not in want]
            if miss or wrong:
                print(f"  {r['query']}  漏 {sorted(miss) or '-'}  多 {wrong or '-'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("golden")
    ap.add_argument("--root", required=True, help="含 state/xinxiang.db 的数据目录")
    ap.add_argument("-k", type=int, default=5, help="取前几条（默认 5，与 memory.recall 线上一致）")
    ap.add_argument("--min", type=float, nargs="*", help="试几个 RECALL_MIN，不给就用代码里的值")
    ap.add_argument("--hymem", metavar="DIR", help="再评检索增强：评测用 Hy Memory 库放这里")
    ap.add_argument("--index", action="store_true", help="允许把还没写入的会议记忆写进评测库（会调大模型接口）")
    ap.add_argument("--config", type=Path, help="接口配置，默认 <数据目录>/config.yaml")
    ap.add_argument("-v", action="store_true", help="逐题列出没召回到的和召回错的")
    a = ap.parse_args()

    rows = load(a.golden)
    print(f"{len(rows)} 道题（{sum(not r['expected'] for r in rows)} 道应为空），k={a.k}")
    for t in a.min or [memory.RECALL_MIN]:
        memory.RECALL_MIN = t
        report(f"recall  RECALL_MIN={t}", rows, run_recall(a.root, rows, a.k), a.k, a.v)

    if a.hymem:
        cfg = configfile.load(a.config or Path(a.root) / "config.yaml")
        cfg = cfg.model_copy(update={"memory_boost_enabled": True})   # 评测不依赖应用里的开关，只要接口填全
        if not hymem.ready(cfg):
            sys.exit("检索增强的接口没填全（地址、Key、大模型、向量模型），或没装 hy-memory（加 --with hy-memory==2.0.17）")
        got, unmatched = run_hymem(hy_client(a.root, cfg, a.hymem, a.index), rows, a.k)
        report("hymem", rows, got, a.k, a.v)
        if unmatched:
            print(f"  另有 {unmatched} 条检索结果对不回会议记忆（Hy Memory 合成或改写的），按答错算")


if __name__ == "__main__":
    main()

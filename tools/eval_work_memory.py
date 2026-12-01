"""给「做事」用到的记忆打分，只读本机数据，不调模型。改动前后各跑一次，用 --since 只看改动之后的。

    .venv/bin/python tools/eval_work_memory.py [--root .] [--since 2026-12-01T14:15]

经验库（state/memory）：每件事该读哪几份经验，对照 state/eval/library_golden.jsonl（人工核对过的答案），
    和 AI 在 结果.json 的 memory 里自报读了哪些比。只拿那件事当时目录（记忆/目录.md）里已有的经验要求它。
    「做事通用规矩」每次都读，单独去掉再算一遍。
做事的记忆（我的交付物）：
    类型覆盖  你审过的交付里，记上了具体类型（不是空、不是「其他」）的比例：没类型就找不到同类范例
    召回覆盖  交给 AI 的 背景.md 里，带上了同类通过范例 / 同类退回原因的比例
    一次通过  你审过的交付里，第一次审就「通过」的比例（只作参考，受事情难易影响大）
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys

GENERAL = "做事通用规矩"


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def library(root):
    golden = Path(root) / "state/eval/library_golden.jsonl"
    if not golden.exists():
        return print("经验库：没有题库 state/eval/library_golden.jsonl，跳过")
    lib = {p.stem: p.read_text(encoding="utf-8") for p in (Path(root) / "state/memory").glob("*.md")}

    def name(x):   # 「名字#小节」→ 名字；早期的一句话规矩 → 现在收着它的那份经验
        n = x.split("#")[0].strip()
        hits = [k for k, t in lib.items() if n[:10] in t]
        return n if n in lib else (hits[0] if len(hits) == 1 else f"?{n}")

    rows = []
    for g in (json.loads(line) for line in golden.read_text(encoding="utf-8").splitlines() if line.strip()):
        work = Path(root) / "state/work" / g["job"]
        said = (_json(work / "结果.json") or {}).get("memory")
        if said is None:
            continue
        index = work / "记忆/目录.md"
        seen = {k for k in lib if f"- {k} —" in index.read_text(encoding="utf-8")} if index.exists() else set(lib)
        rows.append((g, {name(x) for x in said}, seen))
    print(f"经验库：{len(rows)} 件有自报（题库里其余的没写 memory，不计分）")
    for drop in (set(), {GENERAL}):
        recalls, hit, opened = [], 0, 0
        for g, got, seen in rows:
            want = (set(g["expected"]) & seen) - drop
            got = got - set(g.get("unsure") or []) - drop
            if want:
                recalls.append(len(want & got) / len(want))
            hit, opened = hit + len(want & got), opened + len(got)
        label = "不含通用规矩" if drop else "含通用规矩  "
        print(f"  {label} 查全率 {sum(recalls) / len(recalls):.2f}（{len(recalls)} 件）  准确率 "
              + (f"{hit / opened:.2f}（{opened} 次打开）" if opened else "-"))


def work_memory(root, since):
    db = sqlite3.connect(Path(root) / "state/xinxiang.db")
    try:
        rows = db.execute("SELECT record_id, at, verdict, coalesce(template,'') FROM outcomes WHERE at >= ? ORDER BY at", (since,)).fetchall()
    finally:
        db.close()
    print(f"\n做事的记忆（{since + ' 起' if since else '全部历史'}）")
    if rows:
        typed = sum(t not in ("", "其他") for *_, t in rows)
        first = {}
        for rid, _, verdict, _ in rows:
            first.setdefault(rid, verdict)
        print(f"  类型覆盖 {typed}/{len(rows)} = {typed / len(rows):.0%}（审核记录）")
        print(f"  一次通过 {sum(v == '通过' for v in first.values())}/{len(first)} = "
              f"{sum(v == '通过' for v in first.values()) / len(first):.0%}（件）")
    else:
        print("  这段时间还没有审核记录")
    cut = datetime.fromisoformat(since).timestamp() if since else 0
    packs = [p for p in (Path(root) / "state/work").glob("*/背景.md") if p.stat().st_mtime >= cut]
    if packs:
        texts = [p.read_text(encoding="utf-8", errors="ignore") for p in packs]
        ex = sum("本人通过过的交付" in t for t in texts)
        why = sum("最近被退回的原因" in t for t in texts)
        print(f"  召回覆盖 带范例 {ex}/{len(packs)} = {ex / len(packs):.0%}，带退回原因 {why}/{len(packs)} = {why / len(packs):.0%}（背景.md）")
    else:
        print("  这段时间还没有新的 背景.md")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".")
    ap.add_argument("--since", default="", help="只看这个时间之后的（ISO，如 2026-12-01T14:15）")
    a = ap.parse_args()
    library(a.root)
    work_memory(a.root, a.since)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from agent_matrix import quality   # the same measures the nightly round keeps (state/quality/)
    print("\n按类型（quality.py）")
    for line in quality.lines(quality.report(Path(a.root), a.since)):
        print("  " + line)


if __name__ == "__main__":
    main()

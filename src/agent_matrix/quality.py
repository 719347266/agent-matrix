"""量：每一类交付做得怎么样，带给 AI 的记忆用上了没有。只读本机数据，不调模型（改稿量要读回文档时由调用方给 fetch）。

    report(root, since="", fetch=None) → {
        "kinds":     {类型: {"items", "first_pass", "rate"}}         一次通过率：本人第一次审就「通过」的件数 / 审过的件数
        "sendbacks": {"total", "by": {原因类: {"count", "kinds": {类型: n}, "said": [本人原话…]}}}
                                                                 退回 / 要改的原因按模板的节分类（结构、必有内容…），
                                                                 另有「方向和范围」（简报变了、做偏了、整份重做）和「其他」
        "edits":     {"items", "avg", "by_kind": {类型: {"items", "avg"}}, "each": [...]}
                                                                 本人对 AI 稿改了多少：AI 交的 交付.md 和本人通过后文档现在的
                                                                 正文比，改动的比例（0 = 原样用，1 = 全换了）；没给 fetch 不算
        "memory":    {"runs", "given", "used", "rate", "never_used": [...], "by": {名字: {"given", "used"}}}
                                                                 带入记忆的使用率：每轮 带了什么.json 里给了的（必带、全文、
                                                                 目录）和 结果.json 的 used 里 AI 说用到的
    }
    lines(report) → 给本人看、写进日志的几行

退回原因分类和记忆模板的节用同一套词（habits.section_of），所以「哪一节老被退回」能直接对上模板的那一节（improve.py 用它）。
"""
from datetime import datetime
from difflib import SequenceMatcher
import json
from pathlib import Path
import re

from .timeutil import TZ

DIRECTION = re.compile(r"方向|范围|简报|不要做|不做|重新做|重做|整份|不是要|偏了|跑题|不围绕|不写需求|(?i:wrong direction|scope|start over|redo)")
SENT_BACK = ("退回", "要改")
NEVER_USED_AFTER = 5     # given this many times in full and never used: it is not pulling its weight


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def reason_class(reason):
    """Which part of the way of writing one thing the owner said is about: a template section (结构, 必有内容 …),
    方向和范围, or 其他."""
    from . import habits
    text = str(reason or "")
    if not text.strip():
        return "其他"
    if DIRECTION.search(text):
        return "方向和范围"
    found = [(m.start(), name) for name, pattern in habits.SECTION_WORDS for m in [re.search(pattern, text)] if m]
    return min(found)[1] if found else "其他"


def clauses(text):
    """One thing the owner said, clause by clause: what each part asks for."""
    parts = re.split(r"[。；;！!？?\n]|\d[）)、]|[，,](?=[^，,]{8,})", str(text or ""))
    return [p.strip(" ，,：:、") for p in parts if len(re.sub(r"[\W_]", "", p)) >= 4]


def reason_classes(reason):
    """Everything one send-back is about, clause by clause (「整份重做……必须有原型」 is 方向和范围 and 必有内容)."""
    found = list(dict.fromkeys(reason_class(c) for c in clauses(reason)))
    return [c for c in found if c != "其他"] or [reason_class(reason)]


def _kind(root, rid, template):
    """The item's kind of deliverable: what its review or its run said, else what its title says (需求、方案 …)."""
    from . import habits, memory, specs
    kind = template if template and template != "其他" else memory.item_kind(root, rid)
    if not kind:
        try:
            from .snapshot import _snapshot
            row = next((r for r in _snapshot(Path(root)).get("rows") or [] if r.get("record_id") == rid), {})
            title = " ".join(str(x) for x in (row.get("标题"), row.get("下一步动作")) if x)
            kind = (specs.own_kind(root, title) or specs.guess(title)) if title else ""
        except Exception:
            kind = ""
    return habits.resolve(root, kind) if kind else "未分类"


def _outcomes(root, since=""):
    from . import db as database
    con = database.read(Path(root) / "state" / "xinxiang.db")
    try:
        return con.execute("SELECT record_id, at, verdict, coalesce(reason,''), coalesce(template,'') FROM outcomes "
                           "WHERE at >= ? ORDER BY at, id", (since or "",)).fetchall()
    except Exception:
        return []
    finally:
        con.close()


def first_pass(root, since=""):
    """{kind: {items, first_pass, rate}}: of the items the owner reviewed, how many passed the first time."""
    first, kinds = {}, {}
    for rid, _, verdict, _, template in _outcomes(root, since):
        first.setdefault(rid, verdict)
        if template and template != "其他":
            kinds[rid] = template
    out = {}
    for rid, verdict in first.items():
        k = out.setdefault(_kind(root, rid, kinds.get(rid, "")), {"items": 0, "first_pass": 0})
        k["items"] += 1
        k["first_pass"] += verdict == "通过"
    for k in out.values():
        k["rate"] = round(k["first_pass"] / k["items"], 2) if k["items"] else 0.0
    return out


def sendbacks(root, since=""):
    """Why the owner sent work back, by the part of the way of writing it is about, with their own words."""
    by, total = {}, 0
    kinds = {}
    for rid, _, verdict, reason, template in _outcomes(root, since):
        if template and template != "其他":
            kinds[rid] = template
        if verdict not in SENT_BACK:
            continue
        total += 1
        kind = _kind(root, rid, kinds.get(rid, template))
        for name in reason_classes(reason):
            c = by.setdefault(name, {"count": 0, "kinds": {}, "said": [], "items": []})
            c["count"] += 1
            c["kinds"][kind] = c["kinds"].get(kind, 0) + 1
            if reason.strip():
                c["said"].append({"rid": rid, "kind": kind, "text": " ".join(reason.split())[:400]})
            if rid not in c["items"]:
                c["items"].append(rid)
    return {"total": total, "by": dict(sorted(by.items(), key=lambda kv: -kv[1]["count"]))}


def _plain(text):
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)", r"\1", str(text or ""))
    return re.sub(r"[#>*`|_\-\s]+", "", text)


def changed(ai, now):
    """How much of the AI's draft the owner changed: 0 kept as it was … 1 all rewritten."""
    a, b = _plain(ai), _plain(now)
    if not a or not b:
        return None
    return round(1 - SequenceMatcher(None, a, b, autojunk=False).ratio(), 2)


def edits(root, fetch=None, since=""):
    """For items the owner passed whose document is online: the AI's 交付.md against the document as it reads now.
    fetch(url) → text (None when it cannot be read). No fetch: nothing measured (it reads the owner's documents)."""
    if not fetch:
        return {"items": 0, "avg": None, "by_kind": {}, "each": []}
    from . import thread
    passed = {rid: template for rid, _, verdict, _, template in _outcomes(root, since) if verdict == "通过"}
    history = thread.history(root, list(passed)) if passed else {}
    each = []
    for rid, template in passed.items():
        delivered = [d for d in (history.get(rid) or {}).get("deliverables") or [] if d.get("url")]
        draft = Path(root) / "state" / "work" / rid / "交付.md"
        if not delivered or not draft.is_file():
            continue
        try:
            now = fetch(delivered[-1]["url"])
        except Exception:
            now = None
        ratio = changed(draft.read_text(encoding="utf-8", errors="ignore"), now) if now else None
        if ratio is not None:
            each.append({"rid": rid, "kind": _kind(root, rid, template), "changed": ratio, "url": delivered[-1]["url"]})
    by_kind = {}
    for e in each:
        k = by_kind.setdefault(e["kind"], {"items": 0, "sum": 0.0})
        k["items"] += 1
        k["sum"] += e["changed"]
    return {"items": len(each), "avg": round(sum(e["changed"] for e in each) / len(each), 2) if each else None,
            "by_kind": {k: {"items": v["items"], "avg": round(v["sum"] / v["items"], 2)} for k, v in by_kind.items()}, "each": each}


def memory_use(root):
    """Of the memories brought to the AI (带了什么.json, each run), how many it said it used (结果.json used)."""
    from . import briefing
    runs, given, used, by = 0, 0, 0, {}
    for folder in sorted((Path(root) / "state" / "work").glob("*")) if (Path(root) / "state" / "work").is_dir() else []:
        manifest = _json(folder / briefing.MANIFEST)
        result = _json(folder / "结果.json") or {}
        if not manifest:
            continue
        said = [str(x) for x in result.get("used") or [] if str(x).strip()]
        runs += 1
        for x in manifest.get("items") or []:
            name = x.get("name") or x.get("key")
            hit = any(s in name or name in s or s in str(x.get("path") or "") for s in said)
            b = by.setdefault(name, {"given": 0, "used": 0, "tier": x.get("tier")})
            b["given"] += 1
            b["used"] += hit
            given += 1
            used += hit
    counts = briefing.usage(root)   # kept across runs: the memories from the owner's other AIs
    never = sorted([k for k, c in counts.items() if c.get("given", 0) >= NEVER_USED_AFTER and not c.get("used")])
    return {"runs": runs, "given": given, "used": used, "rate": round(used / given, 2) if given else None, "by": by,
            "never_used": never, "counts": counts}


def report(root, since="", fetch=None):
    return {"at": datetime.now(TZ).isoformat(timespec="seconds"), "since": since, "kinds": first_pass(root, since),
            "sendbacks": sendbacks(root, since), "edits": edits(root, fetch, since), "memory": memory_use(root)}


def lines(r):
    """The report in a few plain lines."""
    out = []
    for kind, k in sorted(r["kinds"].items(), key=lambda kv: -kv[1]["items"]):
        out.append(f"「{kind}」审过 {k['items']} 件，一次通过 {k['first_pass']} 件（{k['rate']:.0%}）")
    sb = r["sendbacks"]
    if sb["total"]:
        out.append(f"退回和要改 {sb['total']} 次，说到：" + "、".join(f"{name} {c['count']} 次" for name, c in sb["by"].items()))
    e = r["edits"]
    if e["items"]:
        out.append(f"本人通过后又改了的：{e['items']} 件，平均改动 {e['avg']:.0%}（" +
                   "、".join(f"「{k}」{v['avg']:.0%}" for k, v in e["by_kind"].items()) + "）")
    m = r["memory"]
    if m["given"]:
        out.append(f"带给 AI 的记忆：{m['runs']} 轮共给了 {m['given']} 条，AI 说用到 {m['used']} 条（{m['rate']:.0%}）")
    if m["never_used"]:
        out.append(f"带了 {NEVER_USED_AFTER} 次以上从没用上的：{len(m['never_used'])} 条（已经只给目录）")
    return out or ["还没有审过的交付，没有可量的"]


def save(root, r):
    """Kept for the owner and for the next round to compare with: state/quality/<date>.json."""
    folder = Path(root) / "state" / "quality"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{r['at'][:10]}.json"
    path.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m agent_matrix.quality", description="量：一次通过率、退回原因、改稿量、记忆使用率")
    ap.add_argument("--root", default=".")
    ap.add_argument("--since", default="")
    a = ap.parse_args(argv)
    r = report(Path(a.root), a.since)
    print("\n".join(lines(r)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

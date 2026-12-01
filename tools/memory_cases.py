"""记忆的固定用例：在临时目录里放一套固定的经验和经历，逐项打分，不碰本机数据、不调模型。

    .venv/bin/python tools/memory_cases.py [-v]

  1 排第一    要找的经验有没有排在最前面（ways 的打分，MRR）
  2 不乱返回  和哪份经验都不沾边的事，除了通用规矩不该带任何经验
  3 随任务下发 分拣、做事、其他作业开头带的规矩对不对
  4 草稿      AI 交的经验草稿直接生效 → 重复的不加 → 事实不进经验库 → 撤销能回去 → 合并能整份回退
  5 关键词    经历（会上定了什么、在等什么）按字面相似召回，要的排第一、无关的不返回
  6 向量      混元记忆开着就用本机配置跑同一批问题；没开就跳过并说明
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent_matrix import hymem, library, memories, memory, specs, tidy  # noqa: E402

GENERAL = "## 交付先给结论\n第一屏给结论。\n\n**Why:** 本人说：报告别写成小作文"
LIB = [
    ("收聊天待办经验", "要从聊天里提取待办、判断哪些消息该收进待办时打开。",
     "## 群里只收点名找本人的\n群聊里只有点名找本人、或明确交给本人的才收进待办。\n\n**Why:** 群里大多是别人之间的事"),
    ("查线上数据经验", "要写 SQL、查线上数据、统计商家时打开。",
     "## 统计商家数时排除开发店\n按商家计数的 SQL 都排除开发店。\n\n**Why:** 开发店不是真商家\n\n"
     "## 查订单先限定时间范围\n查订单表的 SQL 先限定时间范围。\n\n**Why:** 订单表大，不限时间会锁表"),
    ("商家沟通经验", "要给商家发通知、和商家沟通时打开。",   # 干扰项：也有「商家」
     "## 给商家的消息别带内部术语\n发给商家的话不写内部系统名和缩写。\n\n**Why:** 商家看不懂"),
    ("需求评审经验", "要组织需求评审会、收评审意见时打开。",   # 干扰项：也有「需求」
     "## 评审前一天发材料\n需求评审前一天把材料发给参会人。\n\n**Why:** 现场看来不及"),
    ("需求文档经验", "要写需求文档、产品方案时打开。",
     "## 需求先写用户场景\n需求文档第一节写用户在什么场景下用。\n\n**Why:** 研发看不懂为什么要做"),
    ("回复客户经验", "要回复客户、回复商家工单时打开。",
     "## 回复客户先道歉再给方案\n回复客户先确认问题、道歉，再给处理方案和时间。\n\n**Why:** 客户投诉过语气生硬"),
    ("发布审批经验", "要提发布线上审批单、安排上线时打开。",
     "## 审批单写清回滚方案\n发布审批单必须写回滚步骤和负责人。\n\n**Why:** 上次出事没人知道怎么回滚"),
]
# (说法, 怎么问 ways, 应排第一的 (经验, 小节))
RANK = [
    ("统计上周新增商家数", {"topic": "统计上周新增商家数"}, ("查线上数据经验", "统计商家数时排除开发店")),
    ("从群聊里提取待办", {"actions": memories.ACTIONS["chat"], "words": memories.SORT_WORDS}, ("收聊天待办经验", "群里只收点名找本人的")),
    ("查上个月的订单", {"topic": "查上个月的订单明细"}, ("查线上数据经验", "查订单先限定时间范围")),
    ("给商家发停机通知", {"topic": "给商家发停机维护通知"}, ("商家沟通经验", "给商家的消息别带内部术语")),
    ("写会员页需求文档", {"topic": "写会员页需求文档"}, ("需求文档经验", "需求先写用户场景")),
    ("回复客户退款投诉", {"topic": "回复客户退款投诉"}, ("回复客户经验", "回复客户先道歉再给方案")),
    ("提交发布线上审批", {"topic": "提交发布线上审批单"}, ("发布审批经验", "审批单写清回滚方案")),
]
NOISE = ["订机票去上海出差", "周末团建吃什么", "整理电脑桌面", "给猫买猫粮"]
MOMENTS = [
    ("decision", "会员积分有效期改为 12 个月"),
    ("waiting", "等周五数据出来再定积分兑换比例"),
    ("requirement", "导出商家列表要带店铺版本"),
    ("decision", "首页 banner 下周换新版"),
    ("open_question", "退款审批要不要加主管一级"),
]
KEYWORD = [
    ("积分有效期多久", "会员积分有效期改为 12 个月"),
    ("积分兑换比例定了没", "等周五数据出来再定积分兑换比例"),
    ("商家列表导出带版本", "导出商家列表要带店铺版本"),
    ("退款审批加不加主管", "退款审批要不要加主管一级"),
]


class Card:
    def __init__(self, verbose):
        self.verbose, self.rows = verbose, []

    def check(self, part, name, ok, detail=""):
        self.rows.append((part, ok))
        print(f"  {'✓' if ok else '✗'} {name}" + (f"  — {detail}" if detail and (self.verbose or not ok) else ""))

    def note(self, text):
        print(f"    {text}")


def seed(root):
    (root / "state").mkdir()
    (root / "config.yaml").write_text("owner_name: 王小明\n", encoding="utf-8")
    library.folder(root).mkdir(parents=True)
    (library.folder(root) / ".migrated").write_text("x", encoding="utf-8")
    library.save(root, library.GENERAL, library.render(library.GENERAL, "每件事动手前都读。", GENERAL))
    for name, desc, body in LIB:
        library.save(root, name, library.render(name, desc, body))
    memory.set_profile(root, "# 关于王小明\n\n## 岗位和职责\n产品经理，负责会员。\n")
    specs._path(root, "需求文档").parent.mkdir(parents=True, exist_ok=True)
    specs._path(root, "需求文档").write_text("## 结构\n1. 结论\n\n## 要求\n- 沿用页面上的名称\n\n## 检查清单\n- [ ] 有结论\n", encoding="utf-8")
    rows = [{"record_id": "rec1", "编号": 7, "标题": "写会员页需求文档", "下一步动作": "写清会员页的规则", "状态": "未开始"},
            {"record_id": "rec2", "编号": 8, "标题": "统计上周商家数", "下一步动作": "写 SQL 统计商家", "状态": "未开始"}]
    (root / "state/tasks.json").write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
    memory._insert(root, "meeting", "m1", "会员周会", "2026-11-28T10:00:00+08:00",
                   [(k, t, "", None, None, None) for k, t in MOMENTS])


def rank_cases(root, card):
    print("\n1 要找的经验排第一（ways，分数 ≥ %.2f 才算沾边，最多带 %d 节）" % (memories.MATCH, memories.WAYS_MAX))
    rr = []
    for said, ask, want in RANK:
        _, scored = memories.ranked(root, **ask)
        got = [(s, (n, t)) for s, (n, t, _) in scored]
        pos = next((i + 1 for i, (_, x) in enumerate(got) if x == want), 0)
        rr.append(1 / pos if pos else 0)
        top = "；".join(f"{t} {s:.2f}" for s, (_, t) in got[:3]) or "（无）"
        card.check(1, f"{said} → {want[1]}", pos == 1, f"第 {pos or '—'} 名；前三：{top}")
    card.note(f"MRR {sum(rr) / len(rr):.2f}（{len(rr)} 题）")


def noise_cases(root, card):
    print("\n2 没匹配不乱返回")
    for q in NOISE:
        _, scored = memories.ranked(root, topic=q)
        extra = [f"{t} {s:.2f}" for s, (_, t, _) in scored]
        card.check(2, f"「{q}」只带通用规矩", not extra, "多带了：" + "；".join(extra) if extra else "")
    for q in NOISE:
        got = memory.recall(root, q)
        card.check(2, f"「{q}」不召回经历", not got, "召回了：" + "；".join(m["text"] for m in got) if got else "")


def dispatch_cases(root, card):
    print("\n3 规则随任务下发")
    folder = root / "job"
    folder.mkdir(exist_ok=True)

    def head(kind, **job):
        return memories.head(root, {"kind": kind, "folder": str(folder), "ref": {}, **job}, "## 共同规矩\n照做。\n\n", "")

    t = head("triage")
    card.check(3, "分拣：带通用规矩和收待办经验", "第一屏给结论" in t and "点名找本人" in t)
    card.check(3, "分拣：不带查数、回复客户的经验", "排除开发店" not in t and "先道歉" not in t)
    t = head("item", planned=True, ref={"record_id": "rec2"})
    card.check(3, "做事 #8 统计商家数：带排除开发店", "排除开发店" in t)
    card.check(3, "做事 #8：不带收待办经验", "点名找本人" not in t)
    card.check(3, "做事 #8：要求在 memory 里自报用了哪几条", "memory" in t)
    t = head("item", planned=True, ref={"record_id": "rec1"})
    card.check(3, "做事 #7 写需求文档：带需求经验", "先写用户场景" in t)
    card.check(3, "做事 #7：带「需求文档」交付规格的要求", "沿用页面上的名称" in t)
    t = head("reply")
    card.check(3, "其他作业：只带画像和共同规矩", "产品经理" in t and "照做" in t and "排除开发店" not in t)


def draft_cases(root, card):
    print("\n4 草稿采纳和回滚")
    name = "查线上数据经验"
    out = memories.learn(root, [{"mode": "append", "name": name, "body": "## 统计订单先去掉测试单\n统计订单前先去掉测试单。", "why": "#8 数字偏大"}], "case")
    raw = library.get(root, name)["raw"]
    card.check(4, "新草稿直接生效", out["added"] == 1 and "去掉测试单" in raw, str(out))
    again = memories.learn(root, [{"mode": "append", "name": name, "body": "## 统计订单先去掉测试单\n统计订单前先去掉测试单。", "why": "又说一次"}], "case")
    card.check(4, "同样的草稿不再加", again["added"] == 0 and library.get(root, name)["raw"].count("## 统计订单先去掉测试单") == 1, str(again))
    fact = memories.learn(root, [{"mode": "append", "name": name, "body": "## 发版时间\n等张三 11月3日确认后再发版。", "why": "会上说的"}], "case")
    card.check(4, "事实（日期、在等谁）不进经验库", fact["added"] == 0 and "11月3日" not in library.get(root, name)["raw"], "；".join(fact["said"]))
    change = next((c for c in tidy.recent(root) if "去掉测试单" in c["content"]), None)
    card.check(4, "改动记在「最近改动」里", bool(change))
    if change:
        problem = tidy.undo(root, change["id"])
        card.check(4, "撤销后回到原样", not problem and "去掉测试单" not in library.get(root, name)["raw"], problem)
    before = {p: p.read_bytes() for p in (root / "state").rglob("*.md")}
    out = memories.migrate(root)
    memories.rollback(root, out["backup"])
    after = {p: p.read_bytes() for p in (root / "state").rglob("*.md") if memories.BACKUP not in str(p)}
    card.check(4, "整理合并后能整份回退", after == before, f"备份在 {out['backup']}")


def keyword_cases(root, card):
    print(f"\n5 关键词召回经历（字面相似，≥ {memory.RECALL_MIN} 才算）")
    from agent_matrix.textmatch import similarity
    rr = []
    for q, want in KEYWORD:
        got = memory.recall(root, q)
        texts = [m["text"] for m in got]
        pos = texts.index(want) + 1 if want in texts else 0
        rr.append(1 / pos if pos else 0)
        scores = "；".join(f"{t[:12]} {max(similarity(q, t), similarity(t, q)):.2f}" for t in texts[:3]) or "（无）"
        card.check(5, f"{q} → {want}", pos == 1, f"第 {pos or '—'} 名；{scores}")
    card.note(f"MRR {sum(rr) / len(rr):.2f}（{len(rr)} 题）")


def vector_cases(card, real_root):
    print("\n6 向量召回（混元记忆）")
    from agent_matrix.config import load
    cfg = load(real_root / "config.yaml") if (real_root / "config.yaml").exists() else None
    if not hymem.ready(cfg):
        why = "没装 hy-memory" if not hymem.installed() else "设置里没开记忆增强或没填模型/密钥"
        card.note(f"跳过：{why}。开了以后用 tools/eval_recall.py --hymem 跑真实分数")
        return
    with tempfile.TemporaryDirectory() as tmp:
        c = hymem.client(tmp, cfg)
        for kind, text in MOMENTS:
            c.add(text, user_id=hymem.USER)
        rr = []
        for q, want in KEYWORD:
            found = hymem.hits(c.search(q, user_ids=[hymem.USER], limit=5))
            texts = [" ".join(str(m.get("content") or "").split()) for m in found]
            pos = next((i + 1 for i, t in enumerate(texts) if want.replace(" ", "") in t.replace(" ", "")), 0)
            rr.append(1 / pos if pos else 0)
            scores = "；".join(f"{t[:12]} {m.get('score', 0):.2f}" for t, m in zip(texts[:3], found))
            card.check(6, f"{q} → {want}", pos == 1, f"第 {pos or '—'} 名；{scores}")
        card.note(f"MRR {sum(rr) / len(rr):.2f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", action="store_true", help="通过的也显示排名和分数")
    a = ap.parse_args()
    card = Card(a.v)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        seed(root)
        rank_cases(root, card)
        noise_cases(root, card)
        dispatch_cases(root, card)
        draft_cases(root, card)
        keyword_cases(root, card)
    vector_cases(card, Path(__file__).resolve().parents[1])
    ok = sum(o for _, o in card.rows)
    print(f"\n共 {len(card.rows)} 条，通过 {ok}，没过 {len(card.rows) - ok}")
    return 0 if ok == len(card.rows) else 1


if __name__ == "__main__":
    sys.exit(main())

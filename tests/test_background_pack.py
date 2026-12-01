"""背景包: what the items before delivered, the owner's passed examples and rejection reasons, and the length cap."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from agent_matrix import background, itemlinks, memory, projects, thread

NOW = datetime(2026, 11, 21, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


class PackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def deliver(self, rid, text, template="", summary="做完了"):
        work = self.root / "state/work" / rid
        work.mkdir(parents=True, exist_ok=True)
        (work / "交付.md").write_text(text, encoding="utf-8")
        if template:
            (work / "结果.json").write_text(json.dumps({"template": template}, ensure_ascii=False), encoding="utf-8")
        thread.add_deliverable(self.root, rid, summary=summary, url=f"https://x.feishu.cn/docx/{rid}")

    def test_what_the_items_before_delivered_is_shown(self):
        rows = [{"record_id": "a", "编号": 1, "标题": "数据看板调研", "状态": ["完成"]},
                {"record_id": "b", "编号": 2, "标题": "标签需求文档", "状态": ["进行中"]},
                {"record_id": "c", "编号": 3, "标题": "标签上线排期", "状态": ["未开始"]}]
        itemlinks.link(self.root, "a", "b")
        itemlinks.link(self.root, "b", "c")
        self.deliver("a", "# 数据看板\n分三大类", summary="标签分三大类，口径按月活")
        text = background.build(self.root, None, rows, rows[2], NOW)
        self.assertIn("## 这件事接着前面这些事做", text)
        part = text.split("## 这件事接着前面这些事做", 1)[1].split("\n## ", 1)[0]
        self.assertIn("#1 数据看板调研（第 1 版）：标签分三大类，口径按月活", part)
        self.assertIn("https://x.feishu.cn/docx/a", part)
        self.assertIn(str(self.root / "state/work/a/交付.md"), part)
        self.assertIn("#2 标签需求文档（进行中）", part)  # nothing delivered yet: listed once, without a result
        self.assertEqual(part.count("#1 数据看板调研"), 1, "a delivered item is listed once, with its result")
        self.assertNotIn("这件事接着前面这些事做", background.build(self.root, None, rows, rows[0], NOW))  # nothing before it

    def test_passed_examples_of_the_same_kind_and_rejection_reasons(self):
        rows = [{"record_id": "w1", "编号": 1, "标题": "第45周周报"},
                {"record_id": "w2", "编号": 2, "标题": "第46周周报"},
                {"record_id": "p1", "编号": 3, "标题": "增长方案"},
                {"record_id": "new", "编号": 4, "标题": "第47周周报"}]
        self.deliver("w1", "## 本周完成\n- 上线标签\n\n## 风险\n- 无", template="周报")
        self.deliver("w2", "## 本周完成\n- 太散了", template="周报")
        self.deliver("p1", "## 推荐\n方案 A", template="方案")
        memory.record_outcome(self.root, "w1", "通过")
        memory.record_outcome(self.root, "w2", "退回", "风险没写具体负责人")
        memory.record_outcome(self.root, "p1", "通过")
        text = background.build(self.root, None, rows, rows[3], NOW)
        self.assertIn("## 被通过的同类交付（范例）", text)
        part = text.split("## 被通过的同类交付（范例）", 1)[1].split("\n## ", 1)[0]
        self.assertIn("AI 写的，本人还没有这一类的记忆模板）。只看它的结构和语气作参考，不要照抄内容", part)
        self.assertIn("#1 第45周周报", part)
        self.assertIn("> - 上线标签", part)
        self.assertNotIn("方案 A", part)  # another kind
        self.assertIn("风险没写具体负责人", part)
        self.assertNotIn("太散了", part)  # a rejected one is not shown as an example

    def test_a_planned_round_is_filed_under_the_kind_decided_before_it_started(self):
        # 小清's planned rounds leave 结果.json at 其他: the kind kept in .plan.json is what the verdict is filed under
        rows = [{"record_id": "b1", "编号": 1, "标题": "LPB-1 排查"}, {"record_id": "new", "编号": 2, "标题": "LPB-2 排查"}]
        self.deliver("b1", "## 结论\n标签被外部删除", template="其他")
        (self.root / "state/work/b1/.plan.json").write_text(json.dumps({"planned": True, "kind": "Bug 排查结论"}, ensure_ascii=False), encoding="utf-8")
        memory.record_outcome(self.root, "b1", "通过")
        self.assertEqual(memory.outcomes(self.root)[-1]["template"], "Bug 排查结论")
        (self.root / "state/work/new").mkdir(parents=True)
        (self.root / "state/work/new/.plan.json").write_text(json.dumps({"planned": True, "kind": "Bug 排查结论"}, ensure_ascii=False), encoding="utf-8")
        text = background.build(self.root, None, rows, rows[1], NOW)
        self.assertIn("同为「Bug 排查结论」", text)
        self.assertIn("标签被外部删除", text)

    def test_a_brainstorm_is_never_shown_a_requirements_doc_or_a_plan_as_its_example(self):
        # #118 人生模拟器开脑洞: an earlier round filed it under 「方案」, and 背景.md then held up #136 会员额度方案 and
        # #106 切换模型需求稿 as the way to write it — so it came back as 推荐 / 选项对比 / 需要你拍板, four times.
        rows = [{"record_id": "r136", "编号": 136, "标题": "会员额度方案"},
                {"record_id": "r106", "编号": 106, "标题": "切换模型需求稿", "下一步动作": "写清切换规则"},
                {"record_id": "r118", "编号": 118, "标题": "人生模拟器开脑洞", "下一步动作": "奕菲跟小麦可以开开脑洞"}]
        pid = projects.create(self.root, "观己 App")
        projects.assign(self.root, ["r136", "r106", "r118"], pid)
        self.deliver("r136", "## 推荐\n额度按月给\n\n## 选项对比\n| A | B |", template="方案")
        self.deliver("r106", "## 要解决什么问题\n切换模型\n\n## 需求\n1. 规则", template="方案")
        self.deliver("r118", "## 推荐\n第三阶段做思想实验", template="方案")   # what the earlier round called it
        memory.record_outcome(self.root, "r136", "通过")
        memory.record_outcome(self.root, "r106", "通过")
        text = background.build(self.root, None, rows, rows[2], NOW)
        self.assertNotIn("被通过的同类交付", text, "no idea-like example yet: none is better than a document")
        self.assertNotIn("额度按月给", text)
        self.assertNotIn("切换规则", text.split("## 被通过的同类交付", 1)[-1] if "## 被通过的同类交付" in text else "")
        # a passed open-ended one (another project even) is what it gets once there is one
        rows.append({"record_id": "r90", "编号": 90, "标题": "漫画分享的玩法"})
        self.deliver("r90", "这次交三个玩法，各一段。\n\n第一个：……", template="方案")
        memory.record_outcome(self.root, "r90", "通过")
        part = background.build(self.root, None, rows, rows[2], NOW).split("## 被通过的同类交付（范例）", 1)[1].split("\n## ", 1)[0]
        self.assertIn("#90 漫画分享的玩法", part)
        self.assertIn("同为开放性的事", part)
        self.assertNotIn("#136", part)
        self.assertNotIn("#106", part)
        # and a requirements doc is not shown an idea
        rows.append({"record_id": "r200", "编号": 200, "标题": "积分规则需求"})
        self.assertNotIn("#90 漫画分享的玩法", background.build(self.root, None, rows, rows[-1], NOW))

    def test_long_examples_are_cut_to_their_opening(self):
        rows = [{"record_id": "w1", "编号": 1, "标题": "第45周周报"}, {"record_id": "new", "编号": 2, "标题": "第47周周报"}]
        self.deliver("w1", "\n\n".join(f"第{i}段" + "字" * 300 for i in range(20)), template="周报")
        memory.record_outcome(self.root, "w1", "通过")
        part = background.build(self.root, None, rows, rows[1], NOW).split("## 被通过的同类交付（范例）", 1)[1]
        self.assertIn("第0段", part)
        self.assertNotIn("第10段", part)

    def test_no_kind_falls_back_to_the_same_project(self):
        rows = [{"record_id": "x", "编号": 1, "标题": "标签整理"}, {"record_id": "new", "编号": 2, "标题": "标签收尾"}]
        pid = projects.create(self.root, "数据看板")
        projects.assign(self.root, ["x", "new"], pid)
        self.deliver("x", "## 结论\n按月活分层")
        memory.record_outcome(self.root, "x", "通过")
        text = background.build(self.root, None, rows, rows[1], NOW)
        self.assertIn("同在项目「数据看板」", text)
        self.assertIn("按月活分层", text)

    def test_no_verdicts_no_example_section(self):
        rows = [{"record_id": "w1", "编号": 1, "标题": "第45周周报"}, {"record_id": "new", "编号": 2, "标题": "第47周周报"}]
        self.deliver("w1", "## 本周完成", template="周报")
        text = background.build(self.root, None, rows, rows[1], NOW)
        self.assertNotIn("被通过的同类交付", text)
        self.assertNotIn("这件事接着前面这些事做", text)
        memory.record_outcome(self.root, "w1", "通过")
        self.assertNotIn("被通过的同类交付", background.build(self.root, None, [rows[1]], rows[1] | {"标题": "报销"}, NOW))

    def test_too_long_is_cut_from_the_least_needed_end(self):
        sections = [(background.MUST, "## 本人给过的链接", ["- https://x.feishu.cn/docx/K"] * 50),
                    (background.EXAMPLES, "## 被通过的同类交付（范例）", ["范例" * 40] * 60),
                    (background.DOCS, "## 可能相关的飞书文档", ["文档" * 40] * 60),
                    (background.PAST, "## 这个话题以前讨论过", ["讨论" * 40] * 60)]
        text = background.fit(sections, budget=8000)
        self.assertLessEqual(len(text), 8000)
        self.assertEqual(text.count("https://x.feishu.cn/docx/K"), 50)       # the owner's links are all kept
        for heading in ("## 被通过的同类交付（范例）", "## 可能相关的飞书文档", "## 这个话题以前讨论过"):
            self.assertIn(heading, text)
        past = text.split("## 这个话题以前讨论过", 1)[1]
        self.assertNotIn("讨论讨论", past)                                    # the lowest goes first
        self.assertRegex(past, r"（太长，省略了 \d+ 字，需要时用下面的命令自己去读）")
        self.assertGreater(text.count("范例范例"), text.count("文档文档"))    # examples outrank documents
        self.assertNotIn("省略了", background.fit(sections[:1], budget=8000))

    def test_build_keeps_the_whole_pack_under_budget_and_keeps_the_notes(self):
        rows = [{"record_id": "new", "编号": 1, "标题": "第47周周报", "补充材料": "看 https://x.feishu.cn/docx/OWN"}]
        text = background.build(self.root, None, rows, rows[0], NOW, notes="笔记" * 3000, budget=5000)
        self.assertLessEqual(len(text), 5000)
        self.assertIn("https://x.feishu.cn/docx/OWN", text)
        self.assertIn("省略了", text)
        self.assertIn("不够就自己继续扒", text)


if __name__ == "__main__":
    unittest.main()


def setUpModule():
    from unittest.mock import patch
    global _auth_status
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"});_auth_status.start()
def tearDownModule():_auth_status.stop()

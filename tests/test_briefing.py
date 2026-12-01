"""How much memory goes with a piece of work: the template and the brief always; the few most relevant other memories in
full within a budget, deduplicated; the rest only as an index; nothing the owner's AI loads by itself in their project.
What was given is recorded, what the AI used is counted, and that moves memories between tiers."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from agent_matrix import aisources, briefing, habits, nativemem


class Briefing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "data"
        (self.root / "state").mkdir(parents=True)
        self.home = Path(self.tmp.name) / "home"
        self.folder = self.home / "Documents/纸月"
        self.work = Path(self.tmp.name) / "item"
        self.work.mkdir()
        (self.work / "上一版.md").write_text("# 旧稿\n" + "很长的上一版。" * 3000, encoding="utf-8")
        (self.work / "原对话最新内容.md").write_text("本人：先按三个组件写。" * 500, encoding="utf-8")
        habits._write(self.root, "需求文档", {"like": "需求文档", "sections": {
            "结构": [{"text": "整份按背景、目标、需求、验收写", "from": []}],
            "标题": [{"text": "「产品｜模块｜主题｜需求」", "from": [], "scope": "纸月"}, {"text": "「【端】产品名需求文档」", "from": [], "scope": "晴川"}]},
            "sources": {}, "examples": [{"title": "纸月 2.2 需求", "path": "/specs/范例/纸月2.2.md"}], "history": []}, by="habits")
        self.hits = [
            {"tool": "ai:claude", "tool_name": "Claude Code", "type": "memory", "title": "纸月项目记忆",
             "path": str(nativemem.claude_project(self.folder, self.home) / "memory/feedback_x.md"), "text": "项目自己的记忆"},
            {"tool": "ai:cindy", "tool_name": "Cindy", "type": "memory", "title": "需求按四块写",
             "path": "/c/feedback_four.md", "text": "整份按背景、目标、需求、验收写"},
            {"tool": "ai:cindy", "tool_name": "Cindy", "type": "memory", "title": "小组件按苹果规范", "path": "/c/feedback_widget.md",
             "text": "尺寸、点击区域、刷新频率按苹果小组件规范写。" * 10},
            *[{"tool": "ai:cindy", "tool_name": "Cindy", "type": "memory", "title": f"别的记忆{i}", "path": f"/c/m{i}.md",
               "text": (f"需求文档里{t} ") * 40} for i, t in enumerate(["埋点只记曝光和点击", "版本号跟着发版表走", "弹窗文案要过法务",
                                                           "会员价写清有效期", "首页改动先做灰度", "隐私条款每季复核"])],
            {"tool": "ai:cindy", "tool_name": "Cindy", "type": "memory", "title": "校园大使招募", "path": "/c/campus.md",
             "text": "纸月 App 招校园大使，线上兼职。" * 5},
            {"tool": "ai:cindy", "tool_name": "Cindy", "type": "chat", "title": "写个需求文档", "path": "/c/chat2",
             "text": "纸月 App 的会员页需求文档帮我看看"},
            {"tool": "ai:cindy", "tool_name": "Cindy", "type": "chat", "title": "本人说过的话", "path": "/c/chat", "text": "随口说的话"},
            {"tool": "ai:cindy", "tool_name": "Cindy", "type": "chat", "title": "小组件怎么做", "path": "/c/chat3", "text": "桌面小组件先做三个"},
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def pack(self):
        with mock.patch.object(aisources, "search", lambda *a, **k: self.hits), mock.patch.object(Path, "home", lambda: self.home), \
                mock.patch("agent_matrix.projects.project_for_item", lambda r, rid, rows=(): {"id": 1, "name": "纸月 App"}):
            return briefing.pack(self.root, "r1", title="撰写桌面小组件需求文档", kind="需求文档", folder=self.folder,
                                 workdir=self.work, profile="产品经理，负责纸月 App", home=self.home)

    def test_the_template_and_the_brief_always_the_rest_by_tier(self):
        text, manifest = self.pack()
        by = {x["name"]: x for x in manifest}
        self.assertEqual(by["本人画像（一句话）"]["tier"], "must")
        self.assertEqual(by["本人的「需求文档」写法"]["tier"], "must")
        self.assertNotIn("Claude Code · 纸月项目记忆", by, "loaded by the owner's AI itself in this project: not said twice")
        self.assertNotIn("Cindy · 需求按四块写", by, "the same rule as the template: once is enough")
        self.assertEqual(by["Cindy · 小组件按苹果规范"]["tier"], "full")
        self.assertLessEqual(sum(x["chars"] for x in manifest if x["tier"] == "full"), briefing.FULL_BUDGET)
        self.assertTrue(any(x["tier"] == "index" and x["name"].startswith("Cindy · 别的记忆") for x in manifest), "over the budget: the index")
        self.assertNotIn("Cindy · 本人说过的话", by, "a chat about something else: not brought at all")
        self.assertEqual(by["Cindy · 小组件怎么做"]["tier"], "index", "what was said in a chat about it: only where to find it")
        self.assertNotIn("Cindy · 校园大使招募", by, "shares only the project's name: not about this item")
        self.assertNotIn("Cindy · 写个需求文档", by, "a chat sharing only the kind: not about this item")
        self.assertIn("小组件按苹果规范", text, "「小组件」 is what 「桌面小组件」 is about")
        self.assertEqual(by["上一版交付"]["tier"], "index", "long material: a path and a line")
        self.assertEqual(by["范例/团队规范《纸月 2.2 需求》"]["tier"], "index")
        self.assertNotIn("很长的上一版。" * 20, text, "long material: only its first line")
        self.assertIn("## 还有这些，需要时按路径打开（只列目录）", text)
        self.assertIn("结果.json 的 `used` 写你实际用到了上面哪几条", text)
        self.assertLess(len(text), 6000)
        block = habits.block(self.root, "需求文档", project="纸月 App", examples=False)
        self.assertIn("「产品｜模块｜主题｜需求」", block)
        self.assertNotIn("【端】产品名需求文档", block, "only this project's branch of the template")

    def test_what_was_given_is_recorded_and_what_was_used_moves_it(self):
        _, manifest = self.pack()
        data = briefing.record(self.root, self.work, manifest, instructions="x" * 9000)
        saved = json.loads((self.work / briefing.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(saved["counts"], data["counts"])
        self.assertIn("必带 2 条", briefing.summary(saved))
        self.assertIn("整份说明 9,000 字", briefing.summary(saved))
        self.assertEqual(briefing.used(self.root, self.work, {"used": ["Cindy · 小组件按苹果规范", "Cindy · 别的记忆5"]}),
                         ["Cindy · 小组件按苹果规范", "Cindy · 别的记忆5"])
        counts = briefing.usage(self.root)
        self.assertEqual(counts["ai:/c/feedback_widget.md"]["used"], 1)
        self.assertEqual(counts["ai:/c/m5.md"]["opened"], 1, "used while only in the index: opened")
        for _ in range(briefing.PROMOTE_AFTER):
            briefing.used(self.root, self.work, {"used": ["Cindy · 别的记忆5"]})
        for _ in range(briefing.DEMOTE_AFTER):
            briefing.record(self.root, self.work, [x for x in manifest if x["name"] == "Cindy · 别的记忆0"] and
                            [{**x, "tier": "full"} for x in manifest if x["name"] == "Cindy · 别的记忆0"])
        _, again = self.pack()
        by = {x["name"]: x["tier"] for x in again}
        self.assertEqual(by["Cindy · 别的记忆5"], "full", "opened again and again: brought in full")
        self.assertEqual(by["Cindy · 别的记忆0"], "index", "given many times, never used: only in the index")


if __name__ == "__main__":
    unittest.main()

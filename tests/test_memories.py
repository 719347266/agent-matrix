"""The memory as three kinds the owner understands (关于人 / 关于做法 / 关于事情), read and written through one layer:
each job gets only what bears on it, lessons are kept to ways of working and revised in place, people files keep
only what is about the person, and the merge of the data already kept can be undone."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from agent_matrix import activity, contacts, library, memories, memory, specs, thread, tidy
from agent_matrix.timeutil import TZ

GENERAL = "## 交付先给结论\n第一屏给结论。\n\n**Why:** 本人说：报告别写成小作文"
SORT = ("收聊天待办经验", "要从聊天里提取待办、判断哪些消息该收进待办时打开。",
        "## 群里只收点名找本人的\n群聊里只有点名找本人、或明确交给本人的才收进待办。\n\n**Why:** 群里大多是别人之间的事")
SQL = ("查线上数据经验", "要写 SQL、查线上数据、统计商家时打开。",
       "## 统计商家数时排除开发店\n按商家计数的 SQL 都排除开发店。\n\n**Why:** 开发店不是真商家")
PROFILE = ("# 关于王小明｜待本人确认的草稿\n\n## 岗位和职责\n产品经理，负责会员。\n\n## 交付习惯\n先给结论。\n\n"
           "## 常一起干活的人\n张三：研发。")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()
        (self.root / "config.yaml").write_text("owner_name: 王小明\n", encoding="utf-8")
        library.folder(self.root).mkdir(parents=True)
        (library.folder(self.root) / ".migrated").write_text("x", encoding="utf-8")
        library.save(self.root, library.GENERAL, library.render(library.GENERAL, "每件事动手前都读。", GENERAL))
        for name, desc, body in (SORT, SQL):
            library.save(self.root, name, library.render(name, desc, body))
        memory.set_profile(self.root, PROFILE)
        self.rows = [{"record_id": "rec1", "编号": 7, "标题": "写会员页需求文档", "下一步动作": "写清会员页的规则", "状态": "未开始"},
                     {"record_id": "rec2", "编号": 8, "标题": "统计上周商家数", "下一步动作": "写 SQL 统计商家", "状态": "未开始"}]
        (self.root / "state/tasks.json").write_text(json.dumps({"rows": self.rows}, ensure_ascii=False), encoding="utf-8")
        self.folder = self.root / "job"
        self.folder.mkdir()

    def head(self, kind, **job):
        return memories.head(self.root, {"kind": kind, "folder": str(self.folder), "ref": {}, **job}, "## 共同规矩\n照做。\n\n", "")


class EachJobGetsWhatBearsOnIt(Base):
    def test_sorting_gets_the_profile_summary_the_general_rules_and_the_sections_for_sorting_only(self):
        for kind in ("chat", "meeting", "triage"):
            got = self.head(kind)
            self.assertIn("产品经理，负责会员", got)
            self.assertNotIn("## 交付习惯", got, "only the summary of 关于你")
            self.assertIn("第一屏给结论", got, "the general rules as before")
            self.assertIn("群聊里只有点名找本人", got, "what the owner taught about taking things in")
            self.assertNotIn("排除开发店", got, "not the SQL lessons")
            self.assertNotIn("查线上数据经验 —", got, "no whole index")

    def test_planning_and_learning_see_the_whole_library(self):
        for kind in ("plan", "learn", "tidy"):
            got = self.head(kind)
            self.assertIn("- 查线上数据经验 — 要写 SQL", got)
            self.assertIn("## 交付习惯", got, "the whole 关于你")
            self.assertTrue((self.folder / "记忆/目录.md").is_file())

    def test_a_planned_item_gets_the_ways_for_its_kind_of_work_and_the_people(self):
        (self.root / "state/people").mkdir(parents=True)
        (self.root / "state/people/张三.md").write_text("# 张三\n\n## 是谁\n研发，负责会员接口。\n\n## 最近和本人在做的事\n- 11-28 在改接口",
                                                       encoding="utf-8")
        self.rows[1]["下一步动作"] = "写 SQL 统计商家，交给张三核对"
        (self.root / "state/tasks.json").write_text(json.dumps({"rows": self.rows}, ensure_ascii=False), encoding="utf-8")
        got = self.head("item", planned=True, ref={"record_id": "rec2"}, work_kind="代码")
        self.assertIn("排除开发店", got)
        self.assertNotIn("群聊里只有点名找本人", got)
        self.assertIn("研发，负责会员接口", got)
        self.assertNotIn("在改接口", got, "what is going on is not about the person")
        self.assertIn("memory_drafts", got, "it still says which lessons it used")
        self.assertEqual(got.count("第一屏给结论"), 1)

    def test_an_item_without_a_plan_finds_its_ways_in_the_brief_not_twice(self):
        from agent_matrix import eventbrief
        got = self.head("item", ref={"record_id": "rec2"})
        self.assertNotIn("排除开发店", got, "the brief right below carries them")
        self.assertIn("## 本人是谁", got)
        brief = eventbrief.build(self.root, "rec2", self.rows)
        self.assertIn("排除开发店", brief)
        self.assertEqual(brief.count("第一屏给结论") + got.count("第一屏给结论"), 1)

    def test_other_jobs_get_the_profile_and_the_common_rules_only(self):
        got = self.head("people")
        self.assertIn("## 交付习惯", got)
        self.assertNotIn("第一屏给结论", got)

    def test_a_lesson_kept_for_one_kind_of_deliverable_comes_only_for_that_kind(self):
        library.save(self.root, "写文档经验", library.render("写文档经验", "要写需求文档、写方案时打开。",
                     "## 给老板看的先讲用途（只在做「需求文档」时）\n先用通俗的话说用途。\n\n**Why:** 老板看不懂"))
        picked = [t for _, t, _ in memories.ways(self.root, topic="写会员页需求文档", kind="需求文档")]
        self.assertIn("给老板看的先讲用途（只在做「需求文档」时）", picked)
        picked = [t for _, t, _ in memories.ways(self.root, topic="写会员页方案文档", kind="方案")]
        self.assertNotIn("给老板看的先讲用途（只在做「需求文档」时）", picked)


class TheKindDecidesWhichWays(Base):
    def test_a_built_in_kind_reads_the_rules_of_the_owners_own_kind_of_the_same_sort(self):
        specs._path(self.root, "产品需求").parent.mkdir(parents=True, exist_ok=True)
        specs._path(self.root, "产品需求").write_text("## 结构\n1. 结论\n\n## 要求\n- 给老板看的先讲用途\n", encoding="utf-8")
        self.assertEqual(memories.spec_kind(self.root, "需求文档"), "产品需求")
        self.assertIn("给老板看的先讲用途", memories.spec_rules(self.root, "需求文档"))
        self.assertEqual(memories.spec_rules(self.root, "周报"), "")
        got = self.head("item", planned=True, ref={"record_id": "rec1"}, work_kind="文档")
        self.assertIn("「产品需求」这类交付的要求", got)

    def test_work_of_an_unknown_kind_does_not_get_the_writing_lessons(self):
        library.save(self.root, "写文档经验", library.render("写文档经验", "要写文档、写需求、写方案时打开。", "## 先列提纲\n先列提纲再写。"))
        row = {"record_id": "rec9", "编号": 9, "标题": "验收测试版角色头像", "下一步动作": "检查新包里的头像"}
        self.assertNotIn("先列提纲", [t for _, t, _ in memories.item_ways(self.root, row)[0]])
        row = {"record_id": "rec7", "编号": 7, "标题": "写会员页需求文档", "下一步动作": "写清规则"}
        self.assertIn("先列提纲", [t for _, t, _ in memories.item_ways(self.root, row)[0]])


class LessonsAreWaysOfWorkingRevisedInPlace(Base):
    def learn(self, *drafts, **kw):
        return memories.learn(self.root, list(drafts), "job-1", **kw)

    def test_a_fact_goes_to_the_items_conversation_not_the_library(self):
        before = library.get(self.root, SQL[0])["raw"]
        got = self.learn({"mode": "append", "name": SQL[0], "body": "## 李四在等对账\n李四在等 11-28 的对账表。", "why": "#8 李四说的"})
        self.assertEqual(got["added"], 0)
        self.assertEqual(library.get(self.root, SQL[0])["raw"], before)
        said = [m["text"] for m in thread.history(self.root, ["rec2"])["rec2"]["messages"]]
        self.assertTrue(any("不进经验库" in s and "李四在等" in s for s in said), said)

    def test_a_fact_with_no_item_is_dropped_with_a_line_in_the_activity(self):
        got = self.learn({"mode": "append", "name": SQL[0], "body": "## 2.2 版本的接口\n2.2 版本的接口已上线。", "why": "会上说的"})
        self.assertEqual(got["added"], 0)
        logged = [e["title"] for e in activity.recent(self.root, limit=10)[0]]
        self.assertTrue(any("没记进经验库" in t and "找不到是哪件事" in t for t in logged), logged)

    def test_dates_in_the_why_are_fine(self):
        got = self.learn({"mode": "append", "name": SQL[0], "body": "## 统计订单先去掉测试单\n统计订单前先去掉测试单。",
                          "why": "#8 11-28 本人说：测试单要去掉"})
        self.assertEqual(got["added"], 1)
        self.assertIn("先去掉测试单", library.get(self.root, SQL[0])["raw"])

    def test_the_same_lesson_again_is_not_added(self):
        got = self.learn({"mode": "append", "name": SQL[0], "body": "## 统计商家数时排除开发店\n按商家计数的 SQL 都排除开发店。", "why": "又说了一次"})
        self.assertEqual(got["added"], 0)
        self.assertEqual(len(library.get(self.root, SQL[0])["sections"]), 1)

    def test_a_close_lesson_is_merged_into_the_section_already_there(self):
        got = self.learn({"mode": "append", "name": SQL[0],
                          "body": "## 统计商家数时排除开发店和测试店\n统计商家时也排除测试店。\n\n**Why:** 测试店也不是真商家", "why": "#8 要改"})
        self.assertEqual(got["added"], 1)
        entry = library.get(self.root, SQL[0])
        self.assertEqual(len(entry["sections"]), 1, "revised in place, not one more section")
        self.assertIn("也排除测试店", entry["raw"])
        self.assertIn("开发店不是真商家；测试店也不是真商家", entry["raw"])

    def test_a_new_memory_for_an_action_already_covered_goes_into_that_one(self):
        got = self.learn({"mode": "create", "name": "写 SQL 经验", "description": "要写 SQL、查线上数据时打开。",
                          "body": "## 查询先限定时间范围\n每条 SQL 都先限定时间范围。", "why": "#8 查太慢"})
        self.assertEqual(got["added"], 1)
        self.assertIsNone(library.get(self.root, "写 SQL 经验"))
        self.assertIn("先限定时间范围", library.get(self.root, SQL[0])["raw"])

    def test_a_lesson_for_one_kind_of_deliverable_goes_into_its_spec(self):
        specs._path(self.root, "需求文档").parent.mkdir(parents=True, exist_ok=True)
        specs._path(self.root, "需求文档").write_text("## 结构\n1. 结论\n\n## 要求\n- 沿用页面上的名称\n\n## 检查清单\n- [ ] 有结论\n", encoding="utf-8")
        got = self.learn({"mode": "append", "name": SQL[0], "kind": "需求文档",
                          "body": "## 给老板看的先讲用途\n先用通俗的话说明文档用途。", "why": "#7 老板看不懂"})
        self.assertEqual(got["added"], 1)
        text = specs.text(self.root, "需求文档")
        self.assertIn("- 先用通俗的话说明文档用途。\n\n## 检查清单", text)
        self.assertNotIn("先用通俗的话", library.get(self.root, SQL[0])["raw"])
        self.assertIn("先用通俗的话", memories.spec_rules(self.root, "需求文档"))

    def test_with_no_spec_for_that_kind_it_stays_in_the_library_marked_for_it(self):
        got = self.learn({"mode": "append", "name": SQL[0], "kind": "周报",
                          "body": "## 周报先写数字\n周报第一段先写本周关键数字。", "why": "#7"})
        self.assertEqual(got["added"], 1)
        self.assertIn("## 周报先写数字（只在做「周报」时）", library.get(self.root, SQL[0])["raw"])

    def test_a_full_memory_takes_new_lessons_into_its_closest_section(self):
        body = "\n\n".join(f"## 规则{i}号说明\n第{i}条：按商家计数时做第{i}件事。" for i in range(memories.MAX_SECTIONS))
        library.save(self.root, "满的经验", library.render("满的经验", "要做满的事时打开。", body))
        self.learn({"mode": "append", "name": "满的经验", "body": "## 规则3号补充\n第3条：另外再核对一次。", "why": "#8"})
        self.assertEqual(len(library.get(self.root, "满的经验")["sections"]), memories.MAX_SECTIONS)

    def test_every_change_is_made_at_once_and_can_be_undone(self):
        self.learn({"mode": "append", "name": SQL[0], "body": "## 统计订单先去掉测试单\n先去掉测试单。", "why": "#8"})
        change = tidy.recent(self.root)[0]
        self.assertEqual(change["type"], "memory")
        tidy.undo(self.root, change["id"])
        self.assertNotIn("测试单", library.get(self.root, SQL[0])["raw"])


class PeopleKeepWhoTheyAre(Base):
    def setUp(self):
        super().setUp()
        (self.root / "state/people").mkdir(parents=True)

    def test_what_is_going_on_is_not_kept_in_the_file(self):
        person = {"name": "张三", "messages": 9, "meetings": [], "kind": "同事"}
        text = ("## 是谁\n研发，负责会员接口和支付回调，和本人一起排期。\n\n## 在意什么\n上线时间和需求是否写清楚，常问哪天能定稿。\n\n"
                "## 最近和本人在做的事\n- 11-28 在改接口\n\n## 接下来怎么跟进\n- 催接口")
        self.assertIsNone(contacts.accept(self.root, person, text, datetime.now(TZ)))
        kept = contacts.understanding(self.root, "张三")
        self.assertIn("研发", kept)
        self.assertNotIn("在改接口", kept)
        self.assertNotIn("催接口", kept)
        self.assertIsNotNone(contacts.check("## 是谁\n研发。\n\n## 最近和本人在做的事\n- 在改接口"), "two sections about the person")

    def test_a_client_page_works_out_what_is_going_on_and_how_to_follow_up(self):
        now = datetime(2026, 12, 1, 10, 0, tzinfo=TZ)
        person = {"name": "王总", "kind": "客户", "messages": 3, "meetings": [], "last": "2026-11-26 19:21"}
        items = [{"n": 11, "title": "给王总发报价单", "status": "未开始", "next": "把报价单发给王总", "due": "2026-12-05",
                  "participants": {}, "origin": {"person": "王总"}, "ownership": {}},
                 {"n": 12, "title": "王总合同盖章", "status": "完成", "finished_at": "2026-11-29T10:00:00+08:00",
                  "participants": {}, "origin": {}, "ownership": {"client": "王总"}},
                 {"n": 13, "title": "别的事", "status": "未开始", "participants": {}, "origin": {}, "ownership": {}}]
        dates = [{"what": "合同到期", "next": "2026-12-20", "left": 19, "on": True}]
        got = contacts.live(self.root, person, items, now, ("王小明",), dates)
        self.assertIn("## 最近和本人在做的事\n- #11 给王总发报价单（未开始，12-05 截止）", got)
        self.assertIn("- #12 王总合同盖章（11-29 已办完）", got)
        self.assertNotIn("#13", got)
        self.assertIn("## 接下来怎么跟进\n- #11：把报价单发给王总（12-05 前）", got)
        self.assertIn("12-20 合同到期（还有 19 天）", got)

    def test_a_client_with_nothing_open_still_says_where_it_stands(self):
        now = datetime(2026, 12, 1, 10, 0, tzinfo=TZ)
        person = {"name": "王总", "kind": "客户", "messages": 1, "meetings": [], "last": "2026-11-26 19:21"}
        got = contacts.live(self.root, person, [], now, ("王小明",), [])
        self.assertIn("## 接下来怎么跟进\n- 目前没有和TA在办的事；上次往来是 11-26。", got)

    def test_the_work_reads_only_who_they_are(self):
        (self.root / "state/people/张三.md").write_text("# 张三\n\n## 是谁\n研发。\n\n## 接下来怎么跟进\n- 催接口", encoding="utf-8")
        got = "\n".join(contacts.about(self.root, ["张三"]))
        self.assertIn("研发", got)
        self.assertNotIn("催接口", got)


class TheMergeCanBeUndone(Base):
    def setUp(self):
        super().setUp()
        library.save(self.root, "需求与方案", library.render("需求与方案", "要写需求文档、写方案时打开。",
                     "## 给老板看的先讲用途（只在做「需求文档」时）\n先用通俗的话说明文档用途。\n\n**Why:** 老板看不懂\n\n"
                     "## 构思玩法先看同类产品\n先看同类产品让用户做了什么选择。"))
        specs._path(self.root, "产品需求").parent.mkdir(parents=True, exist_ok=True)
        specs._path(self.root, "产品需求").write_text("## 结构\n1. 结论\n\n## 要求\n- 沿用页面上的名称\n", encoding="utf-8")
        (self.root / "state/people").mkdir(parents=True)
        (self.root / "state/people/张三.md").write_text("# 张三\n\n## 是谁\n研发。\n\n## 最近和本人在做的事\n- 11-28 在改接口\n",
                                                       encoding="utf-8")
        (self.root / "state/profile_draft.md").write_text("旧草稿", encoding="utf-8")

    def test_migrate_then_rollback(self):
        before = {p: p.read_bytes() for p in (self.root / "state").rglob("*.md")}
        out = memories.migrate(self.root)
        self.assertTrue(Path(out["backup"], "manifest.json").is_file())
        self.assertIn("先用通俗的话说明文档用途", specs.text(self.root, "产品需求"))
        self.assertNotIn("给老板看的先讲用途", library.get(self.root, "需求与方案")["raw"])
        self.assertIn("构思玩法先看同类产品", library.get(self.root, "需求与方案")["raw"])
        self.assertNotIn("在改接口", contacts.understanding(self.root, "张三"))
        self.assertTrue(memory.profile(self.root)["text"].startswith("# 关于王小明\n"))
        self.assertFalse((self.root / "state/profile_draft.md").exists())
        self.assertTrue(memories.migrate(self.root).get("again"), "done once")
        memories.rollback(self.root, out["backup"])
        after = {p: p.read_bytes() for p in (self.root / "state").rglob("*.md") if memories.BACKUP not in str(p)}
        self.assertEqual(after, before)
        self.assertIsNone(thread.setting(self.root, memories.MERGED, None))


class PlacingItemsIsNotMemory(Base):
    def test_items_placed_in_projects_are_not_listed_with_the_memory(self):
        tidy._record(self.root, "job-1", "place_item", "#7 → 会员", "同一个项目", {"n": 7, "rid": "rec1", "project": "会员", "_auto": True}, "used")
        self.learn = memories.learn(self.root, [{"mode": "append", "name": SQL[0], "body": "## 统计订单先去掉测试单\n先去掉测试单。", "why": "#8"}], "job-1")
        self.assertEqual([c["type"] for c in tidy.recent(self.root)], ["memory"])


if __name__ == "__main__":
    unittest.main()

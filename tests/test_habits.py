"""记忆模板: the owner's way of writing each kind of thing, learnt from what they wrote and said (every sentence with
where it came from), given to the AI that does the work, checked on what it hands in, and changed one sentence at a
time by what the owner says later (each change said in the conversation, with 撤销)."""
import json
from pathlib import Path
import tempfile
import unittest

from agent_matrix import habits, specs, thread

INDEX = {
    "D1": {"type": "doc", "title": "观己｜社区｜树洞 2.1｜需求", "url": "https://x.feishu.cn/docx/a1", "era": "用 AI 之前", "kind": "需求文档", "file": "素材/D1.md"},
    "D2": {"type": "doc", "title": "观己｜工具｜小组件 2.2｜需求", "url": "https://x.feishu.cn/docx/a2", "era": "用 AI 之后", "kind": "需求文档", "file": "素材/D2.md"},
    "A1": {"type": "ai_chat", "app": "Cindy", "title": "需求文档要按框架写", "at": "2026-11-30", "file": "素材/A1.md"},
    "F1": {"type": "feedback", "verdict": "退回", "item": "#176", "at": "2026-11-30", "file": "素材/F1.md"},
}
SAID = "我要的是背景、目标、需求、验收 这个框架来写需求的"


def kind_from_run(**over):
    k = {"name": "需求文档", "like": "需求文档", "aliases": ["PRD"], "needs_prototype": True,
         "sections": {"结构": [{"text": "整份按「背景、目标、需求、验收」四块写", "from": ["A1", "D1"]}],
                      "必有内容": [{"text": "有界面就画原型，每个状态一张", "from": ["F1", "D2"]},
                                   {"text": "验收逐条可测", "from": ["D1"]}],
                      "依据怎么标": [{"text": "不写【1】这类编号引用", "from": ["A1"], "always": "这种【1】【5】的引用谁会看"}]},
         "examples": ["D1", "D2"]}
    k.update(over)
    return k


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()
        self.run_dir = self.root / "run"
        (self.run_dir / "素材").mkdir(parents=True)
        said = {"A1": f"- {SAID}\n- 你搜一下我之前需求怎么写的", "F1": "退回：玩法没写，原型没画"}
        for sid, src in INDEX.items():
            (self.run_dir / f"素材/{sid}.md").write_text(said.get(sid) or f"# {src['title']}\n## 背景\n正文", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def learnt(self):
        clean, problems = habits.check({"kinds": [kind_from_run()]}, INDEX, habits.explicit(INDEX, self.run_dir))
        self.assertEqual(problems, [])
        habits.apply(self.root, clean, INDEX, self.run_dir)
        return habits.load(self.root, "需求文档")


class Learning(Base):
    def test_every_sentence_needs_a_source_and_examples_are_the_owners_own(self):
        k = kind_from_run(examples=["A1"])
        k["sections"]["标题"] = [{"text": "标题写成品名", "from": []}]
        k["sections"]["结构"].append({"text": "每块写现在、改成、规则（团队范例 T8 同此写法）", "from": ["D2"]})
        clean, _ = habits.check({"kinds": [kind_from_run(sections={**k["sections"], "标题": [{"text": "x", "from": ["D1"]}]})]}, INDEX)
        self.assertEqual(clean[0]["sections"]["结构"][-1]["text"], "每块写现在、改成、规则", "a material number is not part of the sentence")
        _, problems = habits.check({"kinds": [k]}, INDEX)
        self.assertIn("没写出处", problems[0])
        self.assertIn("examples 要写 1–2 份本人自己写的文档", problems[0])

    def test_what_the_owner_said_outright_has_to_be_in_the_template(self):
        said = habits.explicit(INDEX, self.run_dir)
        self.assertTrue(any(s["id"] == "A1" and "背景、目标、需求、验收" in s["text"] for s in said), said)
        k = kind_from_run()
        k["sections"]["结构"] = [{"text": "现在、改成、规则", "from": ["D2"]}]
        k["sections"]["依据怎么标"] = [{"text": "依据放在依据列", "from": ["D1"]}]
        _, problems = habits.check({"kinds": [k]}, INDEX, said)
        self.assertIn("本人明确说过、却没写进模板：A1", problems[0])
        _, problems = habits.check({"kinds": [k], "skipped": [{"id": "A1", "why": "说的是另一类"}]}, INDEX, said)
        self.assertEqual(problems, [], "skipped with a reason is fine")
        k["sections"]["依据怎么标"] = [{"text": "依据放在依据列", "from": ["A1"], "always": "我要的是这个框架来写需求的"}]   # cited, but not where it belongs
        _, problems = habits.check({"kinds": [k]}, INDEX, said)
        self.assertIn("说的是「结构」，要写进「结构」那一节", problems[0])

    def test_what_was_said_once_about_one_thing_stays_with_that_thing(self):
        k = kind_from_run()
        k["sections"]["必有内容"].append({"text": "平台规范逐条注明依据哪一条", "from": ["F1"]})
        _, problems = habits.check({"kinds": [k]}, INDEX)
        self.assertIn("「平台规范逐条注明依据哪一条」只来自一次（F1）", problems[0])
        k["sections"]["必有内容"][-1]["always"] = "以后需求都要按平台规范写"
        clean, problems = habits.check({"kinds": [k]}, INDEX)
        self.assertEqual(problems, [], "the owner said it holds from now on")

    def test_a_project_has_its_own_way_and_the_shared_one(self):
        k = kind_from_run()
        k["sections"]["标题"] = [{"text": "「产品｜模块｜主题｜需求」", "from": ["D1", "D2"], "scope": "纸月"},
                                {"text": "「【端】【版本】产品名需求文档」", "from": ["D1", "D2"], "scope": "晴川"}]
        clean, _ = habits.check({"kinds": [k]}, INDEX)
        habits.apply(self.root, clean, INDEX, self.run_dir)
        md = (self.root / "state/specs/需求文档.md").read_text(encoding="utf-8")
        self.assertIn("- 〔纸月〕「产品｜模块｜主题｜需求」", md)
        text = habits.block(self.root, "需求文档", project="纸月 App")
        self.assertIn("「产品｜模块｜主题｜需求」", text)
        self.assertNotIn("【端】【版本】", text, "another project's way is left out")
        self.assertIn("整份按「背景、目标、需求、验收」四块写", text, "the shared way stays")
        self.assertTrue(habits.owner_edit(self.root, "需求文档", md))
        self.assertEqual(habits.load(self.root, "需求文档")["sections"]["标题"][0].get("scope"), "纸月", "an edit keeps the project")

    def test_english_owner_gets_english_headings_and_starters(self):
        self.assertEqual(habits.lang_of("Sales manager at a SaaS company, writes proposals in Google Docs"), "en")
        self.assertEqual(habits.lang_of("产品经理，负责需求文档"), "zh")
        self.assertEqual(habits.section_of("Please stop using footnote numbers like [1]"), "依据怎么标")
        self.assertEqual(habits.section_of("The proposal should always start with the client's problem"), "结构")
        self.assertEqual(habits.section_of("验收逐条编号，每条写清在哪个页面、做什么操作"), "结构", "about the acceptance list, not titles")
        self.assertEqual(habits.section_of("标题按统一命名规范来"), "标题")
        self.assertTrue(habits.DOC_WORDS.search("rewrite the proposal") and habits.SAYS_HOW.search("you should always use a table"))
        data = {"lang": "en", "sections": {"结构": [{"text": "Problem first, then the solution", "from": ["A1"]}]},
                "sources": {"A1": {"type": "ai_chat", "app": "Claude Code", "at": "2026-11-28"}}, "examples": [{"title": "Proposal — Acme"}]}
        md = habits.render(data)
        self.assertIn("## Structure\n- Problem first, then the solution (from what you told Claude Code (11-28))", md)
        self.assertIn("## Examples", md)
        self.assertEqual(habits.parse(md), {"结构": ["Problem first, then the solution"]})
        self.assertEqual(habits.parse("## Structure\n- Problem first"), {"结构": ["Problem first"]})
        self.assertIn("客户方案", habits.role_kinds("Account executive, enterprise sales"))

    def test_a_pre_ai_document_has_to_be_among_the_examples(self):
        _, problems = habits.check({"kinds": [kind_from_run(examples=["D2"])]}, INDEX)
        self.assertIn("范例至少要有一份是那时的", problems[0])

    def test_the_template_is_stored_readable_with_sources_and_a_version(self):
        data = self.learnt()
        md = (self.root / "state/specs/需求文档.md").read_text(encoding="utf-8")
        self.assertIn("## 结构", md)
        self.assertIn("整份按「背景、目标、需求、验收」四块写（来自", md)
        self.assertIn("观己｜社区｜树洞 2.1｜需求", md)
        self.assertEqual(data["history"][-1]["by"], "提炼")
        self.assertTrue(specs._meta(self.root, "需求文档").get("template"))
        self.assertTrue(Path(data["examples"][0]["path"]).is_file(), "an example is kept beside the templates")
        card = next(s for s in specs.overview(self.root) if s["kind"] == "需求文档")
        self.assertTrue(card["template"])
        view = habits.overview(self.root, "需求文档")
        said = next(s for s in view["sources"] if s["type"] == "ai_chat")
        self.assertIn("背景、目标、需求、验收", said["text"], "the owner's own words are kept with the source, to check against")

    def test_the_same_sentence_twice_is_one_with_both_sources(self):
        k = kind_from_run()
        k["sections"]["依据怎么标"].append({"text": "不写【1】这类编号引用。", "from": ["D1"]})
        clean, _ = habits.check({"kinds": [k]}, INDEX)
        self.assertEqual([(l["text"], l["from"]) for l in clean[0]["sections"]["依据怎么标"]], [("不写【1】这类编号引用", ["A1", "D1"])])

    def test_another_extraction_keeps_what_the_owner_wrote(self):
        self.learnt()
        md = habits.render(habits.load(self.root, "需求文档")) + "\n"
        md = md.replace("## 标题", "## 标题")   # no-op guard: the readable form round-trips
        edited = habits.parse(md)
        edited["标题"] = ["标题照「观己｜模块｜主题」"]
        text = "\n".join(f"## {s}\n" + "\n".join(f"- {l}" for l in lines) for s, lines in edited.items())
        self.assertTrue(habits.owner_edit(self.root, "需求文档", text))
        self.assertEqual(habits.load(self.root, "需求文档")["history"][-1]["by"], "本人")
        clean, _ = habits.check({"kinds": [kind_from_run()]}, INDEX)
        habits.apply(self.root, clean, INDEX, self.run_dir)
        titles = [l["text"] for l in habits.load(self.root, "需求文档")["sections"]["标题"]]
        self.assertEqual(titles, ["标题照「观己｜模块｜主题」"], "the owner's sentence stays")

    def test_what_was_distilled_can_be_taken_back(self):
        self.learnt()
        change = habits.amend(self.root, "需求文档", "读者", "写给研发和设计开工用", why="读者")
        habits.undo(self.root, "需求文档", 1)   # the distillation, under a later change of the owner's
        data = habits.load(self.root, "需求文档")
        self.assertEqual(list(data["sections"]), ["读者"], "what the owner changed since stays")
        self.assertEqual(data["history"][-1]["undoes"], 1)
        self.assertIsNone(habits.undo(self.root, "需求文档", data["history"][-1]["v"]), "an undo is not itself undone")
        habits.undo(self.root, "需求文档", change["v"])
        self.assertEqual(habits.load(self.root, "需求文档"), {}, "nothing left: no template for this kind")
        self.assertFalse(specs._meta(self.root, "需求文档").get("template"))
        self.assertIn("起步写法", habits.block(self.root, "需求文档"))

    def test_the_old_spec_of_the_same_kind_is_folded_in_and_comes_back_on_undo(self):
        specs.save(self.root, "产品需求", "## 结构\n1. 背景")
        specs._set_meta(self.root, "产品需求", by="history", like="需求文档")
        specs.save(self.root, "我的需求", "## 结构\n本人自己写的")   # by 本人: never folded away
        old = habits.old_specs(self.root)
        self.assertIn("产品需求", old)
        self.assertNotIn("我的需求", old)
        clean, _ = habits.check({"kinds": [kind_from_run(replaces=["产品需求", "我的需求", "不存在"])]}, INDEX, old=old)
        self.assertEqual(clean[0]["replaces"], ["产品需求"])
        habits.apply(self.root, clean, INDEX, self.run_dir)
        self.assertNotIn("产品需求", specs.kinds(self.root), "one memory for one kind, not two")
        self.assertEqual(habits.resolve(self.root, "产品需求"), "需求文档")
        self.assertIn("并入了原来的「产品需求」规格", habits.load(self.root, "需求文档")["history"][-1]["why"])
        habits.undo(self.root, "需求文档", 1)
        self.assertEqual(specs.text(self.root, "产品需求"), "## 结构\n1. 背景", "taken back: the old spec is there again")
        self.assertEqual(specs._meta(self.root, "产品需求").get("by"), "history")

    def test_a_kind_named_differently_finds_the_owners_template(self):
        self.learnt()
        self.assertEqual(habits.resolve(self.root, "PRD"), "需求文档")
        self.assertEqual(habits.resolve(self.root, "产品需求"), "需求文档")


class Feedback(Base):
    def test_feedback_changes_one_sentence_of_one_section_and_can_be_undone(self):
        before = self.learnt()
        change = habits.amend(self.root, "需求文档", "必有内容", "有界面就画原型：默认、加载失败、无内容三种状态各一张",
                              why="原型只画了一张", source={"type": "feedback", "verdict": "要改", "at": "2026-12-01", "text": "原型只画了一张"})
        self.assertEqual(change["section"], "必有内容")
        self.assertEqual(change["before"], "有界面就画原型，每个状态一张")
        after = habits.load(self.root, "需求文档")
        for sec in habits.SECTIONS:
            if sec != "必有内容":
                self.assertEqual(after["sections"].get(sec), before["sections"].get(sec), sec)
        self.assertEqual([l["text"] for l in after["sections"]["必有内容"]][1], "验收逐条可测", "the other sentence stays")
        entry = after["history"][-1]
        self.assertEqual((entry["by"], entry["why"], entry["v"]), ("反馈", "原型只画了一张", change["v"]))
        self.assertIsNone(habits.amend(self.root, "需求文档", "必有内容", "有界面就画原型：默认、加载失败、无内容三种状态各一张"),
                          "said already")
        habits.undo(self.root, "需求文档", change["v"])
        self.assertEqual([l["text"] for l in habits.load(self.root, "需求文档")["sections"]["必有内容"]],
                         ["有界面就画原型，每个状态一张", "验收逐条可测"])
        self.assertIsNone(habits.undo(self.root, "需求文档", change["v"]), "once")

    def test_a_change_is_said_in_the_items_conversation_with_undo(self):
        self.learnt()
        change = habits.amend(self.root, "需求文档", "标题", "标题写成「观己｜模块｜主题 版本｜需求」", why="标题不对")
        habits.tell(self.root, change, record_id="rec1")
        said = [e for e in thread.history(self.root, ["rec1"])["rec1"]["messages"] if (e.get("url") or "").startswith(habits.UNDO)]
        self.assertEqual(len(said), 1)
        self.assertIn("改了「需求文档」记忆模板的「标题」", said[0]["text"])
        self.assertEqual(habits.undo_link(said[0]["url"]), {"kind": "需求文档", "v": change["v"]})

    def test_with_no_item_xiaoqing_says_it_in_its_own_chat_once(self):
        from agent_matrix import xiaobo_chat
        self.learnt()
        change = habits.amend(self.root, "需求文档", "读者", "写给研发和设计开工用", why="读者")
        habits.tell(self.root, change)
        shown = [m for m in xiaobo_chat.messages(self.root) if m.get("undo")]
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0]["undo"], {"kind": "需求文档", "v": change["v"]})
        self.assertEqual(len([m for m in xiaobo_chat.messages(self.root) if m.get("undo")]), 1, "said once")

    def test_a_learning_draft_lands_in_the_named_section(self):
        from agent_matrix import memories
        self.learnt()
        got = memories.learn(self.root, [{"mode": "template", "kind": "PRD", "section": "依据怎么标",
                                          "replace": "不写【1】这类编号引用", "with": "依据写在表格的「依据」列，不写编号引用",
                                          "why": "这种【1】【5】的引用没人看"}], "learn-1", record_id="rec9")
        self.assertEqual(got["added"], 1)
        self.assertEqual([l["text"] for l in habits.load(self.root, "需求文档")["sections"]["依据怎么标"]],
                         ["依据写在表格的「依据」列，不写编号引用"])
        self.assertTrue(any((e.get("url") or "").startswith(habits.UNDO) for e in thread.history(self.root, ["rec9"])["rec9"]["messages"]))

    def test_the_working_ais_own_notes_never_go_into_the_owners_template(self):
        from agent_matrix import memories
        self.learnt()
        before = habits.load(self.root, "需求文档")["sections"]
        memories.learn(self.root, [{"mode": "append", "kind": "需求文档", "body": "## 要求\n- 先写结论", "why": "我觉得"}], "item-rec1")
        self.assertEqual(habits.load(self.root, "需求文档")["sections"], before)


class TeamFeishu:
    """The team's spec links to an example a search does not find; the search also finds an AI's draft and a spec of
    the owner's that is already among their own documents."""
    def __init__(self):
        self.fetched = []

    def _exec(self, argv):
        if argv[:2] == ["docs", "+search"]:
            hit = lambda t, token: {"title_highlighted": t, "result_meta": {"token": token, "doc_types": "DOCX", "owner_name": "同事",
                                                                         "url": f"https://x.feishu.cn/wiki/{token}", "update_time_iso": "2026-11-20"}}
            return {"results": [hit("观己｜统一命名与产品文档规范", "S" * 20), hit("AI 写的模板草稿", "M" * 20), hit("周会纪要", "W" * 20)]}
        if argv[:2] == ["docs", "+fetch"]:
            self.fetched.append(argv[3])
            if argv[3].endswith("S" * 20):
                return {"document": {"content": "## 正文最小模板\n背景、目标、需求、验收\n范例：[观己｜洞察卡｜保存分享 2.2｜需求](https://x.feishu.cn/wiki/" + "E" * 20 + ")"}}
            return {"document": {"content": "## 用户现在卡在哪\n" + "现在、改成、规则。" * 40}}
        raise AssertionError(argv)


class Team(Base):
    def test_the_teams_specs_are_found_and_their_examples_followed(self):
        client = TeamFeishu()
        got = habits.team_docs(self.root, client, kinds_=["需求文档"], made=({"M" * 20}, set()))
        titles = {d["title"]: d for d in got}
        self.assertEqual(set(titles), {"观己｜统一命名与产品文档规范", "观己｜洞察卡｜保存分享 2.2｜需求"})
        self.assertEqual(titles["观己｜洞察卡｜保存分享 2.2｜需求"]["via"], "观己｜统一命名与产品文档规范", "found from the spec, not by a search")
        self.assertEqual(titles["观己｜洞察卡｜保存分享 2.2｜需求"]["kind"], "需求文档")
        self.assertEqual(habits.source_label(titles["观己｜洞察卡｜保存分享 2.2｜需求"]), "团队范例《观己｜洞察卡｜保存分享 2.2｜需求》")

    def test_the_team_spec_is_given_in_its_own_words_after_the_owners_way(self):
        index = {**INDEX, "T1": {"type": "team", "title": "观己｜统一命名与产品文档规范", "url": "https://x.feishu.cn/wiki/S", "by": "同事", "file": "素材/T1.md"}}
        (self.run_dir / "素材/T1.md").write_text("## 正文最小模板\n不做事项、边界与异常、数据与埋点", encoding="utf-8")
        k = kind_from_run(team=["T1", "D1"])
        k["sections"]["必有内容"].append({"text": "需求里写不做事项、边界与异常（团队规范写的是单独成节，以本人为准）", "from": ["T1"]})
        clean, problems = habits.check({"kinds": [k]}, index, habits.explicit(index, self.run_dir))
        self.assertEqual(problems, [])
        self.assertEqual(clean[0]["team"], ["T1"], "only the team's documents")
        habits.apply(self.root, clean, index, self.run_dir)
        md = habits.render(habits.load(self.root, "需求文档"))
        self.assertIn("（来自团队规范《观己｜统一命名与产品文档规范》）", md)
        self.assertIn("## " + habits.TEAM_HEAD, md)
        text = habits.block(self.root, "需求文档")
        self.assertIn("### 团队规范原文：《观己｜统一命名与产品文档规范》（补充：和上面本人的写法冲突时以本人为准", text)
        self.assertIn("> 不做事项、边界与异常、数据与埋点", text)
        self.assertLess(text.index("## 结构"), text.index("团队规范原文"), "the owner's way first")


class OtherAIs(Base):
    def test_a_document_another_ai_created_is_its_draft_not_the_owners_writing(self):
        chat = self.root / ".claude/projects/-Users-me-Angles"
        chat.mkdir(parents=True)
        rows = [
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "toolu_create01", "input": {
                "command": "lark-cli docs +create --title 小组件需求 --content @prd.md --as user"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_create01", "content":
                '{"document": {"document_id": "' + "U" * 22 + '", "url": "https://x.feishu.cn/docx/' + "U" * 22 + '"}}'}]}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "toolu_update02", "input": {
                "command": "lark-cli docs +update --doc https://x.feishu.cn/wiki/" + "K" * 22 + " --command append"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_update02", "content":
                "https://x.feishu.cn/wiki/" + "K" * 22}]}},
        ]
        (chat / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        self.assertEqual(habits.ai_created(["ai:claude"], home=self.root), {"U" * 22}, "an edit of the owner's page is not a draft")
        self.assertEqual(habits.ai_created([], home=self.root), set(), "only where the owner agreed to be read")
        self.assertEqual(habits._doc_token({"icon_info": json.dumps({"token": "U" * 22})}), "U" * 22)


class LongConversations(Base):
    def test_what_was_said_early_in_a_long_conversation_stays(self):
        import sqlite3
        from datetime import datetime, timedelta
        base = self.root / "Library/Application Support/Cindy"
        base.mkdir(parents=True)
        db = sqlite3.connect(base / "cindy-test.db")
        db.execute("CREATE TABLE sessions (id TEXT, title TEXT, source TEXT, orca_role TEXT)")
        db.execute("CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT, created_at INTEGER)")
        db.execute("INSERT INTO sessions VALUES ('lead', '会议与待办自动化', 'desktop', 'lead')")
        day1 = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=2)   # noon: a run near midnight keeps each day whole
        ms = lambda d: int(d.timestamp() * 1000)
        db.execute("INSERT INTO messages VALUES ('lead', 'user', ?, ?)", (json.dumps({"text": SAID}), ms(day1)))
        for i in range(12):   # a busy day after it
            db.execute("INSERT INTO messages VALUES ('lead', 'user', ?, ?)", (json.dumps({"text": f"周报要写成表格，第 {i} 条"}), ms(day1 + timedelta(days=1, minutes=i))))
        db.execute("INSERT INTO messages VALUES ('lead', 'user', ?, ?)",
                   (json.dumps({"orcaSource": "worker", "content": "需求文档我按背景写成了表格"}), ms(day1 + timedelta(days=1, hours=2))))
        db.commit()
        db.close()
        got = habits.ai_chats(self.root, ["ai:cindy"], home=self.root)
        self.assertEqual(len(got), 2, "one per conversation and day")
        self.assertTrue(any(SAID in g["text"] for g in got), "the early words are not pushed out by later ones")
        self.assertFalse(any("我按背景写成了表格" in g["text"] for g in got), "what a worker reported is not the owner's")
        self.assertEqual(habits.ai_chats(self.root, ["ai:claude"], home=self.root), [], "Cindy only when the owner agreed to it")

    def test_a_long_message_keeps_what_it_says_about_writing(self):
        long = "这个是给我交付的需求文档 " + "我看了一下觉得不对 " * 60 + "我要的是背景、目标、需求、验收 这个框架来写需求的 " + "后面还有别的话 " * 30
        part = habits._said_part(long)
        self.assertIn("背景、目标、需求、验收", part)
        self.assertLessEqual(len(part), 700)


class FromOtherAIs(Base):
    def test_what_the_owners_ais_keep_is_material_and_an_installed_skill_is_not_a_habit(self):
        from unittest import mock
        from agent_matrix import aisources, projects
        hits = [
            {"tool": "ai:cindy", "tool_name": "Cindy", "type": "memory", "path": "/m/feedback_prd.md", "title": "feedback_guanji-prd-follow-unified-template",
             "text": "本人要求：观己的需求文档按统一模板写，背景、目标、需求、验收", "mtime": 1796000000},
            {"tool": "ai:claude", "tool_name": "Claude Code", "type": "skill", "path": "/s/requirement-doc-sync-flow/SKILL.md", "title": "requirement-doc-sync-flow",
             "text": "观己需求文档同步：先查需求池，再按章节写", "mtime": 1796000000},
            {"tool": "ai:claude", "tool_name": "Claude Code", "type": "skill", "path": "/s/seo/SKILL.md", "title": "seo",
             "text": "SEO checklist for any website: 要写 meta 标题", "mtime": 1796000000},
        ]
        with mock.patch.object(aisources, "search", lambda *a, **k: hits), \
                mock.patch.object(projects, "all", lambda root: [{"id": 1, "name": "观己 App"}]):
            got = habits.ai_material(self.root, ["需求文档"])
        self.assertEqual([g["title"] for g in got], ["feedback_guanji-prd-follow-unified-template", "requirement-doc-sync-flow"])
        self.assertEqual(habits.source_label(got[0]), "本人在 Cindy 的记忆《feedback_guanji-prd-follow-unified-template》")
        self.assertEqual(habits.source_label(got[1]), "本人在 Claude Code 的技能《requirement-doc-sync-flow》")

    def test_switching_a_source_off_takes_what_it_taught_out_of_the_templates(self):
        index = {**INDEX, "R1": {"type": "ai_memory", "tool": "ai:cindy", "app": "Cindy", "what": "memory", "title": "feedback_prd",
                                 "path": "/m/feedback_prd.md", "file": "素材/R1.md"}}
        (self.run_dir / "素材/R1.md").write_text("按统一模板写", encoding="utf-8")
        k = kind_from_run()
        k["sections"]["结构"].append({"text": "按团队统一模板的章节写", "from": ["R1"]})
        k["sections"]["必有内容"][0]["from"].append("R1")
        clean, _ = habits.check({"kinds": [k]}, index, habits.explicit(index, self.run_dir))
        habits.apply(self.root, clean, index, self.run_dir)
        self.assertEqual(habits.forget(self.root, "ai:cindy"), ["需求文档"])
        data = habits.load(self.root, "需求文档")
        self.assertNotIn("按团队统一模板的章节写", [l["text"] for l in data["sections"]["结构"]], "only from it: gone")
        self.assertEqual(data["sections"]["必有内容"][0]["text"], "有界面就画原型，每个状态一张", "also from others: stays")
        self.assertFalse(any(s.get("tool") == "ai:cindy" or s.get("app") == "Cindy" for s in data["sources"].values()))
        self.assertIn("你关掉了", data["history"][-1]["why"])
        self.assertEqual(habits.forget(self.root, "ai:cindy"), [], "nothing left of it")


class Giving(Base):
    def test_the_ai_gets_the_owners_way_with_sources_and_an_example(self):
        self.learnt()
        text = habits.block(self.root, "PRD")
        self.assertIn("## 本人的「需求文档」写法（照这个写）", text)
        self.assertIn("《观己｜社区｜树洞 2.1｜需求》", text)
        self.assertIn("本人自己写的范例", text)
        self.assertTrue(habits.prototype_wanted(self.root, "需求文档"))

    def test_with_no_history_the_starter_says_it_is_only_that(self):
        text = habits.block(self.root, "需求文档")
        self.assertIn("起步写法", text)
        self.assertIn("背景", text)
        self.assertTrue(habits.prototype_wanted(self.root, "需求文档"), "a requirements document shows screens")


OLD_176 = """# 五、2.4 首批需求：桌面小组件

本稿已按本人要求改写，回填到 2.4 文档。

## 五、2.4 首批需求
小组件尺寸遵循苹果规范【1】【5】，点击小组件进入 App[3]。
"""

GOOD = """# 观己｜工具｜桌面小组件 2.4｜需求

## 背景
用户每天打开 App 才能看到今日运势。

## 目标
不打开 App 也能看到。

## 需求
需求一：小组件，点击进入今日运势页面。

![默认状态](原型/01-默认.png)

## 验收
1. 添加小组件后显示今日运势。
"""


class Checking(Base):
    def test_the_old_176_draft_fails_the_floor(self):
        problems = habits.floor_problems(OLD_176, "撰写桌面小组件需求文档")
        joined = "；".join(problems)
        self.assertIn("引用编号", joined)
        self.assertIn("章节编号", joined)
        self.assertIn("做的过程", joined)
        self.assertEqual(habits.floor_problems(GOOD, "撰写桌面小组件需求文档"), [])
        self.assertIn("标题「撰写桌面小组件需求文档」是任务名", "".join(habits.floor_problems("# 撰写桌面小组件需求文档\n正文")))

    def test_what_a_normal_document_says_is_not_taken_for_a_breach(self):
        normal = """# 观己｜工具｜打卡提醒 2.4｜需求

## 背景
上线日期见版本计划 [2026-12-07]，依据：[苹果小组件规范](https://developer.apple.com/design/widgets)。

## 需求
【1】首页入口：点开显示「我已经打卡了」。
【2】这一轮抽卡结束后提醒；发布前实习生按清单自查。
"""
        self.assertEqual(habits.floor_problems(normal, "撰写打卡提醒需求"), [])
        self.assertEqual(habits.floor_problems("白桦书店每天九点开门，请九点再来。"), [], "a short answer is not a document")
        self.assertIn("引用编号", "".join(habits.floor_problems(normal + "\n留存会提升。[3]\n")))
        self.assertIn("做的过程", "".join(habits.floor_problems(normal + "\n本稿由本人评审后交小清回填至会员方案。\n")))

    def test_a_document_with_screens_needs_its_prototypes(self):
        work = self.root / "w"
        work.mkdir()
        self.assertIn("原型图", habits.prototype_problem("# 标题\n点击按钮", work, True))
        self.assertIn("不在文件夹里", habits.prototype_problem(GOOD, work, True))
        (work / "原型").mkdir()
        (work / "原型/01-默认.png").write_bytes(b"png")
        self.assertEqual(habits.prototype_problem(GOOD, work, True), "")
        self.assertEqual(habits.prototype_problem("# 标题", work, False), "")

    def test_a_document_that_breaks_the_floor_is_sent_back(self):
        from agent_matrix import itemwork
        work = self.root / "state/work/rec1"
        work.mkdir(parents=True)
        (work / "交付.md").write_text(OLD_176, encoding="utf-8")
        (work / "结果.json").write_text(json.dumps({"outcome": "done", "form": "文档", "summary": "写好了",
                                                   "sources": ["https://x.feishu.cn/docx/a1"]}, ensure_ascii=False), encoding="utf-8")
        _, problem = itemwork.check_result(work, {"record_id": "rec1"}, self.root)
        self.assertIn("交付的底线没守住", problem or "")
        self.assertIn("引用编号", problem)


class Publishing(unittest.TestCase):
    def test_a_document_is_cut_where_it_shows_its_prototypes(self):
        from agent_matrix import prework
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "交付.md"
            (Path(tmp) / "原型").mkdir()
            (Path(tmp) / "原型/01-默认.png").write_bytes(b"png")
            text = GOOD + "\n![不在的图](原型/02.png)\n![网图](https://x/y.png)\n尾巴"
            parts = prework._parts(path, text)
            self.assertEqual(len(parts), 2)
            self.assertTrue(parts[0][0].endswith("点击进入今日运势页面。\n\n"))
            self.assertEqual((parts[0][1].name, parts[0][2]), ("01-默认.png", "默认状态"))
            self.assertIn("## 验收", parts[1][0])
            self.assertIn("![不在的图](原型/02.png)", parts[1][0], "a picture that is not there stays as written")
            self.assertIsNone(parts[1][1])
            self.assertEqual(prework._parts(path, "# 无图\n正文"), [("# 无图\n正文", None, "")])
            charted = prework._parts(path, "# 流程\n先看图：\n```mermaid\nflowchart TD\n  A[抽牌] --> B{已登录？}\n```\n图后的话")
            self.assertEqual(charted[0], ("# 流程\n先看图：\n", {"mermaid": "flowchart TD\n  A[抽牌] --> B{已登录？}"}, ""),
                             "a mermaid chart becomes a Feishu whiteboard where it stands, not code")
            self.assertEqual(charted[1][0].strip(), "图后的话")

    def test_blank_around_a_prototype_is_cut_and_flagged(self):
        from PIL import Image, ImageDraw
        from agent_matrix import wireframe
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "原型").mkdir()
            png = Path(tmp) / "原型/01.png"
            im = Image.new("RGB", (390, 844), "white")
            ImageDraw.Draw(im).rectangle((20, 20, 370, 300), fill="#ddd", outline="#333")
            im.save(png)
            self.assertGreater(wireframe.blank_share(png), 0.4)
            self.assertIn("大片空白", habits.prototype_problem("# 需求\n![默认](原型/01.png)", tmp, True))
            self.assertTrue(wireframe.crop(png))
            with Image.open(png) as cut:
                self.assertLess(cut.height, 400, "as tall as what is drawn")
            self.assertEqual(habits.prototype_problem("# 需求\n![默认](原型/01.png)", tmp, True), "")
            self.assertFalse(wireframe.crop(png), "already tight")

    def test_a_document_well_over_the_owners_length_is_sent_back_to_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "state").mkdir()
            habits._write(root, "需求文档", {"like": "需求文档", "sources": {}, "examples": [], "history": [], "sections": {
                "语气篇幅": [{"text": "完整又精简：正文目标 1 万字左右，超了先删重复（来自本人 12-01 的纠正）", "from": []}]}}, by="habits")
            self.assertEqual(habits.target_length(root, "需求文档"), (10000, "字"))
            long = "# 观己｜小组件｜需求\n" + "用户点抽卡后看到今天的牌。" * 1100 + "\n```mermaid\n" + "A-->B\n" * 3000 + "```\n"
            said = habits.length_problem(root, "需求文档", long)
            self.assertIn("正文约 14310 字", said, "the text only: not the chart code")
            self.assertIn("本人要的是 10000 字左右", said)
            self.assertEqual(habits.length_problem(root, "需求文档", "# 短\n" + "一句。" * 3000), "", "within it")
            self.assertEqual(habits.length_problem(root, "方案", long), "", "no length asked for this kind")
            habits._write(root, "Proposal", {"like": "Proposal", "lang": "en", "sources": {}, "examples": [], "history": [], "sections": {
                "语气篇幅": [{"text": "Keep it under 1,500 words", "from": []}]}}, by="habits")
            self.assertEqual(habits.target_length(root, "Proposal"), (1500, "words"))
            self.assertIn("about 2400 words", habits.length_problem(root, "Proposal", "word " * 2400))

    def test_the_same_page_linked_twice_is_flagged(self):
        doc = ("# 观己｜记录看见｜小组件｜需求\n## 规则\n尺寸按苹果规范（https://developer.apple.com/design/human-interface-guidelines/widgets#Specifications）。\n"
               "点击区域也按它（https://developer.apple.com/design/human-interface-guidelines/widgets）。\n## 参考\n- https://developer.android.com/develop/ui/views/appwidgets\n")
        said = habits.floor_problems(doc)
        self.assertTrue(any("同一个网页链了不止一次" in x and "出现 2 次" in x and "后面再提只写名字" in x for x in said), said)
        self.assertFalse(any("文末" in x for x in said), "a link in its paragraph is fine: no moving links to the end")
        once = doc.replace("点击区域也按它（https://developer.apple.com/design/human-interface-guidelines/widgets）。", "点击区域同上。")
        self.assertEqual(habits.floor_problems(once), [], "one link in the paragraph where it is used: fine")
        pile = once + "依据见 https://a.example/1 、https://b.example/2 和 https://c.example/3。\n| 规格 | https://d.example/4 | https://e.example/5 |\n"
        said = habits.floor_problems(pile)
        self.assertTrue(any("有 1 段一段里放了 3 个以上链接" in x and "依据见" in x for x in said), said)
        self.assertTrue(any("引用编号" in x and "文档名加链接" in x for x in habits.floor_problems(once + "规格见官方文档[1]。\n")))


class Disagreeing(Base):
    """本人两条说法冲突时以哪条为准：范围更具体的优先；范围相同较新的优先；两条都是本人原话又判断不了的，待本人确认。"""

    def test_the_rule(self):
        d = habits.decide
        self.assertEqual(d({"scope": "纸月", "at": "2026-10-01"}, {"scope": "", "at": "2026-12-01"})["keep"], "a", "the project's own over the general, however old")
        self.assertEqual(d({"scope": "item"}, {"scope": "纸月"})["keep"], "a", "this item only is narrower still")
        self.assertEqual(d({"at": "2026-11-30", "said": True}, {"at": "2026-12-01", "said": True})["keep"], "b", "the same scope: the newer")
        self.assertEqual(d({"at": "2026-12-01T09:00:00+08:00"}, {"at": "2026-12-01T18:00:00+08:00"})["keep"], "b", "the same day, by the hour")
        self.assertIsNone(d({"at": "2026-12-01", "said": True}, {"at": "2026-12-01T18:00:00+08:00", "said": True})["keep"],
                          "both the owner's words, the same day, no hour on one: 待本人确认")
        self.assertIsNone(d({"said": True}, {"said": True})["keep"])
        self.assertEqual(d({"said": False}, {"said": True})["keep"], "b", "no time to tell: the owner's words over a document's")
        self.assertIn("范围更具体", habits.PRECEDENCE)

    def test_the_distillation_names_what_disagrees_and_the_program_settles_it(self):
        index = {**INDEX, "F2": {"type": "feedback", "verdict": "要改", "at": "2026-12-01", "file": "素材/F1.md"},
                 "A2": {"type": "ai_chat", "app": "Cindy", "at": "2026-12-01", "file": "素材/A1.md"}}
        k = kind_from_run(conflicts=[
            {"section": "语气篇幅", "a": {"text": "并列的写成表格", "from": ["A1"]}, "b": {"text": "并列的写成段落", "from": ["F2"]}},   # 11-30 vs 12-01
            {"section": "依据怎么标", "a": {"text": "链接放文末", "from": ["A2"]}, "b": {"text": "链接放在用到的那段", "from": ["F2"]}},   # both 12-01
            {"section": "标题", "a": {"text": "标题用「产品｜主题」", "from": ["D1"]}, "b": {"text": "标题用「【端】主题」", "from": ["D2"], "scope": "晴川"}},
        ])
        clean, problems = habits.check({"kinds": [k]}, index)
        self.assertEqual(problems, [])
        habits.apply(self.root, clean, index, self.run_dir)
        data = habits.load(self.root, "需求文档")
        self.assertEqual([l["text"] for l in data["sections"]["语气篇幅"]], ["并列的写成段落"], "the same scope: the newer holds, the older goes")
        cites = data["sections"]["依据怎么标"]
        self.assertEqual([l["text"] for l in cites if l.get("pending")], ["链接放文末", "链接放在用到的那段"], "undecided: both stay, 待本人确认")
        titles = data["sections"]["标题"]
        self.assertEqual(len(titles), 2, "a project's own beside the general one")
        self.assertEqual(next(l for l in titles if not l.get("scope"))["yields_to"], ["晴川"])
        self.assertIn("说法冲突的", data["history"][-1]["why"])
        md = (self.root / "state/specs/需求文档.md").read_text(encoding="utf-8")
        self.assertIn("链接放文末（待本人确认）（来自", md)
        self.assertIn("标题用「产品｜主题」（〔晴川〕除外）", md)
        self.assertEqual(habits.parse(md)["标题"], ["标题用「产品｜主题」", "〔晴川〕标题用「【端】主题」"], "the marks are not part of the sentence")
        for_qing = habits.block(self.root, "需求文档", project="晴川 App")
        self.assertIn("「【端】主题」", for_qing)
        self.assertNotIn("「产品｜主题」", for_qing, "in that project the general one gives way")
        self.assertIn("「产品｜主题」", habits.block(self.root, "需求文档", project="纸月"))
        self.assertIn(habits.PRECEDENCE, for_qing)
        self.assertIn("标了「待本人确认」的几句", for_qing)
        self.assertTrue(habits.owner_edit(self.root, "需求文档", md), "an edit of the page as shown changes nothing it should not")
        again = habits.load(self.root, "需求文档")
        self.assertEqual(again["sections"]["标题"], titles)
        self.assertEqual(len(habits.conflicts(again)), 1)

    def test_the_memory_page_tells_once_and_the_owner_decides_with_undo(self):
        index = {**INDEX, "A2": {"type": "ai_chat", "app": "Cindy", "at": "2026-11-30", "file": "素材/A1.md"}}
        clean, _ = habits.check({"kinds": [kind_from_run(conflicts=[
            {"section": "依据怎么标", "a": {"text": "链接放文末", "from": ["A1"]}, "b": {"text": "链接放在用到的那段", "from": ["A2"]}}])]}, index)
        habits.apply(self.root, clean, index, self.run_dir)
        view = habits.overview(self.root, "需求文档")
        self.assertEqual([(c["id"], c["told"], c["lines"]) for c in view["conflicts"]], [("C1", False, ["链接放文末", "链接放在用到的那段"])])
        self.assertTrue(habits.seen_conflicts(self.root, "需求文档", ["C1"]))
        self.assertTrue(habits.overview(self.root, "需求文档")["conflicts"][0]["told"], "told once: not announced again")
        self.assertFalse(habits.seen_conflicts(self.root, "需求文档", ["C1"]))
        v = habits.choose(self.root, "需求文档", "C1", 1)
        data = habits.load(self.root, "需求文档")
        self.assertEqual([l["text"] for l in data["sections"]["依据怎么标"]], ["不写【1】这类编号引用", "链接放在用到的那段"])
        self.assertFalse(any(l.get("pending") for l in data["sections"]["依据怎么标"]))
        self.assertEqual(habits.conflicts(data), [])
        self.assertIsNone(habits.choose(self.root, "需求文档", "C1", 0), "decided already")
        habits.undo(self.root, "需求文档", v)
        self.assertEqual([c["lines"] for c in habits.conflicts(habits.load(self.root, "需求文档"))], [["链接放文末", "链接放在用到的那段"]],
                         "撤销: 待本人确认 again")
        v = habits.choose(self.root, "需求文档", "C1", "both")
        self.assertEqual(habits.conflicts(habits.load(self.root, "需求文档")), [])
        self.assertEqual(len(habits.load(self.root, "需求文档")["sections"]["依据怎么标"]), 3, "both stay, unmarked")

    def test_the_owners_newer_word_decides_a_pending_one(self):
        index = {**INDEX, "A2": {"type": "ai_chat", "app": "Cindy", "at": "2026-11-30", "file": "素材/A1.md"}}
        clean, _ = habits.check({"kinds": [kind_from_run(conflicts=[
            {"section": "依据怎么标", "a": {"text": "链接放文末", "from": ["A1"]}, "b": {"text": "链接放在用到的那段", "from": ["A2"]}}])]}, index)
        habits.apply(self.root, clean, index, self.run_dir)
        change = habits.amend(self.root, "需求文档", "依据怎么标", "链接放在用到的那段，同一网页只链一次", old="链接放在用到的那段", why="链接别堆在文末")
        self.assertEqual(change["settled"], ["链接放文末"])
        self.assertIn("为准", habits.said(change))
        data = habits.load(self.root, "需求文档")
        self.assertEqual([l["text"] for l in data["sections"]["依据怎么标"]], ["不写【1】这类编号引用", "链接放在用到的那段，同一网页只链一次"])
        habits.undo(self.root, "需求文档", change["v"])
        self.assertEqual(len(habits.conflicts(habits.load(self.root, "需求文档"))), 1, "撤销 brings the open question back")

    def test_a_general_correction_does_not_overwrite_a_projects_own(self):
        self.learnt()
        habits.amend(self.root, "需求文档", "标题", "标题用「【端】【版本】主题」", scope="晴川", why="晴川的标题")
        change = habits.amend(self.root, "需求文档", "标题", "标题用「产品｜模块｜主题」", old="标题用「【端】【版本】主题」", why="标题统一")
        titles = habits.load(self.root, "需求文档")["sections"]["标题"]
        self.assertEqual([(l["text"], l.get("scope"), l.get("yields_to")) for l in titles],
                         [("标题用「【端】【版本】主题」", "晴川", None), ("标题用「产品｜模块｜主题」", None, ["晴川"])],
                         "the narrower holds in its project; the general one for the rest")
        habits.undo(self.root, "需求文档", change["v"])
        self.assertEqual([l["text"] for l in habits.load(self.root, "需求文档")["sections"]["标题"]], ["标题用「【端】【版本】主题」"])

    def test_the_same_sentence_twice_in_a_section_is_made_one_and_can_be_put_back(self):
        self.learnt()
        data = habits.load(self.root, "需求文档")
        twice = dict(data["sections"]["依据怎么标"][0], **{"from": ["D2"]})
        data["sections"]["依据怎么标"].append(twice)
        habits._write(self.root, "需求文档", data, by="habits")
        got = habits.dedupe(self.root, "需求文档")
        self.assertEqual(got["removed"], [("依据怎么标", "不写【1】这类编号引用")])
        lines = habits.load(self.root, "需求文档")["sections"]["依据怎么标"]
        self.assertEqual([(l["text"], l["from"]) for l in lines], [("不写【1】这类编号引用", ["A1", "D2"])], "one, with both sources")
        self.assertEqual((self.root / "state/specs/需求文档.md").read_text(encoding="utf-8").count("不写【1】这类编号引用"), 1)
        self.assertIsNone(habits.dedupe(self.root, "需求文档"), "nothing twice now")
        habits.undo(self.root, "需求文档", got["v"])
        self.assertEqual(len(habits.load(self.root, "需求文档")["sections"]["依据怎么标"]), 2, "撤销 puts it back as it was")
        md = (self.root / "state/specs/需求文档.md").read_text(encoding="utf-8")
        habits.owner_edit(self.root, "需求文档", md)
        self.assertEqual(len(habits.load(self.root, "需求文档")["sections"]["依据怎么标"]), 1, "an edit with a sentence twice keeps it once")

    def test_a_source_label_with_its_own_brackets_is_not_taken_into_the_sentence(self):
        self.assertEqual(habits.parse("## 依据怎么标\n- 不用编号引用（来自本人在 Cindy 里交代的（12-01）；《观己｜需求》）"), {"依据怎么标": ["不用编号引用"]})


class Wireframe(unittest.TestCase):
    def test_a_page_is_drawn_at_its_width_by_the_browser(self):
        from agent_matrix import wireframe
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            Path(next(a for a in argv if a.startswith("--screenshot=")).split("=", 1)[1]).write_bytes(b"png")

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "01-默认.html"
            src.write_text('<html><head></head><body style="width:390px">x</body></html>', encoding="utf-8")
            out = wireframe.render(src, run=run, chrome="/bin/chrome")
            self.assertEqual(out, src.with_suffix(".png").resolve())
            self.assertTrue(out.is_file())
            self.assertIn("--force-device-scale-factor=2", calls[0])
            self.assertTrue(any(a.startswith("--window-size=390,") for a in calls[0]), calls[0])

    def test_no_browser_says_so(self):
        from agent_matrix import wireframe
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.html"
            src.write_text("<p>x</p>", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                wireframe.render(src, run=lambda *a, **k: None, chrome="/bin/chrome")


if __name__ == "__main__":
    unittest.main()

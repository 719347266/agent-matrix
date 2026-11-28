"""v1 flow: owner reply commands, strict meeting tasks, complete deliverables, one-screen brief."""
from datetime import date, datetime
import json
from hashlib import sha256
from types import SimpleNamespace
import unittest
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from agent_matrix.brief_v1 import build, visible_text
from agent_matrix.meeting_review import Action, Review, kept_actions, summary_line, validate_review
from agent_matrix.models import Config, MatrixError
from agent_matrix.prework import Result
from agent_matrix.reply import Applier, parse

TZ = ZoneInfo("Asia/Shanghai")
TODAY = date(2026, 11, 16)  # Monday


class ParseTests(unittest.TestCase):
    def ops(self, text):
        return [(o.numbers, o.verb, o.arg) for o in parse(text, TODAY)[0]]

    def test_commands(self):
        self.assertEqual(self.ops("#15 过"), [([15], "approve", "")])
        self.assertEqual(self.ops("15 19 过"), [([15, 19], "approve", "")])
        self.assertEqual(self.ops("19 退 少了定价"), [([19], "reject", "少了定价")])
        self.assertEqual(self.ops("8 周五"), [([8], "reschedule", "2026-11-20")])
        self.assertEqual(self.ops("8 11-20"), [([8], "reschedule", "2026-11-20")])
        self.assertEqual(self.ops("8 改到下周三"), [([8], "reschedule", "2026-11-25")])
        self.assertEqual(self.ops("18 AI备"), [([18], "prep", "")])
        self.assertEqual(self.ops("12 给张三"), [([12], "delegate", "张三")])
        self.assertEqual(self.ops("20 + 数据在共享盘"), [([20], "material", "数据在共享盘")])
        self.assertEqual(self.ops("展开 12"), [([12], "expand", "")])

    def test_chat_is_not_a_command_and_unclear_asks_once(self):
        self.assertEqual(parse("今天开了三个会", TODAY), ([], []))
        self.assertEqual(parse("3月份的数据挺好的，我们下周再看看吧", TODAY), ([], []))
        ops, problems = parse("19 退", TODAY)
        self.assertEqual(ops, []); self.assertEqual(len(problems), 1)


class FakeGateway:
    def __init__(self, rows):
        self.data = {r["record_id"]: r for r in rows}
        self.writes = []

    def rows(self):
        return list(self.data.values())

    def update(self, before, patch, key, source):
        self.writes.append((before["record_id"], patch))
        self.data[before["record_id"]] = {**self.data[before["record_id"]], **patch}
        return {"verified_by_readback": True}

    def create(self, fields, key, source):
        rid = "rec_new"
        self.data[rid] = {"record_id": rid, "编号": 99, **fields}
        return {"record_id_list": [rid]}


def applier(rows):
    a = Applier.__new__(Applier)
    a.config = Config(owner_open_id="ou_me", owner_name="我")
    a.gateway, a.state, a.client = FakeGateway(rows), None, None
    a.source, a.ref, a.now = "test", "m1", datetime(2026, 11, 16, 16, 0, tzinfo=TZ)
    return a


def row(n, status, executor="AI", **extra):
    return {"record_id": f"rec{n}", "编号": n, "标题": f"事项{n}", "状态": [status], "执行方": [executor], **extra}


class ApplyTests(unittest.TestCase):
    def run_text(self, a, text):
        out = []
        for op in parse(text, TODAY)[0]:
            out += a.apply(op)
        return out

    def test_the_owner_edits_title_description_and_due_from_the_detail(self):
        a = applier([row(8, "未开始", "我", 截止日="2026-11-20 00:00"), row(9, "完成", "AI")])
        self.assertIn("标题改为「周五前发报价」", self.run_text(a, "8 改名：周五前发报价")[0])
        self.assertIn("说明已更新", self.run_text(a, "8 说明：先确认折扣再发")[0])
        self.assertIn("截止日已清除", self.run_text(a, "8 截止未定")[0])
        self.assertIn("本来就没有截止日", self.run_text(a, "8 截止未定")[0])
        got = a.gateway.data["rec8"]
        self.assertEqual((got["标题"], got["下一步动作"], got["截止日"]), ("周五前发报价", "先确认折扣再发", None))
        self.assertIn("标题改为", self.run_text(a, "9 改名 已完成的也能改名")[0], "a finished item can still be renamed")
        self.assertEqual(parse("8 改名：周五前发", TODAY)[0][0].verb, "rename", "a date in a new title is not a reschedule")

    def test_only_delivered_ai_work_can_pass_and_pass_unlocks_parent(self):
        parent = row(3, "卡住", "我", 卡点="等#24验收备稿")
        child = row(24, "待验收", 父事项=[{"id": "rec3"}], 交付物链接="https://x.feishu.cn/docx/abc")
        a = applier([parent, child, row(5, "未开始")])
        self.assertIn("还没交付", self.run_text(a, "5 过")[0])
        reply = self.run_text(a, "24 过")[0]
        self.assertIn("完成 ✓", reply); self.assertIn("#3 可以开始了", reply)
        self.assertEqual(a.gateway.data["rec3"]["状态"], ["未开始"])
        self.assertIsNone(a.gateway.data["rec3"]["卡点"])

    def test_reject_keeps_comment_and_reopens(self):
        a = applier([row(19, "待验收")])
        self.run_text(a, "19 退 少了定价")
        r = a.gateway.data["rec19"]
        self.assertEqual((r["状态"], r["验收结果"]), (["进行中"], ["退回"]))
        self.assertIn("少了定价", r["退回意见"])

    def test_later_date_counts_a_deferral_with_history(self):
        a = applier([row(8, "未开始", "我", 截止日="2026-11-16T00:00:00.000+08:00")])
        reply = self.run_text(a, "8 周五")[0]
        r = a.gateway.data["rec8"]
        self.assertEqual(r["顺延次数"], 1); self.assertIn("11-20", r["顺延历史"]); self.assertIn("顺延1次", reply)

    def test_unknown_number_is_reported_not_guessed(self):
        a = applier([row(1, "未开始")])
        self.assertIn("找不到", self.run_text(a, "77 过")[0])
        self.assertEqual(a.gateway.writes, [])

    def test_owner_blocks_an_item_by_hand_and_resumes_it(self):
        self.assertEqual(parse("12 卡住 等客服在 Jira 回复", TODAY)[0][0].verb, "block")
        self.assertEqual(parse("12 挂起", TODAY)[0][0].verb, "block")
        a = applier([row(12, "未开始", "我")])
        self.assertIn("卡住", self.run_text(a, "12 卡住 等客服在 Jira 回复")[0])
        r = a.gateway.data["rec12"]
        self.assertEqual((r["状态"], r["卡点"]), (["卡住"], "等客服在 Jira 回复"))
        self.assertIn("不卡了", self.run_text(a, "12 继续")[0])
        r = a.gateway.data["rec12"]
        self.assertEqual((r["状态"], r["卡点"]), (["未开始"], None))
        self.assertIn("已经是完成", self.run_text(applier([row(5, "完成", "我")]), "5 卡住")[0])
        a = applier([row(49, "待验收", "AI")])               # an AI's delivered item, parked while support answers
        self.run_text(a, "49 卡住 等客服回复")
        self.assertEqual((a.gateway.data["rec49"]["状态"], a.gateway.data["rec49"]["进度"]), (["卡住"], "本人挂起"))
        self.assertIn("回到待确认", self.run_text(a, "49 继续")[0])

    def test_prep_means_xiaobo_watches_the_owners_own_work_not_a_new_item(self):
        a = applier([row(18, "卡住", "我", 卡点="等#99备材料")])
        reply = self.run_text(a, "18 AI备")[0]
        self.assertIn("小清去看这件事做到哪了", reply)
        self.assertNotIn("rec_new", a.gateway.data, "no 备材料 item any more")
        self.assertEqual(a.gateway.data["rec18"]["状态"], ["进行中"], "no longer waiting on an old 备材料")
        self.assertEqual(a.gateway.data["rec18"]["进度"], "小清在看进度")


class MeetingTaskTests(unittest.TestCase):
    transcript = "00:10 我：如果你看了没问题，我这边就让大伟去做进去了。\n00:20 杨：我再看看吧。"

    def review(self, **changes):
        action = dict(title="安排大伟做数据看板", text="安排", quote="我这边就让大伟去做进去了", timestamp="00:10",
                      reference=self.transcript.splitlines()[0], owner_name="我", direction="mine",
                      commitment_phrase="我这边就让大伟去做", confidence=0.6)
        action.update(changes)
        return Review(meeting_id="1" * 19, transcript_sha256=sha256(self.transcript.encode()).hexdigest(),
                      actions=[Action(**action)])

    def test_low_confidence_or_missing_commitment_is_not_a_task(self):
        meta = {"meeting_id": "1" * 19, "start_time": "2026-11-16 14:32", "topic": "数据看板沟通"}
        review = self.review()
        validate_review(review, self.transcript, meta)
        self.assertEqual(kept_actions(review), [])
        self.assertIsNone(summary_line(review, Config(owner_name="我", owner_open_id="ou_me"), meta))
        with self.assertRaises(MatrixError):
            validate_review(self.review(commitment_phrase="我来负责"), self.transcript, meta)


class DeliverableTests(unittest.TestCase):
    def test_half_finished_result_is_rejected(self):
        base = {"record_id": "rec1", "input_version": "a" * 64, "kind": "internal_result", "template": "周报",
                "summary": "汇总本周 12 件", "artifact_path": "x.xml", "artifact_sha256": "b" * 64,
                "checks": ["本周完成：表格"], "source_refs": ["事项表"]}
        Result(**base)
        with self.assertRaises(ValidationError):
            Result(**base, limitations=["缺下周计划"])
        with self.assertRaises(ValidationError):
            Result(**{**base, "summary": "长" * 41})


class BriefTests(unittest.TestCase):
    def test_one_screen_even_with_many_items(self):
        rows = []
        for n in range(1, 41):
            status, executor = [("未开始", "我"), ("待验收", "AI"), ("待确认", "我"), ("进行中", "AI")][n % 4]
            rows.append(row(n, status, executor, 进度="1/2 在做", 截止日="2026-11-17T00:00:00.000+08:00",
                            交付物链接="https://x.feishu.cn/docx/d%d" % n))
        config = Config(owner_open_id="ou_me", base_url="https://x.feishu.cn/base/b")
        out = build(config, rows, [], date(2026, 11, 17), "morning")
        self.assertLessEqual(out["line_count"], 15)
        self.assertLessEqual(len(visible_text(out["text"])), 400)
        self.assertNotIn("https://", visible_text(out["text"]))
        self.assertIn("其余", out["text"])

    def test_card_is_a_read_only_report(self):
        """Feishu only carries the report: no buttons, no "reply N 过"; documents stay plain links."""
        from agent_matrix.brief_v1 import build_card
        rows = [row(3, "卡住", "我", 卡点="等#26验收备稿", 截止日="2026-11-16T00:00:00.000+08:00"),
                row(26, "待验收", 交付物链接="https://x.feishu.cn/docx/a", 预做结果摘要="核对清单已整理。另有说明"),
                row(24, "待确认", "我"), row(30, "未开始", "我", 能否AI预做=True), row(31, "卡住", "AI", 卡点="缺收入导出")]
        rolls = [{"number": 30, "from": "2026-11-16", "to": "2026-11-17", "count": 2}]
        c = build_card(Config(base_url="https://x.feishu.cn/base/b"), rows, [], date(2026, 11, 17), "evening", rolls=rolls)
        self.assertEqual(c["schema"], "2.0")
        flat = json.dumps(c, ensure_ascii=False)
        for word in ['"button"', '"callback"', "回「", "回复"]:
            self.assertNotIn(word, flat)
        self.assertIn("等你先看 AI 备好的 #26", flat)
        self.assertIn("还没定什么时候做完", flat)
        self.assertIn("AI 可以先帮你备材料", flat)
        self.assertIn("第 2 次顺延，该改计划了", flat)
        self.assertIn("核对清单已整理</font> · [打开文档](https://x.feishu.cn/docx/a)", flat); self.assertNotIn("另有说明", flat)
        footer = c["body"]["elements"][-1]
        self.assertEqual(footer["element_id"], "footer")
        self.assertIn("小清", footer["content"]); self.assertIn("[看板](https://x.feishu.cn/base/b)", footer["content"])
        self.assertLessEqual(len([b for b in c["body"]["elements"] if b["tag"] == "interactive_container"]), 5)

    def test_text_brief_has_no_reply_instructions(self):
        rows = [row(26, "待验收", "AI", 交付物链接="https://x.feishu.cn/docx/a"), row(24, "待确认", "我")]
        out = build(Config(owner_open_id="ou_me", base_url="https://x.feishu.cn/base/b"), rows, [], date(2026, 11, 17), "morning")
        self.assertNotIn("回复", out["text"])
        self.assertTrue(out["text"].endswith("[看板](https://x.feishu.cn/base/b)"))

    def test_empty_day_is_one_line(self):
        out = build(Config(), [], [], date(2026, 11, 17), "morning")
        self.assertEqual(out["line_count"], 1)


if __name__ == "__main__":
    unittest.main()


class PrepAndWeeklyTests(unittest.TestCase):
    def test_prep_links_items_by_topic_and_skips_empty_meetings(self):
        from agent_matrix.agents.meeting_prep import _keywords, _related, build
        keys = _keywords("2.2需求确认")
        self.assertTrue(_related("整理2.2多主题皮肤需求稿", keys))
        self.assertFalse(_related("整理投放测试策略", keys))
        self.assertTrue(_related("准备新人例会复盘材料", _keywords("XX团队-新人运营复盘会")))
        queue = SimpleNamespace(list=lambda: [])
        event = {"event_id": "e1", "summary": "2.2需求确认", "start_time": {"datetime": "2026-11-18T09:45:00+08:00"}}
        now = datetime(2026, 11, 18, 9, 15, tzinfo=TZ)
        rows = [row(13, "待验收", 标题="整理2.2多主题皮肤需求稿", 交付物链接="https://x.feishu.cn/docx/a")]
        card = build(Config(owner_name="我"), rows, event, queue, "/tmp", now)
        self.assertIn("30 分钟后开始", json.dumps(card, ensure_ascii=False))
        self.assertIsNone(build(Config(), [row(6, "未开始", 标题="整理投放测试策略")], event, queue, "/tmp", now))

    def test_prep_is_read_only_with_plain_links(self):
        from agent_matrix import inbox
        from agent_matrix.agents.meeting_prep import build
        queue = SimpleNamespace(list=lambda: [])
        event = {"event_id": "e1", "summary": "2.2需求确认", "start_time": {"datetime": "2026-11-18T09:45:00+08:00"},
                 "vchat": {"meeting_url": "https://vc.feishu.cn/j/1"}}
        rows = [row(13, "待验收", 标题="整理2.2多主题皮肤需求稿", 交付物链接="https://x.feishu.cn/docx/a"),
                row(14, "待确认", "我", 标题="2.2需求的验收标准")]
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            card = build(Config(owner_name="我"), rows, event, queue, root, datetime(2026, 11, 18, 9, 15, tzinfo=TZ))
        flat = json.dumps(card, ensure_ascii=False)
        for word in ['"button"', '"callback"', "回「"]:
            self.assertNotIn(word, flat)
        self.assertIn("[进入会议](https://vc.feishu.cn/j/1)", flat)
        # The 小清 inbox copy keeps every line, the document link and the join link; not the Feishu-only footer.
        title, blocks, refs = inbox.from_card(card)
        self.assertEqual((title, refs), ("09:45 2.2需求确认", [13, 14]))
        rows_ = blocks[1]["rows"]
        self.assertEqual([(r["head"], r["url"]) for r in rows_],
                         [("#13 整理2.2多主题皮肤需求稿", "https://x.feishu.cn/docx/a"), ("#14 2.2需求的验收标准", None)])
        self.assertEqual(rows_[1]["hint"], "还没定什么时候做完")
        self.assertEqual(blocks[-1], {"type": "text", "text": "[进入会议](https://vc.feishu.cn/j/1)"})
        self.assertNotIn("逐字稿", json.dumps(blocks, ensure_ascii=False))

    def test_weekly_reasons_are_recorded_facts_and_send_once_on_friday(self):
        from agent_matrix.agents.weekly_review import why, due
        self.assertEqual(why(row(1, "未开始", "我", 顺延历史='{"source":"evening"}')), "到期没做完，自动顺延")
        self.assertEqual(why(row(2, "未开始", "我", 顺延历史='{"source":"owner"}')), "你主动改了日期")
        self.assertEqual(why(row(3, "卡住", "我", 卡点="等#26验收备稿")), "等你先看 AI 的 #26")
        self.assertEqual(why(row(4, "未开始", "别人")), "等对方交付")
        state = SimpleNamespace(operation=lambda key: None)
        self.assertIsNone(due(datetime(2026, 11, 20, 16, 59, tzinfo=TZ), state))
        self.assertEqual(due(datetime(2026, 11, 20, 17, 1, tzinfo=TZ), state), "weekly:2026-W47")
        self.assertIsNone(due(datetime(2026, 11, 19, 17, 1, tzinfo=TZ), state))


class CompleteDeliverableTests(unittest.TestCase):
    def run_text(self, a, text):
        out = []
        for op in parse(text, TODAY)[0]:
            out += a.apply(op)
        return out

    def test_completion_settles_the_deliverable(self):
        from unittest.mock import patch
        rows = [row(1, "未开始", "我", 标题="跟进会员设计稿交接"),
                row(2, "未开始", "我", 标题="撰写数据看板需求文档"),
                row(3, "未开始", "我", 标题="年度运营计划方案"),
                row(4, "进行中", "我", 标题="整理周报", 交付物链接="https://x.feishu.cn/docx/w")]
        a = applier(rows)
        found = {"title": "数据看板需求文档 v1", "url": "https://x.feishu.cn/docx/tag"}
        with patch("agent_matrix.reply.find_deliverable", side_effect=lambda c, cfg, title, now: found if "看板" in title else None):
            self.assertIn("行动项", self.run_text(a, "1 完成")[0])
            self.assertIn("《数据看板需求文档 v1》", self.run_text(a, "2 完成")[0])
            self.assertIn("没找到", self.run_text(a, "3 完成")[0])
            self.assertIn("交付物已在", self.run_text(a, "4 完成")[0])
        d = a.gateway.data
        self.assertEqual([d[f"rec{i}"]["交付情况"] for i in (1, 2, 3, 4)], [["无交付"], ["有交付"], ["待补交付"], ["有交付"]])
        self.assertEqual(d["rec2"]["交付物链接"], "https://x.feishu.cn/docx/tag")
        # the missing one is fixed by a link, or declared to have no file
        self.assertIn("交付物已挂上", self.run_text(a, "3 + https://x.feishu.cn/docx/plan")[0])
        self.assertEqual((d["rec3"]["交付情况"], d["rec3"]["交付物链接"]), (["有交付"], "https://x.feishu.cn/docx/plan"))
        a2 = applier([row(5, "未开始", "我", 标题="写方案")])
        self.assertIn("无交付", self.run_text(a2, "5 完成 无交付")[0])
        self.assertEqual(a2.gateway.data["rec5"]["状态"], ["完成"])

    def test_document_match_needs_the_owner_and_a_clear_title(self):
        from agent_matrix.reply import find_deliverable
        now = datetime(2026, 11, 17, 12, 0, tzinfo=TZ)
        def result(title, owner="ou_me", when="2026-11-17T10:00:00+08:00"):
            return {"title_highlighted": title, "result_meta": {"owner_id": owner, "edit_user_id": owner, "update_time_iso": when,
                                                                "url": "https://x.feishu.cn/docx/" + str(abs(hash(title)))}}
        client = SimpleNamespace(_exec=lambda argv: {"results": [
            result("<h>数据看板</h>需求文档"), result("别人的数据看板需求文档", owner="ou_x"),
            result("数据看板需求文档（旧）", when="2026-09-01T10:00:00+08:00")]})
        config = Config(owner_open_id="ou_me")
        self.assertEqual(find_deliverable(client, config, "撰写数据看板需求文档", now)["title"], "数据看板需求文档")
        self.assertIsNone(find_deliverable(client, config, "广告投放复盘", now))


class NotebookTests(unittest.TestCase):
    """Each AI item keeps one notebook so the next session continues instead of starting over."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        from pathlib import Path
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_notes_append_and_read_last_lines(self):
        from agent_matrix.prework import add_note, read_notes
        self.assertEqual(read_notes(self.root, "rec1"), "")
        add_note(self.root, "rec1", "拉完今天数据")
        add_note(self.root, "rec1", "卡住：缺 归因\n数据")
        self.assertIn("卡住：缺 归因 数据", read_notes(self.root, "rec1", last=1))
        self.assertNotIn("拉完", read_notes(self.root, "rec1", last=1))
        with self.assertRaises(MatrixError):
            add_note(self.root, "../etc", "x")

    def test_owner_reply_lands_in_the_notebook_and_expand_shows_it(self):
        from agent_matrix.prework import read_notes
        a = applier([row(19, "待验收")])
        a.client = SimpleNamespace(root=self.root)
        ApplyTests.run_text(self, a, "19 退 少了定价")
        self.assertIn("本人退回：少了定价", read_notes(self.root, "rec19"))
        self.assertIn("最近进展", ApplyTests.run_text(self, a, "展开 19")[0])

    def test_previous_draft_is_handed_to_the_next_version(self):
        from agent_matrix.prework import _previous_draft, key_for
        from agent_matrix.state import State
        from contextlib import closing
        with closing(State(self.root / "state.db")) as state:
            old, new = "a" * 64, "b" * 64
            state.set(key_for("rec1", old) + ":draft", {"draft_path": "state/prework/old.xml"})
            self.assertEqual(_previous_draft(state, "rec1", new), "state/prework/old.xml")
            self.assertIsNone(_previous_draft(state, "rec1", old))
            self.assertIsNone(_previous_draft(state, "rec2", new))

    def test_progress_goes_to_the_table_and_the_notebook(self):
        from unittest.mock import patch
        from agent_matrix.prework import read_notes, report_progress
        fake = FakeGateway([row(44, "进行中")])
        client = SimpleNamespace(root=self.root)
        with patch("agent_matrix.workflow.Gateway", lambda c, s: fake):
            out = report_progress(None, client, None, "rec44", "2/4 已拉完今天全部渠道的数据")
        self.assertEqual(fake.data["rec44"]["进度"], out["progress"])
        self.assertLessEqual(len(out["progress"]), 15)
        self.assertIn("进度：2/4", read_notes(self.root, "rec44"))
        with patch("agent_matrix.workflow.Gateway", lambda c, s: fake), self.assertRaises(MatrixError):
            report_progress(None, client, None, "rec404", "x")

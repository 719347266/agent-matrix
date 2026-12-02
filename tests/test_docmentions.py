"""文档里 @ 我: a to-do the minutes assign to the owner, or a line that @s them, is found; the same as an open item goes into
that item's conversation; anything else waits in 「可能漏掉的事」 for the owner; done ones and attendee lists are left alone."""
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from agent_matrix import docmentions, intake_suggestions, thread
from agent_matrix.models import Config
from agent_matrix.state import State

ME, OTHER = "ou_me", "ou_li"
MINUTES = f"""# 智能纪要：AI项目例会 2026年12月2日
<blockquote><p>参会人：<cite type="user" user-id="{OTHER}" user-name="李瑞轩"></cite><cite type="user" user-id="{ME}" user-name="麦鹏辉"></cite></p></blockquote>
- 验收与提审安排：小麦今日上午完成验收。
- [ ] 验收2.2版本：完成2.2版本相关功能的验收工作，将表中对应状态修改为待验收（来自杨奕菲） <cite type="user" user-id="{ME}" user-name="麦鹏辉"></cite>
- [ ] 发布实习生招聘：制作实习生招聘海报，通过内部矩阵号发布招聘信息（来自田沐） <cite type="user" user-id="{ME}" user-name="麦鹏辉"></cite>
- [ ] 研讨旅程功能方案：共同研讨旅程功能后续的处理方案 <cite type="user" user-id="{OTHER}" user-name="李瑞轩"></cite><cite type="user" user-id="{ME}" user-name="麦鹏辉"></cite>
- [ ] 配置运营日报：调整运营日报自动推送配置（来自田沐） <cite type="user" user-id="{ME}" user-name="麦鹏辉"></cite>
- [x] 已经做完的事：不用再提（来自田沐） <cite type="user" user-id="{ME}" user-name="麦鹏辉"></cite>
- [ ] 别人的事：和我无关 <cite type="user" user-id="{OTHER}" user-name="李瑞轩"></cite>
"""


class Client:
    def __init__(self, root):
        self.root = root
        self.calls = []

    def _exec(self, argv):
        self.calls.append(argv)
        if argv[:2] == ["im", "+chat-list"]:
            return {"chats": [{"chat_id": "oc_notes", "name": "智能纪要助手", "p2p_target_type": "bot"},
                              {"chat_id": "oc_boss", "name": "田沐", "p2p_target_type": "user"}]}
        if argv[:2] == ["im", "+chat-messages-list"]:
            return {"messages": [{"create_time": "2026-12-01 10:01", "content": "https://x.feishu.cn/docx/GONEDOCxxxxxxxxxxxxxxxxxxxx?from=vc"},
                                 {"create_time": "2026-12-02 11:29",
                                  "content": "https://x.feishu.cn/docx/JhxxdJLO6ooTvkxvbFxcGavMnMb?from=vc_assistant_notice#doxcn1"}]}
        if argv[:2] == ["docs", "+fetch"]:
            if "GONEDOCxxxxxxxxxxxxxxxxxxxx" in argv:
                raise RuntimeError("飞书调用失败（3380002）")
            return {"document": {"content": MINUTES}}
        if argv[:2] == ["drive", "+inspect"]:
            return {"title": "智能纪要：AI项目例会 2026年12月2日"}
        raise AssertionError(argv)


class DocMentions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()
        self.state = State(self.root / "state/state.db")

    def tearDown(self):
        self.state.close()
        self.tmp.cleanup()

    def test_the_lines_that_cite_the_owner_are_found_with_who_asked(self):
        lines = docmentions.owner_lines(MINUTES, ME)
        self.assertEqual([(x["title"], x["by"], x["todo"], x["done"], x["shared"]) for x in lines], [
            ("参会人", "", False, False, True),   # the attendee list
            ("验收2.2版本", "杨奕菲", True, False, False), ("发布实习生招聘", "田沐", True, False, False),
            ("研讨旅程功能方案", "", True, False, True), ("配置运营日报", "田沐", True, False, False), ("已经做完的事", "田沐", True, True, False)])
        self.assertEqual([x["lead"] for x in lines if x["todo"]], [True, True, False, True, True], "李瑞轩 is named first: theirs to lead")
        self.assertEqual(lines[1]["text"], "完成2.2版本相关功能的验收工作，将表中对应状态修改为待验收")

    def test_the_same_thing_goes_into_its_item_the_rest_waits_for_the_owner(self):
        rows = [{"record_id": "rec178", "编号": 178, "标题": "发布线下实习生招聘", "状态": ["进行中"]},
                {"record_id": "rec179", "编号": 179, "标题": "验收 2.2 弹窗", "状态": ["待确认"]}]
        mentions = [{**x, "doc": "智能纪要：AI项目例会 2026年12月2日", "url": "https://x/docx/J", "at": "2026-12-02 11:29",
                     "via": "智能纪要助手", "meeting": "AI项目例会"} for x in docmentions.owner_lines(MINUTES, ME)]
        said = docmentions.route(self.root, self.state, rows, mentions)
        self.assertEqual(said["merged"], [(178, "发布实习生招聘")])
        note = thread.history(self.root, ["rec178"])["rec178"]["messages"][-1]
        self.assertEqual((note["from"], note["kind"]), ("system", "say"))
        self.assertIn("文档「智能纪要：AI项目例会 2026年12月2日」（智能纪要助手 2026-12-02 11:29）里 @ 了你（田沐 提的）", note["text"])
        self.assertIn("制作实习生招聘海报", note["text"])
        self.assertEqual(said["offered"], ["「AI项目例会」里分给你的 3 件事（可能已有 #179）"], "one meeting, one entry; not made into items")
        waiting = intake_suggestions.pending(self.root)
        self.assertEqual(len(waiting), 1)
        self.assertIn("#179 可能已经是其中的事", waiting[0]["source"], "not sure it is the same: said, and left to the owner")
        fields = self.state.db.execute("SELECT fields FROM intake_suggestions").fetchone()[0]
        self.assertIn("1. 验收2.2版本：完成2.2版本相关功能的验收工作", fields)
        self.assertIn("可能就是 #179「验收 2.2 弹窗」", fields)
        self.assertIn("2. 研讨旅程功能方案：共同研讨旅程功能后续的处理方案（李瑞轩牵头，你也在）", fields,
                      "a to-do shared with someone who leads it: offered too, saying who leads")
        self.assertIn("3. 配置运营日报：调整运营日报自动推送配置（田沐 提）", fields)
        self.assertTrue("杨奕菲" in (waiting[0]["quote"] or ""), "who asked, in the words kept with it")
        self.assertEqual(said["skipped"], 2, "the attendee list and the one already done")
        again = docmentions.route(self.root, self.state, rows, mentions)
        self.assertEqual(len(intake_suggestions.pending(self.root)), 1, "offered once")
        self.assertEqual(again["offered"], [])
        twin = [{**mentions[1], "title": "验收2.2版本相关内容", "url": "https://x/docx/I"}]   # the same meeting's other minutes
        self.assertEqual(docmentions.route(self.root, self.state, rows, twin)["offered"], [], "the same to-do from the other minutes: once")
        self.assertEqual(len(thread.history(self.root, ["rec178"])["rec178"]["messages"]), 1, "said once")

    def test_two_minutes_of_one_meeting_read_together_are_one_entry(self):
        base = {"doc": "智能纪要：AI项目例会 2026年12月2日", "url": "https://x/docx/J", "at": "2026-12-02 11:29", "via": "智能纪要助手",
                "meeting": "AI项目例会", "todo": True, "done": False, "shared": False, "lead": True, "by": "田沐", "line": "…"}
        other = {**base, "doc": "智能纪要：项目版本迭代与运营工作讨论 2026年12月2日", "url": "https://x/docx/I", "meeting": "项目版本迭代与运营工作讨论"}
        attendees = {**base, "todo": False, "shared": True, "title": "参会人", "text": "参会人"}
        mentions = [{**other, "title": "整理复盘文档", "text": "会后整理"}, {**other, "title": "验收2.2版本相关内容", "text": "上午完成验收"},
                    attendees, {**base, "title": "验收2.2版本", "text": "完成验收"}, {**base, "title": "优化AI生成UI", "text": "符合 VI"}]
        said = docmentions.route(self.root, self.state, [], mentions)
        self.assertEqual(said["offered"], ["「AI项目例会」里分给你的 3 件事"],
                         "one meeting, named as in its formal minutes; a to-do before the shared one joins it too")
        self.assertIn("和「智能纪要：项目版本迭代与运营工作讨论 2026年12月2日」是同一场会", intake_suggestions.pending(self.root)[0]["source"])

    def test_what_the_meeting_already_made_an_item_of_the_same_day_is_said_there(self):
        rows = [{"record_id": "recNEW", "编号": 182, "标题": "尝试AI批量生成运营内容", "状态": ["待确认"], "创建时间": "2026-12-02T14:05:00+08:00"},
                {"record_id": "recOLD", "编号": 56, "标题": "修改资产解锁调优需求文档", "状态": ["待确认"], "创建时间": "2026-11-20T10:00:00+08:00"}]
        x = {"doc": "智能纪要：项目版本迭代与运营工作讨论 2026年12月2日", "url": "https://x/docx/I", "at": "2026-12-02 11:29",
             "via": "智能纪要助手", "meeting": "项目版本迭代与运营工作讨论", "todo": True, "done": False, "shared": False, "lead": True,
             "by": "李瑞轩", "line": "…", "title": "AI批量生成内容补量", "text": "基于过往高流量的实习生发帖内容，尝试用AI批量生成内容"}
        said = docmentions.route(self.root, self.state, rows, [x, {**x, "title": "补充需求文档", "text": "补充联网搜索的说明"}])
        self.assertEqual(said["merged"], [(182, "AI批量生成内容补量")], "made that day from the meeting and reads the same: one thing")
        self.assertEqual([t.split("（")[0] for t in said["offered"]], ["补充需求文档"], "alike only in words, an older item: still offered, not merged")

    def test_alike_to_dos_of_different_meetings_are_both_given(self):
        one = {"doc": "智能纪要：测试质量体系相关工作讨论 2026年12月1日", "url": "https://x/docx/T", "at": "2026-12-01 10:01",
               "via": "智能纪要助手", "meeting": "测试质量体系相关工作讨论", "todo": True, "done": False, "shared": False, "lead": True,
               "by": "杨奕菲", "line": "…", "title": "输出小组件需求", "text": "今日输出"}
        two = {**one, "doc": "智能纪要：2.4需求对其 2026年12月1日", "url": "https://x/docx/S", "at": "2026-12-01 11:52",
               "meeting": "2.4需求对其", "title": "筛选优先落地小组件", "text": "从 14 个里筛出两个"}
        said = docmentions.route(self.root, self.state, [], [one, two])
        self.assertEqual(len(said["offered"]), 2, "only 小组件 in common, an hour apart: two meetings, two things")

    def test_feishu_reads_the_documents_the_minutes_assistant_points_to_once(self):
        client = Client(self.root)
        config = Config(owner_open_id=ME, base_url="https://x.feishu.cn")
        now = datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        got = docmentions.feishu(config, client, self.state, now)
        self.assertEqual({x["meeting"] for x in got}, {"AI项目例会"}, "a document that cannot be opened does not stop the others")
        self.assertEqual(self.state.get("docmentions:unreadable")[0]["doc"], "GONEDOCxxxxxxxxxxxxxxxxxxxx")
        self.assertEqual(got[0]["doc"], "智能纪要：AI项目例会 2026年12月2日", "its name, not its first heading")
        self.assertEqual(got[1]["url"], "https://x.feishu.cn/docx/JhxxdJLO6ooTvkxvbFxcGavMnMb")
        self.assertFalse(any(c[:2] == ["im", "+chat-messages-list"] and "oc_boss" in c for c in client.calls), "only the assistants' chats")
        fetches = sum(1 for c in client.calls if c[:2] == ["docs", "+fetch"])
        self.assertEqual(docmentions.feishu(config, client, self.state, now), [], "a document already read is not read again")
        self.assertEqual(sum(1 for c in client.calls if c[:2] == ["docs", "+fetch"]), fetches)


if __name__ == "__main__":
    unittest.main()

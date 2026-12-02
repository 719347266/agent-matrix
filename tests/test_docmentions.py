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

    def mentions(self, url="https://x/docx/J", doc="智能纪要：AI项目例会 2026年12月2日", meeting="AI项目例会", at="2026-12-02 11:29"):
        return [{**x, "doc": doc, "url": url, "at": at, "via": "智能纪要助手", "meeting": meeting} for x in docmentions.owner_lines(MINUTES, ME)]

    def test_what_waits_for_the_ai_is_the_open_to_dos_once(self):
        self.assertEqual(docmentions.collect(self.state, self.mentions()), 4, "the attendee list and the done one are not collected")
        self.assertEqual(docmentions.collect(self.state, self.mentions()), 4, "the same document read again: not twice")
        groups, todos = docmentions.prepare(self.state)
        self.assertEqual([g["meeting"] for g in groups], ["AI项目例会"])
        self.assertEqual([t["title"] for t in groups[0]["todos"]], ["验收2.2版本", "发布实习生招聘", "研讨旅程功能方案", "配置运营日报"])
        shared = groups[0]["todos"][2]
        self.assertEqual((shared["with"], shared["lead"]), (["李瑞轩"], False), "a shared to-do goes to the AI too, saying who leads")
        twin = self.mentions(url="https://x/docx/I", doc="智能纪要：项目版本迭代与运营工作讨论 2026年12月2日", meeting="项目版本迭代与运营工作讨论")
        docmentions.collect(self.state, twin)
        groups, todos = docmentions.prepare(self.state)
        self.assertEqual(len(groups), 1, "two minutes of one meeting, sent together, naming the same people: one group")
        self.assertEqual(len(groups[0]["docs"]), 2)
        self.assertEqual(len(todos), 8)

    def test_the_ai_answer_is_checked_for_facts_only(self):
        docmentions.collect(self.state, self.mentions())
        _, todos = docmentions.prepare(self.state)
        items = docmentions.items_for_ai([{"编号": 178, "标题": "线下实习生招聘", "状态": ["待确认"]},
                                          {"编号": 90, "标题": "已取消的事", "状态": ["取消"]},
                                          {"编号": 12, "标题": "很久前做完的", "状态": ["完成"], "完成时间": "2026-10-01"}],
                                         datetime(2026, 12, 2, tzinfo=ZoneInfo("Asia/Shanghai")))
        self.assertEqual([i["n"] for i in items], [178], "cancelled and long-done items are not shown to the AI")
        ok = {"contained": [{"todo": "t2", "n": 178, "new_info": None}],
              "suggest": [{"title": "验收 2.2 版本", "todos": ["t1"], "near": None}, {"title": "旅程和日报", "todos": ["t3", "t4"], "near": 178}]}
        self.assertEqual(docmentions.check(ok, list(todos), items), "")
        self.assertIn("没有去处：t4", docmentions.check({**ok, "suggest": ok["suggest"][:1] + [{"title": "旅程", "todos": ["t3"], "near": None}]}, list(todos), items))
        self.assertIn("出现了不止一次：t2", docmentions.check({**ok, "contained": ok["contained"] * 2}, list(todos), items))
        self.assertIn("#90 不在 items.json", docmentions.check({**ok, "contained": [{"todo": "t2", "n": 90}]}, list(todos), items))
        self.assertIn("near #91", docmentions.check({**ok, "suggest": [{"title": "x", "todos": ["t1", "t3", "t4"], "near": 91}]}, list(todos), items))

    def test_what_an_item_holds_is_said_there_the_rest_is_offered_by_line_of_work(self):
        rows = [{"record_id": "rec178", "编号": 178, "标题": "线下实习生招聘", "状态": ["待确认"]}]
        docmentions.collect(self.state, self.mentions())
        _, todos = docmentions.prepare(self.state)
        verdict = {"contained": [{"todo": "t2", "n": 178, "new_info": "要在所有矩阵号上发"}],
                   "suggest": [{"title": "验收 2.2 版本", "todos": ["t1"], "near": None},
                               {"title": "旅程方案和运营日报", "todos": ["t3", "t4"], "near": 178}]}
        said = docmentions.publish(self.root, self.state, verdict, todos, rows)
        self.assertEqual(said["merged"], [(178, "发布实习生招聘")])
        note = thread.history(self.root, ["rec178"])["rec178"]["messages"][-1]
        self.assertEqual((note["from"], note["kind"]), ("system", "say"))
        self.assertIn("里 @ 了你（田沐 提的）：发布实习生招聘", note["text"])
        self.assertIn("新的信息：要在所有矩阵号上发", note["text"], "what the minutes add is said in the item's conversation")
        self.assertEqual(said["offered"], ["验收 2.2 版本", "旅程方案和运营日报（可能接着 #178）"])
        waiting = {x["title"]: x for x in intake_suggestions.pending(self.root)}
        self.assertIn("可能接着 #178「线下实习生招聘」", waiting["旅程方案和运营日报"]["source"])
        fields = self.state.db.execute("SELECT fields FROM intake_suggestions WHERE fields LIKE '%旅程方案和运营日报%'").fetchone()[0]
        self.assertIn("研讨旅程功能方案：共同研讨旅程功能后续的处理方案（李瑞轩牵头，你也在）", fields)
        self.assertEqual(self.state.get("docmentions:pending"), [], "read: nothing waits any more")
        self.assertEqual(docmentions.collect(self.state, self.mentions()), 0, "and the same document read again brings nothing back")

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

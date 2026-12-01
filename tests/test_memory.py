"""记忆层: moments from meetings, waiting items that come back, recall, and the owner's rules."""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix.meeting_review import Action, Grounded, Review, Waiting, repair_review, validate_review

T1 = ("00:10 老周：投流方案先保留，等周五的数据出来再定。\n"
      "00:20 老周：数据看板就按现在这版定了。\n00:30 小王：我来写投放复盘。")
T2 = "00:05 王总：投流方案上周说等数据，现在数据出来了，投流方案怎么定？"


def review(mid, text, **parts):
    return Review(meeting_id=mid, transcript_sha256=sha256(text.encode()).hexdigest(), **parts)


def line(text, n):
    return text.splitlines()[n]


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.first = review("m1", T1,
                            waiting=[Waiting(text="投流方案先保留", quote="投流方案先保留，等周五的数据出来再定", timestamp="00:10",
                                             reference=line(T1, 0), wait_for="周五的投放数据", due_date="2026-11-20", due_phrase="周五")],
                            decisions=[Grounded(text="数据看板按现在这版定了", quote="数据看板就按现在这版定了", timestamp="00:20",
                                                reference=line(T1, 1))],
                            actions=[Action(title="写投放复盘", text="写复盘", quote="我来写投放复盘", timestamp="00:30",
                                            reference=line(T1, 2), owner_name="小王", commitment_phrase="我来写", confidence=0.9)])

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_meeting_leaves_what_was_decided_and_what_waits(self):
        from agent_matrix import memory
        new = memory.record_meeting(self.root, self.first, {"meeting_id": "m1", "topic": "AI项目例会", "start_time": "2026-11-17 09:16"})
        self.assertEqual(sorted(m["kind"] for m in new), ["action", "decision", "waiting"])
        self.assertEqual(memory.record_meeting(self.root, self.first, {"meeting_id": "m1"}), [])   # stored once
        lines = memory.recall_lines(self.root, "投流方案怎么定")
        self.assertIn("等条件再定", lines[0])
        self.assertIn("周五的投放数据", lines[0])

    def test_a_waiting_item_comes_back_on_its_day_once(self):
        from agent_matrix import inbox, memory
        memory.record_meeting(self.root, self.first, {"meeting_id": "m1", "topic": "AI项目例会", "start_time": "2026-11-17 09:16"})
        self.assertEqual(memory.waiting_due(self.root, date(2026, 11, 19)), [])
        self.assertEqual(len(memory.waiting_due(self.root, date(2026, 11, 20))), 1)
        self.assertEqual(memory.waiting_due(self.root, date(2026, 11, 21)), [])          # told once
        msg = inbox.messages(self.root)[0]
        self.assertEqual(msg["kind"], "pending")
        self.assertIn("周五的投放数据", msg["title"] + json.dumps(msg["blocks"], ensure_ascii=False))

    def test_the_same_topic_in_a_new_meeting_brings_back_what_it_waited_for(self):
        from agent_matrix import inbox, memory
        memory.record_meeting(self.root, self.first, {"meeting_id": "m1", "topic": "AI项目例会", "start_time": "2026-11-17 09:16"})
        second = review("m2", T2, open_questions=[Grounded(text="投流方案怎么定", quote="投流方案怎么定", timestamp="00:05",
                                                            reference=line(T2, 0))])
        memory.record_meeting(self.root, second, {"meeting_id": "m2", "topic": "周会", "start_time": "2026-11-21 10:00"})
        recalls = [m for m in inbox.messages(self.root) if m["kind"] == "recall"]
        self.assertEqual(len(recalls), 1)
        self.assertIn("周五的投放数据", recalls[0]["summary"] + recalls[0]["title"])
        memory.record_meeting(self.root, second, {"meeting_id": "m2", "topic": "周会"})
        self.assertEqual(len([m for m in inbox.messages(self.root) if m["kind"] == "recall"]), 1)

    def test_the_library_starts_from_the_seeded_rules_and_every_job_gets_only_its_index(self):
        from agent_matrix import drive, library
        first = library.get(self.root, library.GENERAL)
        self.assertIn("不是本人负责的事不用管", first["body"])
        library.save(self.root, "对外文案经验", "name：对外文案经验\ndescription：要写对外文案、给客户发东西时打开。\n\n"
                     "## 先给两版让我挑\n对外文案先给两版。\n**Why:** 本人说过", None)
        job = drive._open(self.root, {"id": "x-1", "kind": "plan", "instructions": "做事。", "folder": "f"}, "Claude Code")
        self.assertTrue(job["instructions"].startswith("## 经验库"))
        self.assertIn("- 对外文案经验 — 要写对外文案、给客户发东西时打开。", job["instructions"])
        self.assertNotIn("对外文案先给两版", job["instructions"])        # the body stays out of the instructions
        job = drive._open(self.root, {"id": "x-2", "kind": "chat", "instructions": "做事。", "folder": "f"}, "Claude Code")
        self.assertNotIn("对外文案经验", job["instructions"], "extracting from a chat is not writing for clients")
        self.assertIn("不是本人负责的事不用管", job["instructions"], "the general rules, in full")
        library.delete(self.root, "对外文案经验")
        self.assertIsNone(library.get(self.root, "对外文案经验"))

    def test_rules_the_owner_had_not_confirmed_become_drafts_not_memory(self):
        from agent_matrix import library, memory, tidy
        memory.rules(self.root)
        memory.add_rule(self.root, "需求文档先补异常场景", "两次被退回", source="AI 学的")
        memory.add_rule(self.root, "统计商家排除开发店", trigger="查线上数据")
        memory.add_rule(self.root, "统计订单排除测试单", trigger="查线上数据")
        self.assertNotIn("需求文档先补异常场景", library.get(self.root, library.GENERAL)["body"])
        self.assertEqual([t for t, _ in library.get(self.root, "查线上数据经验")["sections"]], ["统计商家排除开发店", "统计订单排除测试单"])
        waiting = tidy.updates(self.root)
        self.assertEqual((len(waiting), waiting[0]["type"]), (1, "memory"))
        tidy.use(self.root, [waiting[0]["id"]])
        self.assertIn("需求文档先补异常场景", library.get(self.root, library.GENERAL)["body"])

    def test_learning_only_proposes_at_most_three_drafts(self):
        from agent_matrix import drive, library, tidy
        before = library.get(self.root, library.GENERAL)["raw"]
        folder = self.root / "learn"
        folder.mkdir()
        drafts = [{"mode": "append", "name": library.GENERAL, "body": f"## 经验{k}\n做法{k}", "why": "本人说过"} for k in range(5)]
        (folder / "learned.json").write_text(json.dumps({"drafts": drafts}, ensure_ascii=False))
        job = drive._open(self.root, {"id": "learn-1", "kind": "learn", "instructions": "", "folder": str(folder), "ref": {}}, "本机 GPT")
        self.assertEqual(drive.submit(self.root, None, job["id"])["proposed"], 3)
        self.assertNotEqual(library.get(self.root, library.GENERAL)["raw"], before)  # adding lessons is in effect at once
        self.assertEqual((len(tidy.updates(self.root)), len(tidy.recent(self.root))), (0, 3), "nothing waits; all three can be undone")

    def test_the_same_lesson_in_other_words_waits_only_once(self):
        from agent_matrix import library, tidy
        d = lambda body: ("memory", "x", "本人说过", {"mode": "append", "name": library.GENERAL, "body": body, "why": "本人说过"})
        self.assertEqual(tidy.save(self.root, [d("## 交付用中文写\n不要整段英文")]), 1)
        self.assertEqual(tidy.save(self.root, [d("## 交付用中文写\n名字、命令以外都翻成中文")]), 0)   # item work said it again
        self.assertEqual(tidy.save(self.root, [d("## 切分支先核基点\n用 ls-remote")]), 1)

    def test_feedback_is_learned_in_the_days_round_not_as_it_comes(self):
        from datetime import datetime, timedelta
        from agent_matrix import drive, tidytime, thread as conversation
        from agent_matrix.timeutil import TZ
        conversation.add(self.root, "r1", "me", "feedback", "不行，私聊发给他")
        conversation.set_setting(self.root, "learned_at", (datetime.now(TZ) - timedelta(days=1)).isoformat(timespec="seconds"))
        with patch("agent_matrix.snapshot._snapshot", return_value={"rows": []}):
            self.assertIsNone(drive._prepare_learn(self.root, None, "本机 GPT"), "new feedback waits for the round")
            tidytime.ask(self.root)
            tidytime.start(self.root)
            self.assertEqual(drive._prepare_learn(self.root, None, "本机 GPT")["kind"], "learn")

    def test_a_bad_draft_is_sent_back_with_what_to_fix(self):
        from agent_matrix import drive, library
        folder = self.root / "learn"
        folder.mkdir()
        (folder / "learned.json").write_text(json.dumps({"drafts": [{"mode": "revise", "name": library.GENERAL, "old_text": "没有这句话",
                                                                     "body": "## x\ny", "why": "w"}]}, ensure_ascii=False))
        job = drive._open(self.root, {"id": "learn-2", "kind": "learn", "instructions": "", "folder": str(folder), "ref": {}}, "本机 GPT")
        out = drive.submit(self.root, None, job["id"])
        self.assertEqual(out["status"], "fix")
        self.assertIn("找不到", out["problem"])

    def test_waiting_items_keep_the_evidence_rules(self):
        from agent_matrix.models import MatrixError
        meta = {"meeting_id": "m1", "start_time": "2026-11-17 09:16", "owner_name": "我"}
        with self.assertRaises(MatrixError):          # "周五" alone could be this week or next: no date is guessed
            validate_review(self.first.model_copy(deep=True), T1, meta)
        repaired, _ = repair_review(self.first.model_copy(deep=True), T1, meta)
        self.assertEqual(len(repaired.waiting), 1)   # the waiting item is kept, only its date is cleared
        self.assertIsNone(repaired.waiting[0].due_date)
        validate_review(repaired, T1, meta)


if __name__ == "__main__":
    unittest.main()

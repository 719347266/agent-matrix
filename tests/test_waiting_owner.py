"""在等的事 is only what the owner waits on from someone else or the world. A wait on the owner's own doing (「等我想好方案
我们再对」) is the owner's, offered to them; who it waits on is kept; a wrong one is put right in one step (这是我的事 /
已经在 #N 里)."""
from pathlib import Path
import tempfile
import unittest

from agent_matrix import config, intake_suggestions, itemstore, meeting_review, reminders, thread
from agent_matrix.models import Config
from agent_matrix.state import State

REF = '<cite type="user" uid-ref="u4" user-name="麦鹏辉"></cite> 00:24:08  没有没有，现在还没有想好方案，等我想好方案我们再对吧，这个先不讨论。'
OTHER = '<cite type="user" uid-ref="u5" user-name="田沐"></cite> 00:30:00  等新功能上线之后，看数据再定要不要加预算。'
TRANSCRIPT = REF + "\n\n" + OTHER


def wait(**kw):
    base = {"text": "旅程功能怎么处理", "quote": "等我想好方案我们再对吧", "timestamp": "00:24:08", "reference": REF,
            "wait_for": "麦鹏辉想好旅程功能的新方案", "then_do": "再讨论旅程功能"}
    return meeting_review.Waiting(**{**base, **kw})


class WaitingOwner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()

    def test_a_wait_on_the_owners_own_doing_is_offered_as_theirs(self):
        review = meeting_review.Review(meeting_id="m", transcript_sha256="x", waiting=[
            wait(), wait(text="加不加预算", quote="等新功能上线之后", timestamp="00:30:00", reference=OTHER,
                         wait_for="新功能上线后的数据", then_do="定要不要加预算", person="新功能上线后的数据")])
        meta = {"meeting_id": "m", "start_time": "2026-12-02T09:17:00+08:00", "owner_name": "麦鹏辉"}
        review, notes = meeting_review.repair_review(review, TRANSCRIPT, meta, ["小麦"])
        self.assertEqual([w.wait_for for w in review.waiting], ["新功能上线后的数据"], "a real wait stays, with whom it waits on")
        self.assertEqual(review.waiting[0].person, "新功能上线后的数据")
        [a] = review.actions
        self.assertEqual((a.title, a.owner_name, a.direction), ("想好旅程功能的新方案", "麦鹏辉", "mine"), "the owner's own, in their words")
        self.assertLess(a.confidence, meeting_review.MIN_CONFIDENCE, "not sure enough to make an item: the owner decides")
        self.assertTrue(any("等的是你自己要做的事" in n for n in notes))
        meeting_review.validate_review(review.model_copy(update={"transcript_sha256": __import__("hashlib").sha256(TRANSCRIPT.encode()).hexdigest()}),
                                       TRANSCRIPT, meta, ["小麦"])
        named = wait(wait_for="小麦把方案想好", person=None)
        review = meeting_review.Review(meeting_id="m", transcript_sha256="x", waiting=[named])
        self.assertEqual(len(meeting_review.repair_review(review, TRANSCRIPT, meta, ["小麦"])[0].actions), 1, "a nickname is the owner too")

    def test_the_owner_puts_a_wrong_one_right_in_one_step(self):
        config.save(self.root / "config.yaml", Config(item_store="device", owner_name="麦鹏辉"))
        state = State(self.root / "state/state.db")
        self.addCleanup(state.close)
        intake_suggestions.decide(self.root, intake_suggestions.offer(state, "x", {"标题": "撰写小组件需求文档"}, "手动"), "accept")
        target = itemstore.rows(self.root)[0]
        mine = reminders.add(self.root, "麦鹏辉想好旅程功能的新方案", "再讨论", source="meeting", source_ref="moment:1", quote="等我想好方案")
        vote = reminders.add(self.root, "大家对小组件的投票", "写需求", source="meeting", source_ref="moment:2", quote="大家尽快去看")
        reminders.act(self.root, mine, "mine")
        made = [r for r in itemstore.rows(self.root) if r["record_id"] != target["record_id"]]
        self.assertEqual([r["标题"] for r in made], ["想好旅程功能的新方案"], "the owner's item, without their own name in front")
        self.assertEqual(reminders.get(self.root, mine)["status"], "mine")
        with self.assertRaises(ValueError):
            reminders.act(self.root, vote, "merge", 999)
        reminders.act(self.root, vote, "merge", target["编号"])
        said = thread.history(self.root, [target["record_id"]])[target["record_id"]]["messages"][-1]
        self.assertIn("「在等的事」并进这件事：等「大家对小组件的投票」 → 写需求", said["text"])
        self.assertEqual(reminders.get(self.root, vote)["status"], "merged")
        self.assertEqual([r["id"] for r in reminders.listing(self.root)], [], "neither waits any more")

    def test_who_it_waits_on_is_kept_from_the_meeting(self):
        from agent_matrix import memory
        review = meeting_review.Review(meeting_id="m2", transcript_sha256="x", waiting=[
            wait(text="加不加预算", quote="等新功能上线之后", timestamp="00:30:00", reference=OTHER, wait_for="新功能上线后的数据",
                 then_do="定要不要加预算", person="新功能上线后的数据")])
        memory.record_meeting(self.root, review, {"topic": "运营会", "start_time": "2026-12-02T10:00:00+08:00"})
        reminders.migrate_meetings(self.root, then={"加不加预算": "定要不要加预算"}, who={"加不加预算": "新功能上线后的数据"})
        [r] = reminders.listing(self.root)
        self.assertEqual(r["person"], "新功能上线后的数据")


if __name__ == "__main__":
    unittest.main()

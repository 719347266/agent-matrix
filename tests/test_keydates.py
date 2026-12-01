"""客户要记住的日子：AI 从说过的话里找到的、本人跟小清说的，都记下；到点前提醒本人一次，不要的可以关掉。"""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from agent_matrix import contacts, inbox, keydates, proactive, xiaobo_chat
from agent_matrix.timeutil import TZ

NOW = datetime(2026, 11, 27, 10, 0, tzinfo=TZ)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def dated(self, name="王总"):
        return {e["what"]: e for e in keydates.of(self.root, name)}


class Dates(Base):
    def test_what_counts_as_a_date(self):
        self.assertEqual(keydates.parse("03-12"), ("03-12", True), "no year: every year")
        self.assertEqual(keydates.parse("3月12日"), ("03-12", True))
        self.assertEqual(keydates.parse("2027-01-31"), ("2027-01-31", False))
        self.assertEqual(keydates.parse("2027年1月31日"), ("2027-01-31", False))
        self.assertEqual(keydates.parse("1990/3/12", yearly=True), ("03-12", True), "a birthday with its year")
        self.assertEqual(keydates.parse("02-29"), ("02-29", True))
        for bad in ("下个月", "13-01", "2027-02-30", ""):
            self.assertIsNone(keydates.parse(bad), bad)

    def test_when_it_next_comes(self):
        today = date(2026, 11, 27)
        self.assertEqual(keydates.next_day({"date": "12-04"}, today), date(2026, 12, 4))
        self.assertEqual(keydates.next_day({"date": "03-12"}, today), date(2027, 3, 12), "this year's has passed")
        self.assertEqual(keydates.next_day({"date": "11-27"}, today), today)
        self.assertEqual(keydates.next_day({"date": "02-29"}, date(2027, 1, 1)), date(2027, 2, 28), "no 02-29 that year")
        self.assertIsNone(keydates.next_day({"date": "2026-11-01"}, today), "a one-off date that has passed")
        self.assertEqual(keydates.days_in({"date": "03-12"}, date(2026, 1, 1), date(2027, 12, 31)), [date(2026, 3, 12), date(2027, 3, 12)])

    def test_the_owner_adds_changes_switches_off_and_removes(self):
        e = keydates.put(self.root, "王总", "生日", "1980-03-12", now=NOW)
        self.assertEqual((e["date"], e["yearly"], e["remind"], e["on"], e["by"]), ("03-12", True, [7], True, "本人"))
        same = keydates.put(self.root, "王总", "生日", "3月14日", now=NOW)
        self.assertEqual((same["id"], same["date"]), (e["id"], "03-14"), "the same kind of date is changed, not added again")
        keydates.put(self.root, "王总", id=e["id"], remind=[30, 7, 0], now=NOW)
        keydates.put(self.root, "王总", id=e["id"], on=False, now=NOW)
        self.assertEqual((self.dated()["生日"]["remind"], self.dated()["生日"]["on"], self.dated()["生日"]["date"]), ([30, 7, 0], False, "03-14"))
        with self.assertRaises(ValueError):
            keydates.put(self.root, "王总", "合同到期", "下个月", now=NOW)
        with self.assertRaises(ValueError):
            keydates.put(self.root, "王总", id="nope", on=True, now=NOW)
        keydates.remove(self.root, "王总", e["id"])
        self.assertEqual(keydates.of(self.root, "王总"), [])

    def test_what_the_ai_found_is_kept_but_the_owners_word_stays(self):
        found = [{"what": "合同到期", "date": "2027-01-31", "repeat": "一次", "source": "11-25 续约会"},
                 {"what": "生日", "date": "1980-03-12"},                       # a birthday comes every year
                 {"what": "回访", "date": "2026-10-01"},                       # already past: nothing to remind
                 {"what": "年底", "date": "年底"}]                              # not a date
        added = keydates.found(self.root, "王总", found, NOW)
        self.assertEqual({e["what"]: e["date"] for e in added}, {"合同到期": "2027-01-31", "生日": "03-12"})
        self.assertEqual((self.dated()["合同到期"]["by"], self.dated()["合同到期"]["source"]), ("AI", "11-25 续约会"))
        self.assertEqual(keydates.found(self.root, "王总", found, NOW), [], "the same dates again: nothing new")
        keydates.put(self.root, "王总", "生日", "03-14", now=NOW)                 # the owner corrected it
        keydates.remove(self.root, "王总", self.dated()["合同到期"]["id"])          # and did not want this one
        self.assertEqual(keydates.found(self.root, "王总", found, NOW), [])
        self.assertEqual(self.dated()["生日"]["date"], "03-14", "the owner's word stays")
        self.assertNotIn("合同到期", self.dated(), "a removed date is not found again")
        moved = keydates.found(self.root, "王总", [{"what": "合同到期", "date": "2027-02-28"}], NOW)
        self.assertEqual([e["date"] for e in moved], ["2027-02-28"], "a different date is news")


class Reminders(Base):
    def test_told_once_the_set_days_before_from_nine_in_the_morning(self):
        keydates.put(self.root, "王总", "生日", "12-04", remind=[7, 0], now=NOW)
        keydates.put(self.root, "李总", "合同到期", "2027-03-01", now=NOW)
        off = keydates.put(self.root, "赵总", "生日", "11-30", now=NOW)
        keydates.put(self.root, "赵总", id=off["id"], on=False, now=NOW)
        self.assertEqual(keydates.remind(self.root, NOW.replace(hour=7)), [], "not at seven in the morning")
        told = keydates.remind(self.root, NOW)
        self.assertEqual(len(told), 1, "only 王总's, 7 days ahead; 李总's is far off, 赵总's is switched off")
        self.assertEqual(keydates.remind(self.root, NOW + timedelta(hours=3)), [], "once")
        msg = inbox.messages(self.root)[0]
        self.assertEqual((msg["kind"], msg["title"]), ("date", "王总 · 生日 · 12-04（周五，还有 7 天）"))
        self.assertTrue(proactive.important(msg), "a reminder the owner asked for is worth a notification")
        self.assertEqual(proactive.alert_of(msg)["body"], msg["title"])
        self.assertEqual(len(keydates.remind(self.root, NOW + timedelta(days=7))), 1, "and again on the day")

    def test_found_late_still_told(self):
        keydates.put(self.root, "王总", "合同到期", "2026-11-30", now=NOW)
        self.assertEqual(len(keydates.remind(self.root, NOW)), 1, "3 days ahead: past the 7-day mark, so told now")


class Understanding(Base):
    def person(self, kind="客户", messages=2):
        return {"name": "王总", "kind": kind, "guessed": False, "messages": messages, "chats": [], "meetings": [], "last": "", "note": ""}

    def test_a_client_is_written_about_sooner_and_first(self):
        colleague = {**self.person("同事", 30), "name": "张三"}
        self.assertEqual([p["name"] for p in contacts.due(self.root, [colleague, self.person()], NOW)], ["王总", "张三"])
        self.assertEqual(contacts.due(self.root, [self.person(messages=1)], NOW), [], "one message is still too little")
        self.assertEqual(contacts.due(self.root, [self.person("同事")], NOW), [], "a colleague needs more")

    def test_the_job_keeps_the_style_and_the_dates_and_says_so(self):
        from agent_matrix import drive
        folder = self.root / "job"
        folder.mkdir()
        text = ("## 是谁\n- 曼朗采购负责人，在谈明年续约（11-25 续约会）。\n\n## 在意什么\n- 价格要等报价单出来才定（11-25 续约会）。\n\n"
                "## 接下来怎么跟进\n- 12-05 前把报价单发给TA：11-25 会上TA说等报价再定（11-25 续约会）")
        (folder / "people.json").write_text(json.dumps([{"name": "王总", "text": text, "style": "偏商务",
                                                         "dates": [{"what": "合同到期", "date": "2027-01-31", "repeat": "一次", "source": "11-25 续约会"}]}],
                                                       ensure_ascii=False), encoding="utf-8")
        job = drive._open(self.root, {"id": "people-1", "kind": "people", "title": "t", "folder": str(folder), "ref": {"people": [self.person()]},
                                      "output": ["people.json"], "instructions": "x"}, "本机 GPT")
        self.assertEqual(drive.submit(self.root, None, job["id"])["status"], "done")
        self.assertEqual(contacts.style(self.root, "王总"), "偏商务")
        self.assertEqual(self.dated()["合同到期"]["date"], "2027-01-31")
        msg = inbox.messages(self.root)[0]
        self.assertEqual(msg["kind"], "dates")
        self.assertIn("记下了王总的 1 个日子", msg["title"])
        self.assertIn("出处：11-25 续约会", json.dumps(msg["blocks"], ensure_ascii=False))
        self.assertNotIn("12-05 前把报价单", contacts.understanding(self.root, "王总"), "how to follow up is worked out when shown")
        self.assertIsNotNone(contacts.check(text.split("## 在意什么")[0] + text.split("（11-25 续约会）。\n\n", 2)[-1]),
                             "「接下来怎么跟进」 is not about the person: it does not count as a section")
        self.assertIsNotNone(contacts.accept(self.root, self.person(), text, NOW, style="一个很长很长的风格描述"))

    def test_what_others_said_about_a_client_is_read_too(self):
        import sqlite3
        db = sqlite3.connect(self.root / "state/state.db")
        db.execute("CREATE TABLE chat_candidates (message_id TEXT, chat_id TEXT, chat_name TEXT, chat_mode TEXT, sender_id TEXT,"
                   " sender_name TEXT, sent_at TEXT, text TEXT, context TEXT, kind TEXT, status TEXT, batch TEXT)")
        db.execute("CREATE TABLE meeting_queue (meeting_id TEXT, metadata TEXT)")
        db.execute("CREATE TABLE kv (key TEXT, value TEXT)")
        db.execute("INSERT INTO chat_candidates (message_id, chat_id, chat_name, chat_mode, sender_name, sent_at, text, status) "
                   "VALUES ('m1','oc_g','销售组','group','李四','2026-11-25 10:00','王总那边合同一月底到期','skip:同事的活')")
        db.commit()
        db.close()
        keydates.put(self.root, "王总", "生日", "03-12", now=NOW)
        text = contacts.evidence(self.root, self.person())
        self.assertIn("别人提到TA的话", text)
        self.assertIn("王总那边合同一月底到期", text)
        self.assertIn("- 生日：03-12（本人定的）", text)
        self.assertNotIn("别人提到TA的话", contacts.evidence(self.root, self.person("同事")), "only for a client")


class InTheConversation(Base):
    def test_the_owner_tells_xiaoqing_and_it_changes_the_dates(self):
        acted = xiaobo_chat.apply(self.root, [{"type": "date", "person": "王总", "what": "生日", "date": "3月12日"},
                                              {"type": "date", "person": "王总", "what": "合同到期", "date": "2027-01-31", "remind": [30, 7]}])
        self.assertTrue(all(a["ok"] for a in acted), acted)
        self.assertIn("王总的「生日」记为 03-12（每年），提前 7 天提醒你", acted[0]["text"])
        self.assertEqual(self.dated()["合同到期"]["remind"], [30, 7])
        lines = "\n".join(keydates.summary(self.root, NOW.date()))
        self.assertIn("王总 · 合同到期 · 2027-01-31，下次 2027-01-31 · 提前 30、7 天提醒", lines)
        acted = xiaobo_chat.apply(self.root, [{"type": "date", "person": "王总", "what": "生日", "on": False},
                                              {"type": "date", "person": "王总", "what": "合同到期", "remove": True},
                                              {"type": "date", "person": "王总", "what": "回访", "remove": True}])
        self.assertEqual([a["ok"] for a in acted], [True, True, False])
        self.assertIn("不提醒", acted[0]["text"])
        self.assertEqual(list(self.dated()), ["生日"])


if __name__ == "__main__":
    unittest.main()

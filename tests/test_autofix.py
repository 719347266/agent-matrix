"""异常 is only what the owner must do. What keeps failing is mended first — the program's own way, or by an AI started on
its own (within limits) — and said once in 小清 when mended. Every place that writes a failure is registered with what is
done about it; a new one that is not fails here."""
from datetime import datetime, timedelta
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from agent_matrix import activity, autofix

SRC = Path(autofix.__file__).parent
TZ = ZoneInfo("Asia/Shanghai")
BUTTONS = ("tab:", "recover", "xiaobo", "aifix", "reload")


def producers():
    """Every call in the code that writes a failure the owner could see: (file, the call's text)."""
    out = []
    for f in sorted(SRC.rglob("*.py")):
        if f.name == "autofix.py":   # the registry itself
            continue
        lines = f.read_text().splitlines()
        for i, line in enumerate(lines):
            if 'status="failed"' in line and "SELECT" not in line and "==" not in line and "!=" not in line:
                j = i
                while j > i - 8 and "log(" not in lines[j]:
                    j -= 1
                call = " ".join(x.strip() for x in lines[j:i + 1])
                if "activity.log(" in call:
                    out.append((f.name, call))
            if "inbox.add(" in line and "⚠" in " ".join(lines[i:i + 3]):
                out.append((f.name, " ".join(x.strip() for x in lines[i:i + 3])))
    return out


class Registry(unittest.TestCase):
    def test_every_place_that_writes_a_failure_is_registered(self):
        found = producers()
        self.assertGreater(len(found), 15)
        missing = [(f, call[:100]) for f, call in found
                   if not any(p["file"] == f and p["marker"] in call for p in autofix.PRODUCERS)]
        self.assertEqual(missing, [], "register these in autofix.PRODUCERS: what is done about them (self / builtin / ai / "
                                      "owner with what to do and its button)")

    def test_what_only_the_owner_can_do_says_what_and_has_a_button_that_does_it(self):
        for entry in [*autofix.CAUSES, *autofix.PRODUCERS]:
            with self.subTest(entry.get("key") or entry.get("marker")):
                self.assertIn(entry["level"], ("self", "builtin", "ai", "owner"))
                if entry["level"] == "owner":
                    self.assertTrue(entry.get("what") and entry.get("do"), "one sentence each: what happened, what to do")
                    kind, label = entry["button"]
                    self.assertTrue(kind.startswith(BUTTONS) and label, "a button that does it")
                    self.assertNotEqual(kind, "tab:runlog", "「看运行日志」 is not a way out")
                if entry["level"] == "builtin":
                    self.assertTrue(entry.get("how"), "what the program does about it, in a few words")

    def test_the_reason_decides_whatever_step_it_came_from(self):
        c = lambda title, why, what=None: autofix.classify({"title": title, "what": what or title.split("出错")[0], "why": why})
        self.assertEqual((c("代做 check 出错", "飞书机器人授权不可用。")["level"], c("代做 check 出错", "飞书机器人授权不可用。")["button"][0]),
                         ("owner", "tab:tool"))
        self.assertEqual(c("回复处理（poll）出错", "飞书调用失败（no_permission）")["key"], "feishu-scope")
        self.assertEqual(c("本机 Claude领活出错", "Claude 的额度用完了")["level"], "builtin", "the stand-in AI takes over")
        self.assertEqual(c("后台定时任务出错：chats", "飞书调用失败（timeout）")["level"], "self")
        self.assertEqual(c("后台定时任务出错：docmentions", "文档格式不对，缺 title")["level"], "ai", "an unknown cause: an AI looks")
        self.assertEqual(c("会议逐字稿没拿到：周会", "飞书调用失败（1）")["level"], "self")
        self.assertEqual(c("提取聊天待办：没做成", "AI 没写 review.json", "提取聊天待办")["level"], "builtin")


class Mending(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        self.asked = []

    def ask(self, root, config, text, submit=None, cid=None):
        self.asked.append((cid, text))

    def failing(self, title, why, times=2):
        for _ in range(times):
            activity.log(self.root, "error", title, detail=why, status="failed")

    def test_an_unknown_cause_is_handed_to_an_ai_on_its_own_within_limits(self):
        self.failing("后台定时任务出错：docmentions", "文档格式不对，缺 title", times=1)
        autofix.tick(self.root, None, ask=self.ask)
        self.assertEqual(self.asked, [], "once and tried again by itself: nobody is called")
        self.failing("后台定时任务出错：docmentions", "文档格式不对，缺 title")
        did = autofix.tick(self.root, None, ask=self.ask)
        self.assertEqual(len(self.asked), 1)
        cid, text = self.asked[0]
        self.assertTrue(text.startswith("让 AI 去修：读取文档里 @ 你的提醒失败"), "the same as 「让 AI 去修」, started on its own")
        self.assertIn("原因（原文）：文档格式不对，缺 title", text)
        self.assertIn("需要你：", text, "it is told how to say that only the owner can")
        autofix.tick(self.root, None, ask=self.ask)
        self.assertEqual(len(self.asked), 1, "being mended: not again")
        self.assertEqual(autofix.troubles(self.root), [], "being mended by an AI: not an 异常")
        for step in ("代做 check 出错", "回复处理（poll）出错", "会议 prepare 出错", "聊天 validate 出错"):   # other causes: three a day at most
            self.failing(step, "读到的数据不对")
        autofix.tick(self.root, None, ask=self.ask)
        self.assertEqual(len(self.asked), autofix.AI_PER_DAY)
        self.assertTrue(did["ai"])

    def test_mended_is_said_once_in_xiaobo_and_never_shown(self):
        self.failing("后台定时任务出错：docmentions", "文档格式不对，缺 title")
        autofix.tick(self.root, None, ask=self.ask)
        cid = self.asked[0][0]
        activity.log(self.root, "detect", "后台定时任务出错：docmentions", status="ok")   # works again
        with mock.patch("agent_matrix.xiaobo_chat._append") as said:
            did = autofix.tick(self.root, None, ask=self.ask)
        self.assertEqual(len(did["mended"]), 1)
        (_, msg, where), _ = said.call_args
        self.assertEqual(where, cid, "in the conversation where the AI mended it")
        self.assertRegex(msg["text"], r"^刚才「读取文档里 @ 你的提醒失败」出了问题，已经修好")

    def test_what_the_ai_says_only_the_owner_can_do_is_shown_with_what_it_found(self):
        self.failing("后台定时任务出错：docmentions", "文档格式不对，缺 title")
        autofix.tick(self.root, None, ask=self.ask)
        reply = [{"from": "xiaobo", "text": "查了：这篇文档被删了，读不到，程序没问题。\n需要你：去飞书里恢复那篇文档，或者告诉我不用管它"}]
        with mock.patch("agent_matrix.xiaobo_chat.messages", return_value=reply):
            autofix.tick(self.root, None, ask=self.ask)
        [t] = autofix.troubles(self.root)
        self.assertEqual(t["do"], "去飞书里恢复那篇文档，或者告诉我不用管它")
        self.assertIn("这篇文档被删了", t["ai_found"])
        self.assertEqual(t["fix"], "xiaobo", "where the AI said it, to read and answer")

    def test_a_known_cause_is_mended_the_programs_way_at_most_once_an_hour(self):
        with mock.patch.object(autofix, "fix_builtin", return_value="重新装了飞书命令行工具") as fix:
            self.failing("代做 check 出错", "lark-cli: command not found")
            autofix.tick(self.root, None, ask=self.ask)
            autofix.tick(self.root, None, ask=self.ask)
            self.assertEqual(fix.call_count, 1)
            later = datetime.now(TZ) + timedelta(hours=2)
            autofix.tick(self.root, None, ask=self.ask, now=later)
            self.assertEqual(fix.call_count, 2)
        self.assertEqual(self.asked, [], "a known cause needs no AI")
        self.assertEqual(autofix.troubles(self.root), [])

    def test_only_what_the_owner_must_do_is_shown(self):
        self.failing("代做 check 出错", "飞书机器人授权不可用。", times=1)
        self.failing("后台定时任务出错：chats", "飞书调用失败（timeout）", times=3)
        self.failing("本机 Claude领活出错", "Claude 的额度用完了", times=3)
        [t] = autofix.troubles(self.root)
        self.assertEqual((t["plain"], t["fix"], t["fix_label"]), ("飞书授权失效了", "tab:tool", "去重新授权"))
        self.assertTrue(t["do"])


class TriageSelf(unittest.TestCase):
    def test_an_item_being_judged_is_not_among_the_others(self):
        from agent_matrix import drive
        rows = [{"record_id": "rec182", "编号": 182, "标题": "尝试AI批量生成运营内容", "状态": ["待确认"]},
                {"record_id": "rec178", "编号": 178, "标题": "线下实习生招聘", "状态": ["待确认"]}]
        with tempfile.TemporaryDirectory() as tmp:
            others, numbers = drive._triage_others(Path(tmp), rows, exclude={"rec182"})
        self.assertEqual([o["n"] for o in others], [178], "never a duplicate of itself")
        self.assertNotIn("182", numbers)


if __name__ == "__main__":
    unittest.main()

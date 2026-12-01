"""Some items the AI should not finish alone: an idea, a way to play, a style or copy, an explanation for someone, or
one already sent back twice. The plan says so; the AI does its part (background, similar ones, 2–3 directions), stops
and hands the item to the owner to talk through in its own conversation (the button opens that very conversation in
ChatGPT / Claude / Cindy, or a terminal), and the result comes back to the item from there."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import drive, itemwork, local_sessions, memory, sessions, thread, xiaobo
from agent_matrix.models import Config, MatrixError

BRIEF = {"background": "11-26 例会上田沐说第三阶段直接做项目太难，可以先做思想实验，交给小麦和奕菲开开脑洞。",
         "deliver": "本周带一个能讲清的玩法想法去讨论，不用原型。", "status": "还没开始。", "gaps": []}
BRAINSTORM = {"record_id": "r118", "编号": 118, "标题": "人生模拟器开脑洞", "下一步动作": "奕菲跟小麦可以开开脑洞"}


def plan(**over):
    p = {"brief": dict(BRIEF), "project": {"name": "人生模拟器", "kind": "项目", "sure": "高", "why": ""}, "tier": "先给你看",
         "goal": "带一个能讨论的玩法", "reader": "本人", "done_when": ["列出 3 个玩法"], "basis": [], "assumptions": [],
         "steps": ["读例会", "找同类", "列 3 个玩法"], "skills": [], "folders": [], "links": [], "question": ""}
    p.update(over)
    return p


class PlanHandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_what_the_owner_has_to_make_up_their_mind_about_is_decided_in_code(self):
        self.assertIn("开脑洞：方向要你拿主意", xiaobo.handoff_reasons(self.root, BRAINSTORM))
        self.assertTrue(xiaobo.handoff_reasons(self.root, {"标题": "定会员页的文案和风格"}))
        self.assertTrue(xiaobo.handoff_reasons(self.root, {"标题": "给研发讲明白积分规则"}))
        self.assertEqual(xiaobo.handoff_reasons(self.root, {"record_id": "r2", "标题": "整理2.2多自定义角色与头像需求稿"}), [],
                         "a requirements doc: the AI does it all")
        for _ in range(2):
            memory.record_outcome(self.root, "r2", "退回", "不是我要的")
        self.assertIn("已经退回 2 次：先对齐方向再往下做", xiaobo.handoff_reasons(self.root, {"record_id": "r2", "标题": "整理需求稿"}))

    def test_a_plan_may_not_finish_alone_what_the_owner_must_decide(self):
        must = xiaobo.handoff_reasons(self.root, BRAINSTORM)
        _, problems = xiaobo.validate(plan(handoff={"mode": "后台做完"}), must_hand_off=must)
        self.assertTrue(any("先做几步再交给你" in p for p in problems))
        _, problems = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你"}), must_hand_off=must)
        self.assertTrue(any("handoff.stop_at" in p for p in problems))
        _, problems = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你", "stop_at": "列出 3 个玩法后交给你", "choices": ["只有一个"]}),
                                      must_hand_off=must)
        self.assertTrue(any("handoff.choices" in p for p in problems))
        good, problems = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你", "stop_at": "列出 3 个玩法后交给你", "why": "好不好玩要本人判断",
                                                       "choices": ["人生倒带", "平行人生"]}), must_hand_off=must)
        self.assertEqual(problems, [])
        self.assertEqual(good["handoff"], {"mode": "先做几步再交给你", "why": "好不好玩要本人判断", "stop_at": "列出 3 个玩法后交给你",
                                           "choices": ["人生倒带", "平行人生"]})
        _, problems = xiaobo.validate(plan())   # which way it goes is always said
        self.assertTrue(any("handoff.mode" in p for p in problems))
        older, problems = xiaobo.validate(plan(handoff={"mode": "AI 做完"}))   # the old name still reads
        self.assertEqual((problems, older["handoff"]["mode"]), ([], "后台做完"))

    def test_the_ai_reads_where_to_stop_and_the_light_way_to_write_an_idea(self):
        p, _ = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你", "stop_at": "列出 3 个玩法后交给你", "why": "开脑洞"}))
        p["open"] = True
        text = xiaobo.render(p)
        self.assertIn("### 做到哪一步交给本人（不替本人做完）", text)
        self.assertIn("只做到：列出 3 个玩法后交给你。到这一步就停，`结果.json` 写 `outcome: handoff`", text)
        idea = itemwork.work_text(self.root, {"编号": 118, "标题": "人生模拟器开脑洞"}, "想法")   # the light way of writing: its kind's part
        self.assertIn("不套「推荐 / 选项对比 / 需要你拍板」", idea)
        self.assertIn("正文不带 [1]、[1、5] 这样的引用编号", idea)
        back = xiaobo.render({**p, "returned": {"summary": "就做平行人生"}})
        self.assertIn("交回时说：就做平行人生。", back)
        self.assertNotIn("到这一步就停", back, "handed back: this round finishes it")
        said = xiaobo.plan_said({**p, "handoff": {**p["handoff"], "choices": ["人生倒带", "平行人生"]}}, True)
        self.assertIn("**做到这一步交给你**：列出 3 个玩法后交给你（开脑洞）", said)
        self.assertIn("**要你拍的方向**\n- 人生倒带\n- 平行人生", said)

    def test_a_direction_is_picked_when_saying_go(self):
        p, _ = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你", "stop_at": "列出玩法后交给你", "choices": ["人生倒带", "平行人生"]}))
        rec = xiaobo.save(self.root, "r118", "v1", p)
        with self.assertRaises(ValueError):
            xiaobo.approve(self.root, "r118", xiaobo.plan_revision(rec), "不在里面的方向")
        xiaobo.approve(self.root, "r118", xiaobo.plan_revision(rec), "平行人生")
        saved = xiaobo.plan_of(self.root, "r118")
        self.assertEqual((saved["state"], saved["plan"]["handoff"]["picked"]), ("ok", "平行人生"))
        self.assertIn("本人在计划里选了这个方向：平行人生。照它做。", xiaobo.render(saved["plan"]))


class ResultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "w" / "r118"
        self.work.mkdir(parents=True)

    def write(self, result, doc=None):
        (self.work / "结果.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        if doc is not None:
            (self.work / "交付.md").write_text(doc, encoding="utf-8")

    def planned(self, **handoff):
        p, _ = xiaobo.validate(plan(handoff=handoff or {"mode": "后台做完"}))
        p["open"] = True
        rec = xiaobo.save(self.root, "r118", "v1", p)
        xiaobo.approve(self.root, "r118", xiaobo.plan_revision(rec))

    def test_handing_over_only_where_the_plan_says_and_saying_what_comes_next(self):
        self.planned()
        self.write({"outcome": "handoff", "done": "列了三个玩法", "next": "选一个"})
        self.assertIn("计划是后台做完", itemwork.check_result(self.work, None, self.root)[1])
        self.planned(mode="先做几步再交给你", stop_at="列出 3 个玩法后交给你")
        self.write({"outcome": "handoff", "done": "", "next": "选一个"})
        self.assertIn("done", itemwork.check_result(self.work, None, self.root)[1])
        self.write({"outcome": "handoff", "done": "列了三个玩法", "next": "选一个往下展开", "choices": ["人生倒带", "平行人生", "反向人生"]})
        self.assertIsNone(itemwork.check_result(self.work, None, self.root)[1])

    def test_an_idea_is_told_not_filed(self):
        self.planned()
        done = {"outcome": "done", "summary": "三个玩法", "sources": ["11-26 例会"], "done_when": [{"item": "列出 3 个玩法", "status": "做到", "where": "正文"}]}
        self.write(done, "## 推荐\n人生倒带\n\n## 选项对比\n| A | B |\n\n## 需要你拍板\n选哪个")
        self.assertIn("不用「推荐 / 选项对比 / 需要你拍板」", itemwork.check_result(self.work, None, self.root)[1])
        self.write(done, "这次交三个玩法。\n\n人生倒带：从结局往回过 [1、5]。\n\n## 来源\n1. 例会")
        self.assertIn("正文不带 [1]、[1、5]", itemwork.check_result(self.work, None, self.root)[1])
        self.write(done, "这次交三个玩法，各一段。\n\n人生倒带：从结局往回过，每一步都看见代价。\n\n## 来源\n- 11-26 例会 [1] 田沐")
        self.assertIsNone(itemwork.check_result(self.work, None, self.root)[1], "numbers in the sources at the end are fine")


class HandBackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.keep = itemwork.record_copy(self.root, "r118")
        self.handed = {"at": "2026-11-30T20:00:00+08:00", "job": "item-r118-a", "driver": "本机 GPT", "version": "v1",
                       "done": "列了三个玩法", "next": "选一个", "choices": ["人生倒带", "平行人生"]}
        (self.keep / "交接.json").write_text(json.dumps(self.handed, ensure_ascii=False), encoding="utf-8")
        self.row = {**BRAINSTORM, "进度": "交给你接着聊", "状态": ["卡住"]}
        snap = patch("agent_matrix.snapshot._snapshot", side_effect=lambda root: {"rows": [self.row]})
        snap.start()
        self.addCleanup(snap.stop)

    def test_handed_back_from_the_page_or_by_that_ai_and_said_in_the_conversation(self):
        said = []
        out = drive.chat_returned(self.root, "r118", by="me", summary="选这个方向：平行人生", reply=lambda root, cmd: said.append(cmd) or True)
        self.assertEqual(out["n"], 118)
        self.assertEqual(said, ["118 + 本人在原对话里聊完了，聊定的是：选这个方向：平行人生"], "back to the AI the way an answer goes")
        back = itemwork.handed_of(self.root, "r118")["returned"]
        self.assertEqual((back["by"], back["summary"]), ("me", "选这个方向：平行人生"))
        line = thread.history(self.root, ["r118"])["r118"]["messages"][-1]
        self.assertEqual((line["from"], line["text"]), ("me", "聊完了，接着做：选这个方向：平行人生"))
        # the AI in the desktop app hands it back (xinxiang back), said as itself
        (self.keep / "交接.json").write_text(json.dumps(self.handed, ensure_ascii=False), encoding="utf-8")
        drive.chat_returned(self.root, "r118", by="ChatGPT", summary="做平行人生，三屏", reply=lambda root, cmd: True)
        line = thread.history(self.root, ["r118"])["r118"]["messages"][-1]
        self.assertEqual((line["from"], line["driver"], line["text"]), ("ai", "ChatGPT", "在原对话里和你聊完了，交回来：做平行人生，三屏"))
        self.row["进度"] = "材料已补，继续做"
        with self.assertRaises(MatrixError):
            drive.chat_returned(self.root, "r118", reply=lambda root, cmd: True)

    def test_handed_back_the_agreed_plan_goes_on_without_another_confirmation(self):
        p, _ = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你", "stop_at": "列出玩法后交给你"}))
        rec = xiaobo.save(self.root, "r118", "v1", p)
        xiaobo.approve(self.root, "r118", xiaobo.plan_revision(rec))
        drive.chat_returned(self.root, "r118", summary="平行人生", reply=lambda root, cmd: True)
        self.assertEqual(xiaobo.status(self.root, "r118", "v2"), "ok", "the owner's hand-back words do not make 小清 rewrite the plan")
        self.assertEqual(xiaobo.plan_of(self.root, "r118")["version"], "v2")
        self.assertEqual(xiaobo.status(self.root, "r118", "v3"), "stale", "only that once: later words are new requirements")

    def test_the_check_after_a_hand_back_reads_the_plan_as_handed_back(self):
        # the check said 「计划要求交本人时标为 handoff」 to a round that rightly finished after the owner handed it back
        p, _ = xiaobo.validate(plan(handoff={"mode": "先做几步再交给你", "stop_at": "列出玩法后交给你"}))
        rec = xiaobo.save(self.root, "r118", "v1", p)
        xiaobo.approve(self.root, "r118", xiaobo.plan_revision(rec))
        (self.keep / "交接.json").write_text(json.dumps({**self.handed, "returned": {"summary": "做平行人生"}, "consumed": "v2"},
                                                         ensure_ascii=False), encoding="utf-8")
        xiaobo.request_check(self.root, "r118", "v2", {"outcome": "done", "summary": "平行人生三屏"})
        with patch.object(drive, "_busy", return_value=False), patch("agent_matrix.workenv.scratch", side_effect=lambda root, *a: Path(root) / "scratch"):
            (self.root / "scratch").mkdir(exist_ok=True)
            job = drive._prepare_check(self.root, Config(), "小清")
        text = (Path(job["folder"]) / "计划.md").read_text(encoding="utf-8")
        self.assertIn("交回时说：做平行人生。", text)
        self.assertNotIn("到这一步就停", text)

    def test_the_next_round_reads_what_was_said_after_the_hand_off(self):
        entries = [{"who": "task", "text": "做：人生模拟器开脑洞", "at": "11-30 19:40"}, {"who": "ai", "text": "三个玩法如下", "at": "11-30 19:59"},
                   {"who": "task", "text": "平行人生更好，展开它", "at": "11-30 20:05"}, {"who": "run", "text": "ls", "at": "11-30 20:06"},
                   {"who": "ai", "text": "好，按平行人生写三屏", "at": "11-30 20:06"}]
        with patch("agent_matrix.sessions.transcript", return_value={"entries": entries}):
            text = itemwork.since_handoff(self.root, Config(), self.handed)
        self.assertNotIn("三个玩法如下", text, "before the hand-off: the AI wrote it itself")
        self.assertIn("本人：平行人生更好，展开它", text)
        self.assertIn("AI：好，按平行人生写三屏", text)
        self.assertNotIn("ls", text)


    def test_what_the_program_sent_there_is_not_the_owners(self):
        """The next round's instructions and a failed check go into the same conversation; reading it back, they are not
        what the owner said (they would come back as the owner's words, twice the rules and the experience)."""
        from agent_matrix import engines
        work = self.root / "work"
        work.mkdir()
        sent = "## 背景\n这一轮的说明：照计划做完三项。\n" + "规矩 " * 300
        engines.note_sent(work, sent)
        entries = [{"who": "task", "text": "平行人生更好，展开它", "at": "11-30 20:05"},
                   {"who": "task", "text": sent[:6000], "at": "11-30 20:10"},
                   {"who": "task", "text": "程序检查没通过：缺验收\n改好 交付.md / 结果.json 再结束。", "at": "11-30 20:20"},
                   {"who": "ai", "text": "已补验收", "at": "11-30 20:21"}]
        with patch("agent_matrix.sessions.transcript", return_value={"entries": entries}):
            text = itemwork.since_handoff(self.root, Config(), self.handed, workdir=work)
        self.assertIn("本人：平行人生更好，展开它", text)
        self.assertNotIn("这一轮的说明", text)
        self.assertNotIn("程序检查没通过", text)
        self.assertIn("AI：已补验收", text)
        self.assertTrue(engines.was_sent(work, "  ## 背景\n这一轮的说明：照计划做完三项。\n" + "规矩 " * 300), "spacing aside, the same prompt")
        self.assertFalse(engines.was_sent(work, "平行人生更好，展开它"))

class ContinueChatTests(unittest.TestCase):
    """「在 X 中接着聊」 opens where it really lands, else the terminal; nothing is said into the conversation."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.apps = self.root / "Applications"
        self.apps.mkdir()
        p = patch.object(sessions, "APPS", self.apps)
        p.start()
        self.addCleanup(p.stop)

    def install(self, *names):
        for n in names:
            (self.apps / f"{n}.app").mkdir()

    def test_the_button_says_where_it_opens(self):
        uuid = "bc38c087-e221-4e3f-a8cf-5138c05587f1"
        self.assertEqual(sessions.open_with("gpt", "01a22c07-4ed4-7182-9a47-2eaedc790269", None), "terminal", "no ChatGPT app: the command line")
        self.install("ChatGPT", "Claude", "Cindy")
        self.assertEqual(sessions.open_with("gpt", "01a22c07-4ed4-7182-9a47-2eaedc790269", None), "chatgpt")
        self.assertEqual(sessions.open_with("claude", uuid, None), "terminal", "Claude.app does not load a command-line conversation")
        self.assertEqual(sessions.open_with("claude", "local_abc-123", None), "claude")
        self.assertEqual(sessions.open_with("other", uuid, "cindy://session/" + uuid), "cindy")
        self.assertEqual(sessions.open_with("other", None, "https://example.org/c/1"), "link")
        self.assertEqual(sessions.open_with("other", "x", None), "")

    def test_a_claude_command_line_conversation_is_resumed_in_its_own_folder(self):
        self.install("Claude")
        folder = self.root / "plan-r118"
        folder.mkdir()
        job = drive._open(self.root, {"id": "plan-r118-a", "kind": "plan", "n": 118, "ref": {"record_id": "r118"}, "folder": str(folder),
                                      "lease_until": (drive.now() + timedelta(minutes=5)).isoformat(), "instructions": "", "output": []}, "本机 Claude")
        sessions.bind(self.root, job["id"], "bc38c087-e221-4e3f-a8cf-5138c05587f1", engine="claude")
        ran = []
        with patch("agent_matrix.workenv.claude_binary", return_value="/usr/local/bin/claude"), \
                patch.object(sessions, "resume_cli", side_effect=lambda *a, **k: ran.append(a)), \
                patch.object(local_sessions, "open_native", side_effect=AssertionError("not the Claude app")):
            out = local_sessions.open_session(self.root, Config(), job["id"], original=True)
        self.assertEqual(out, {"opened": "terminal", "engine": "claude"})
        self.assertEqual(ran, [("/usr/local/bin/claude", ["--resume", "bc38c087-e221-4e3f-a8cf-5138c05587f1"], str(folder))])

    def test_no_permission_to_drive_terminal_it_gets_a_command_file_to_run(self):
        import subprocess
        calls = []

        def run(args, **kw):
            calls.append(args)
            if args[0] == "osascript":
                raise subprocess.CalledProcessError(1, args, stderr=b"Not authorized to send Apple events to Terminal. (-1743)")
            return subprocess.CompletedProcess(args, 0)
        with patch.object(sessions, "_terminal", return_value="terminal"), patch("subprocess.run", run):
            sessions.open_terminal("cd /tmp && claude --resume bc38c087-e221-4e3f-a8cf-5138c05587f1")
        self.assertEqual(calls[-1][:3], ["open", "-a", "Terminal"])
        self.assertTrue(calls[-1][3].endswith(".command"))
        script = Path(calls[-1][3]).read_text()
        Path(calls[-1][3]).unlink()
        self.assertIn("claude --resume bc38c087-e221-4e3f-a8cf-5138c05587f1", script)

    def test_nothing_to_open_it_says_so(self):
        job = drive._open(self.root, {"id": "item-x", "kind": "item", "n": 3, "ref": {"record_id": "r3"}, "folder": str(self.root),
                                      "lease_until": (drive.now() + timedelta(minutes=5)).isoformat(), "instructions": "", "output": []}, "某个 AI")
        with self.assertRaises(MatrixError):
            local_sessions.open_session(self.root, Config(), job["id"], original=True)


if __name__ == "__main__":
    unittest.main()

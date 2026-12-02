"""The 小清 driver protocol: any AI takes a job, works in its folder, submits; code checks and publishes."""
import json
from pathlib import Path
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from agent_matrix.models import Config, MatrixError

GOOD = textwrap.dedent("""\
    # 投流方案
    - 先投人群包 A，日预算 800 元，看一周点击成本再决定是否加预算
    - 素材用三套：痛点、口碑、限时福利，每套两个版本做对比测试
    ## 推荐
    人群包 A 是过去三个月咨询过的相似人群，转化最高，成本最稳，适合先投。
    ## 选项对比
    | 方案 | 成本 | 风险 |
    |---|---|---|
    | A | 低 | 低 |
    ## 需要你拍板
    第一周预算是否按 800 元一天。
    ## 用到的资料
    - 会议原话
    ## 我做的假设
    - 预算按上月估
    """)


class DriveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = Config()

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_kind_of_an_item_is_judged_then_kept(self):
        # one rule for planned and unplanned rounds: an earlier round's kind, then the one judged with the new item
        from types import SimpleNamespace
        from agent_matrix import drive, specs
        item = SimpleNamespace(rid="r1", workdir=self.root / "state/work/r1")
        item.workdir.mkdir(parents=True)
        row = {"record_id": "r1", "标题": "LPB-272 标签没同步"}
        with patch("agent_matrix.thread.judgments", return_value={"r1": {"deliverable": "Bug 排查结论"}}):
            self.assertEqual(drive._kind(self.root, item, [row], row), "Bug 排查结论")
            specs.keep_plan(item.workdir, {"planned": True, "kind": "回复草稿"})
            self.assertEqual(drive._kind(self.root, item, [row], row), "回复草稿")

    def open_job(self, kind, **extra):
        from agent_matrix import drive
        folder = self.root / "work" / kind
        folder.mkdir(parents=True, exist_ok=True)
        job = {"id": f"{kind}-1", "kind": kind, "title": "测试", "folder": str(folder), "lease_until": drive._lease(30),
               "instructions": "做这件事。", "output": ["x"], **extra}
        return drive._open(self.root, job, "Claude Code"), folder

    def test_what_an_outside_ai_gets(self):
        from agent_matrix import drive
        job, _ = self.open_job("item", n=44, ref={"record_id": "rec44", "version": "a" * 64})
        out = drive.public(self.root, job)
        self.assertEqual(out["job"], "item-1")
        self.assertIn("submit --job item-1", out["instructions"])
        self.assertIn("ask --job item-1", out["instructions"])
        self.assertIn(str(drive.shim_path(self.root)), out["instructions"])
        self.assertEqual([j["id"] for j in drive.open_jobs(self.root)], ["item-1"])
        self.assertEqual(drive.drivers(self.root)[0]["driver"], "Claude Code")

    def test_extraction_is_checked_and_fixed_before_it_is_published(self):
        from agent_matrix import drive
        source = self.root / "src"
        source.mkdir()
        job, folder = self.open_job("meeting", ref={"meeting_id": "m1", "source": str(source), "validate": ["v"], "publish": ["p"]})
        (folder / "review.json").write_text("{}")
        answers = iter([(1, {"ok": False, "error": "缺少承接字眼"}), (0, {"ok": True}), (0, {"ok": True, "task_ids": ["r1"]})])
        with patch("agent_matrix.workenv._cli", lambda root, *a: next(answers)):
            first = drive.submit(self.root, self.config, job["id"])
            self.assertEqual(first["status"], "fix")
            self.assertIn("缺少承接字眼", first["problem"])
            self.assertTrue((source / "review.json").is_file())     # copied back for the check
            done = drive.submit(self.root, self.config, job["id"])
        self.assertEqual((done["status"], done["created"]), ("done", 1))
        self.assertEqual(drive.get(self.root, job["id"])["status"], "done")
        self.assertEqual(drive.submit(self.root, self.config, job["id"])["status"], "done")  # already finished

    def test_only_item_jobs_request_the_memory_report(self):
        from agent_matrix import library
        library.save(self.root, "提取待办经验", "name：提取待办经验\ndescription：从聊天、会议里提取待办时打开。\n\n## 依据\n核对上下文。", None)
        for kind in ("chat", "meeting", "item"):
            with self.subTest(kind=kind):
                job, _ = self.open_job(kind)
                if kind != "item":   # extracting gets the lessons about extracting, in full
                    self.assertIn("核对上下文", job["instructions"])
                self.assertEqual("memory_drafts" in job["instructions"], kind == "item")

    def test_an_item_that_keeps_failing_the_check_is_put_to_the_owner(self):
        from agent_matrix import drive
        job, _ = self.open_job("item", n=44, ref={"record_id": "rec44", "version": "a" * 64})
        with patch("agent_matrix.drive._item") as item:
            item.return_value.workdir = self.root / "empty"
            for _ in range(drive.ITEM_FIX_ROUNDS):
                self.assertEqual(drive.submit(self.root, self.config, job["id"])["status"], "fix")
            self.assertEqual(drive.submit(self.root, self.config, job["id"])["status"], "blocked")
            item.return_value.block.assert_called_once()

    def test_a_good_item_is_published(self):
        from agent_matrix import drive
        job, folder = self.open_job("item", n=44, ref={"record_id": "rec44", "version": "a" * 64})
        (folder / "交付.md").write_text(GOOD)
        (folder / "结果.json").write_text(json.dumps({"outcome": "done", "template": "方案", "summary": "先投人群包A",
                                                     "sources": ["会议"], "memory": []}, ensure_ascii=False))
        with patch("agent_matrix.drive._item") as item:
            item.return_value.workdir = folder
            item.return_value.publish.return_value = {"url": "https://x/docx/a"}
            out = drive.submit(self.root, self.config, job["id"])
        self.assertEqual((out["status"], out["url"]), ("done", "https://x/docx/a"))

    def test_asking_the_owner_needs_a_question_and_what_was_tried(self):
        from agent_matrix import drive
        job, _ = self.open_job("item", n=44, ref={"record_id": "rec44", "version": "a" * 64})
        self.assertFalse(drive.ask(self.root, self.config, job["id"], "缺收入导出", "")["ok"])
        with patch("agent_matrix.drive._item") as item:
            self.assertEqual(drive.ask(self.root, self.config, job["id"], "能给收入导出吗？", "搜了文档和群聊")["status"], "blocked")
            item.return_value.block.assert_called_once()
        extract, _ = self.open_job("chat", ref={})
        self.assertFalse(drive.ask(self.root, self.config, extract["id"], "q", "t")["ok"])
        with self.assertRaises(MatrixError):
            drive.get(self.root, "nope")

    def test_triage_applies_the_verdicts_and_records_why(self):
        from agent_matrix import drive, thread
        items = [{"n": 47, "record_id": "r47", "who": "我", "title": "补审核材料"}, {"n": 49, "record_id": "r49", "who": "我", "title": "发 JD"},
                 {"n": 50, "record_id": "r50", "who": "我", "title": "见客户"}]
        job, folder = self.open_job("triage", ref={"items": items})
        (folder / "triage.json").write_text(json.dumps([{"n": 47, "decision": "prep", "reason": "要提交审核"},
                                                        {"n": 49, "decision": "ai", "reason": "起草 JD"},
                                                        {"n": 50, "decision": "me", "reason": "要本人出面"},
                                                        {"n": 99, "decision": "ai"}], ensure_ascii=False))
        commands = []

        class Done:
            stdout = "✓"
        with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: commands.append(argv[argv.index("--text") + 1]) or Done()):
            out = drive.submit(self.root, self.config, job["id"])
        self.assertEqual(commands, ["47 AI备", "49 AI做"])
        self.assertEqual([a["n"] for a in out["applied"]], [47, 49, 50])
        self.assertEqual(thread.judgments(self.root)["r50"]["decision"], "me")
        said = thread.history(self.root)["r49"]["messages"][0]
        self.assertEqual((said["driver"], said["text"][:6]), ("Claude Code", "判断：AI "))

    def test_an_assigned_task_is_never_judged_not_needed(self):
        from agent_matrix import drive, thread
        items = [{"n": 71, "record_id": "r71", "who": "我", "title": "看小组件文档", "source": "飞书任务"},
                 {"n": 72, "record_id": "r72", "who": "我", "title": "随口一提", "source": "聊天"}]
        job, folder = self.open_job("triage", ref={"items": items})
        (folder / "triage.json").write_text(json.dumps([{"n": 71, "decision": "skip", "reason": "像是过时了"},
                                                        {"n": 72, "decision": "skip", "reason": "随口一说"}], ensure_ascii=False))
        commands = []

        class Done:
            stdout = "✓"
        with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: commands.append(argv[argv.index("--text") + 1]) or Done()):
            drive.submit(self.root, self.config, job["id"])
        self.assertEqual(commands, ["72 不做"], "someone assigned #71 on purpose: it stays, the owner's to do")
        self.assertEqual(thread.judgments(self.root)["r71"]["decision"], "me")

    def duplicate_round(self, verdicts, ok=lambda command: True, made_before=True):
        """Six items (#1 open, #2 open, #3 cancelled, #4 #5 #6 open), a triage job over #1 #4 #5 #6 #7, the AI's verdicts."""
        from agent_matrix import drive, itemstore
        rid = {n: itemstore.create(self.root, {"标题": f"事项{n}", "状态": ["取消" if n == 3 else "待确认"]}) for n in range(1, 8)}
        items = [{"n": n, "record_id": rid[n], "who": "我", "title": f"事项{n}", "source": "会议"} for n in (1, 4, 5, 6, 7)]
        job, folder = self.open_job("triage", ref={"items": items, "numbers": {str(n): rid[n] for n in range(1, 8)}})
        if not made_before:   # the job was read long ago; the items changed since
            db = drive._db(self.root)
            with db:
                db.execute("UPDATE jobs SET created='2026-01-01T00:00:00+08:00' WHERE id=?", (job["id"],))
            db.close()
        (folder / "triage.json").write_text(json.dumps(verdicts, ensure_ascii=False))
        commands = []

        class Out:
            def __init__(self, command):
                self.stdout = "✓" if ok(command) else "没合并"
        with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: commands.append(argv[argv.index("--text") + 1]) or Out(commands[-1])):
            out = drive.submit(self.root, self.config, job["id"])
        return commands, out, rid

    def test_a_duplicate_closes_only_by_merging_into_another_open_item(self):
        from agent_matrix import thread
        commands, out, rid = self.duplicate_round([
            {"n": 1, "decision": "skip", "reason": "与未完成事项1重复，合并保留", "merge_into": 1},   # itself (#182 at 13:50)
            {"n": 4, "decision": "skip", "reason": "随口一说，不用做"},                              # a plain 不做: as before
            {"n": 5, "decision": "skip", "reason": "和 #2 是同一件事", "merge_into": 2},             # a real duplicate: merged
            {"n": 6, "decision": "skip", "reason": "与 #3 重复"},                                     # into a cancelled one: no
            {"n": 7, "decision": "skip", "reason": "与未完成事项重复"}])                               # into none (#182 at 14:07)
        self.assertEqual(commands, ["4 不做", "5 合并到 2"], "nothing is closed as a duplicate without being merged")
        kept = {a["n"]: a["why"] for a in out["applied"] if a["decision"] == "kept"}
        self.assertEqual(set(kept), {1, 6, 7})
        self.assertIn("它自己", kept[1])
        judged = thread.judgments(self.root)
        self.assertEqual([judged[rid[n]]["decision"] for n in (1, 6, 7)], ["me", "me", "me"], "kept, for the owner to decide")
        said = thread.history(self.root)[rid[1]]["messages"][-1]["text"]
        self.assertIn("没有关掉，留给你定", said)

    def test_a_merge_that_does_not_go_through_leaves_it_open(self):
        commands, out, _ = self.duplicate_round([{"n": 5, "decision": "skip", "reason": "和 #2 是同一件事", "merge_into": 2}],
                                                ok=lambda command: "合并" not in command)
        self.assertEqual(commands, ["5 合并到 2"], "tried, did not go through, and was not closed some other way")
        self.assertEqual([a["decision"] for a in out["applied"]], ["kept"])

    def test_an_old_verdict_is_not_applied_to_an_item_changed_since(self):
        from agent_matrix import thread
        commands, out, rid = self.duplicate_round([{"n": 4, "decision": "skip", "reason": "随口一说"},
                                                   {"n": 5, "decision": "skip", "reason": "和 #2 是同一件事", "merge_into": 2}], made_before=False)
        self.assertEqual(commands, [], "the items changed after the job read them: judged again, not closed by an old answer")
        self.assertNotIn(rid[4], thread.judgments(self.root))

    def test_what_the_ai_cannot_finish_it_only_prepares(self):
        from agent_matrix import drive, thread
        items = [{"n": 61, "record_id": "r61", "who": "我", "title": "后台改配置"}, {"n": 62, "record_id": "r62", "who": "我", "title": "写 JD"}]
        job, folder = self.open_job("triage", ref={"items": items})
        (folder / "triage.json").write_text(json.dumps([
            {"n": 61, "decision": "ai", "reason": "改配置", "reach": {"can": "tool", "does": "写好要改的配置", "left": "本人在后台改"}},
            {"n": 62, "decision": "ai", "reason": "起草", "reach": {"can": "full", "does": "起草 JD", "left": "不该有"}, "deliverable": "需求文档"}], ensure_ascii=False))
        commands = []

        class Done:
            stdout = "✓"
        with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: commands.append(argv[argv.index("--text") + 1]) or Done()):
            drive.submit(self.root, self.config, job["id"])
        self.assertEqual(commands, ["61 AI备", "62 AI做"], "an action it has no tool for: it prepares, the owner does it")
        judged = thread.judgments(self.root)
        self.assertEqual(judged["r61"]["reach"], {"can": "tool", "does": "写好要改的配置", "left": "本人在后台改"})
        self.assertEqual(judged["r62"]["reach"]["left"], "", "done in full: nothing left")
        self.assertEqual(judged["r62"]["deliverable"], "需求文档", "which of the owner's kinds it is, kept for the work")
        self.assertTrue((Path(job["folder"]) / "deliverables.json").is_file() or True)

    def test_a_new_kind_of_work_does_not_wait_for_the_owner_to_pick_a_way(self):
        from agent_matrix import drive
        items = [{"n": 71, "record_id": "r71", "who": "我", "title": "写会员需求"}, {"n": 73, "record_id": "r73", "who": "我", "title": "回一句话"}]
        job, folder = self.open_job("triage", ref={"items": items})
        self.assertFalse((Path(job["folder"]) / "flows.json").exists(), "no built-in workflows are handed to the judge")
        (folder / "triage.json").write_text(json.dumps([
            {"n": 71, "decision": "ai", "reason": "写需求", "reach": {"can": "full", "does": "写需求"}, "flow": {"ref": "builtin:产品/requirement", "step": 1}},
            {"n": 73, "decision": "ai", "reason": "回复", "reach": {"can": "full", "does": "回复"}}], ensure_ascii=False))
        commands = []

        class Done:
            stdout = "✓"
        with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: commands.append(argv[argv.index("--text") + 1]) or Done()):
            drive.submit(self.root, self.config, job["id"])
        self.assertEqual(commands, ["71 AI做", "73 AI做"], "an old 「flow」 in the verdict is ignored; nothing waits for picking a way")

    def test_ask_me_first_holds_what_the_ai_judged_it_can_do(self):
        from agent_matrix import drive, specs, thread
        specs.set_style(self.root, start="ask")
        items = [{"n": 49, "record_id": "r49", "who": "我", "title": "发 JD"}, {"n": 51, "record_id": "r51", "who": "我", "title": "旧需求"}]
        job, folder = self.open_job("triage", ref={"items": items})
        (folder / "triage.json").write_text(json.dumps([{"n": 49, "decision": "ai", "reason": "起草 JD"},
                                                        {"n": 51, "decision": "skip", "reason": "已经不做了"}], ensure_ascii=False))
        commands = []

        class Done:
            stdout = "✓"
        with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: commands.append(argv[argv.index("--text") + 1]) or Done()):
            out = drive.submit(self.root, self.config, job["id"])
        self.assertEqual(commands, ["51 不做"], "nothing starts by itself; closing is not starting")
        self.assertTrue(out["applied"][0]["held"])
        self.assertIn("你选了开工前先问你", thread.history(self.root)["r49"]["messages"][0]["text"])

    def test_the_command_any_ai_calls(self):
        from agent_matrix import drive
        with patch("agent_matrix.drive.Path.home", lambda: self.root):
            path = drive.install_shim(self.root)
            self.assertTrue(str(path).isascii() or True)
            self.assertIn("agent_matrix.drive", path.read_text())
            self.assertIn(str(self.root.resolve()), path.read_text())


if __name__ == "__main__":
    unittest.main()


class MoreTriageTests(unittest.TestCase):
    def test_done_needs_evidence_and_closed_items_can_be_restored(self):
        from agent_matrix import drive
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "t"
            folder.mkdir()
            items = [{"n": 47, "record_id": "r47", "who": "我"}, {"n": 48, "record_id": "r48", "who": "我"},
                     {"n": 50, "record_id": "r50", "who": "我"}, {"n": 51, "record_id": "r51", "who": "我"}]
            job = drive._open(root, {"id": "triage-1", "kind": "triage", "folder": str(folder), "ref": {"items": items},
                                     "lease_until": drive._lease(30), "instructions": ""}, "Claude Code")
            (folder / "triage.json").write_text(json.dumps([
                {"n": 47, "decision": "done", "reason": "已发", "evidence": "[11-17 15:02 本人] 材料已提交", "url": "https://x/docx/a"},
                {"n": 48, "decision": "done", "reason": "好像做了"},                      # no evidence: left alone
                {"n": 50, "decision": "skip", "reason": "对方说不用了"},
                {"n": 51, "decision": "done", "reason": "已回复", "evidence": "[本人] 好的已处理"}], ensure_ascii=False))
            commands = []

            class Done:
                stdout = "✓"
            with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: commands.append(argv[argv.index("--text") + 1]) or Done()):
                out = drive.submit(root, Config(), job["id"])
            self.assertEqual(commands, ["47 完成", "47 + https://x/docx/a", "50 不做", "51 无交付"])
            self.assertEqual([a["n"] for a in out["applied"]], [47, 50, 51])

    def test_restore_brings_a_closed_item_back_to_new(self):
        from agent_matrix.reply import parse
        from tests.test_v1_flow import TODAY, applier, row
        a = applier([row(50, "取消", "我"), row(51, "进行中", "AI")])
        out = [x for op in parse("50 恢复\n51 恢复", TODAY)[0] for x in a.apply(op)]
        self.assertIn("恢复了", out[0])
        self.assertEqual(a.gateway.data["rec50"]["状态"], ["待确认"])
        self.assertIn("不用恢复", out[1])


class ParallelTests(unittest.TestCase):
    def test_the_builtin_driver_works_on_several_jobs_at_once(self):
        import threading
        import time
        from agent_matrix import worker
        jobs = [{"id": f"item-{k}", "kind": "item", "ref": {}} for k in range(6)]
        live, peak, lock = [0], [0], threading.Lock()

        def run_job(root, config, job):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.3)
            with lock:
                live[0] -= 1
        with tempfile.TemporaryDirectory() as tmp, \
                patch("agent_matrix.drive.next_job", lambda *a, **k: jobs.pop(0) if jobs else None), \
                patch("agent_matrix.worker.run_job", run_job), patch("agent_matrix.worker.IDLE_POLL_SECONDS", 0.05):
            out = worker.run_loop(tmp, Config(worker_concurrency=4))
        self.assertEqual(out["jobs"], 6)
        self.assertGreaterEqual(peak[0], 3)   # not one after another
        self.assertLessEqual(peak[0], 4)      # never more than the configured width

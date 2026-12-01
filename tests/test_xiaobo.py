"""小清：每件交给 AI 的事先由它归档、写计划；计划由代码逐项检查；先给本人看的等本人点头；写不出就照旧做。
它只用本机已经装好的技能，只看本人允许的文件夹。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import xiaobo
from agent_matrix.models import Config


BRIEF = {"background": "11-26 例会上田沐说第三阶段直接做项目太难，可以先做思想实验，交给小麦和奕菲开开脑洞。",
         "deliver": "本周带一个能讲清的玩法想法去讨论，不用原型。", "status": "还没开始。", "gaps": ["还没有想法"]}


def good_plan(**over):
    plan = {"brief": dict(BRIEF), "project": {"name": "人生模拟器", "kind": "项目", "sure": "高", "why": ""}, "tier": "计划后直接做",
            "goal": "定下第三阶段玩法", "reader": "本人和设计同事", "done_when": ["写清第三阶段为什么做", "出 3 屏原型"],
            "basis": [{"text": "要用前两阶段的经历", "from": "#118 退回意见 11-27"}], "assumptions": ["原型做成本地 HTML"],
            "steps": ["读项目文件夹的 README", "写玩法说明", "对照 done_when 自查"], "skills": [], "folders": [], "links": [], "question": "",
            "handoff": {"mode": "后台做完"}, "kind": "文档"}
    plan.update(over)
    return plan


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_concurrent_project_cache_writers_publish_complete_files(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, local

        path = self.root / "本机项目.json"
        ready = Barrier(2)
        replace = Path.replace
        writer = local()

        def publish(source, target):
            if not getattr(writer, "started", False):
                writer.started = True
                ready.wait(timeout=5)
            return replace(source, target)

        values = [json.dumps({"folders": [str(n)]}) for n in range(2)]
        with patch.object(Path, "replace", publish), ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda value: xiaobo._write(path, value), values))
        self.assertIn(path.read_text(), values)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_windows_cache_publish_retries_a_transient_sharing_error(self):
        path = self.root / "cache.json"
        denied = PermissionError("file in use")
        denied.winerror = 32
        replace = Path.replace
        attempts = []

        def publish(source, target):
            attempts.append(source)
            if len(attempts) == 1:
                raise denied
            return replace(source, target)

        with patch.object(Path, "replace", publish):
            xiaobo._write(path, "new")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(path.read_text(), "new")
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_a_good_plan_passes_and_a_vague_one_is_sent_back_with_what_to_fix(self):
        plan, problems = xiaobo.validate(good_plan())
        self.assertEqual(problems, [])
        self.assertEqual(plan["done_when"], ["写清第三阶段为什么做", "出 3 屏原型"])
        _, problems = xiaobo.validate(good_plan(project={"name": "", "kind": "部门", "sure": "低"}, tier="随便", goal="", reader="",
                                                done_when=[], steps=[], basis=[{"text": "会上说要原型", "from": ""}]))
        text = "；".join(problems)
        for part in ("project.name", "project.kind", "为什么拿不准", "tier", "goal", "reader", "done_when", "steps", "没写出处"):
            self.assertIn(part, text)

    def test_the_brief_comes_first_and_says_why_what_where_and_what_is_missing(self):
        _, problems = xiaobo.validate(good_plan(brief={"background": "", "deliver": "", "status": ""}))
        text = "；".join(problems)
        for part in ("brief.background", "brief.deliver", "brief.status"):
            self.assertIn(part, text)
        plan, problems = xiaobo.validate(good_plan(brief={**BRIEF, "material": {"url": "https://x.feishu.cn/docx/a", "title": "我的草稿", "who": "本人"}}))
        self.assertEqual(problems, [])
        text = xiaobo.render(plan)   # one page: what to do, why, what is known (with where from), what the owner decides
        order = [text.index(h) for h in ("## 要做什么", "## 为什么", "## 已经知道什么", "## 要本人定什么", "## 做到这些才算完", "## 怎么做")]
        self.assertEqual(order, sorted(order))
        for part in ("本周带一个能讲清的玩法想法", "- 还缺：还没有想法", "- 现在到哪：还没开始", "[我的草稿](https://x.feishu.cn/docx/a)（本人）",
                     "- 要用前两阶段的经历（出处：#118 退回意见 11-27）", "先这样假设（不对本人会说）：原型做成本地 HTML", "走哪条路：后台做完"):
            self.assertIn(part, text)
        self.assertLess(len(text), 1500)
        _, problems = xiaobo.validate(good_plan(brief={**BRIEF, "material": {"url": "~/a.md"}}))
        self.assertTrue(any("material.url" in p for p in problems))

    def test_reference_edit_is_scoped_to_the_displayed_plan_revision(self):
        original = {"url": "https://docs.example/original", "title": "初稿", "who": "本人"}
        plan, _ = xiaobo.validate(good_plan(brief={**BRIEF, "material": original}))
        old = xiaobo.save(self.root, "r1", "v1", plan)
        rev = xiaobo.plan_revision(old)
        for bad in (None, "file:///tmp/test", "https://"):
            with self.assertRaises(ValueError):
                xiaobo.change_reference(self.root, "r1", rev, bad)
        self.assertEqual(xiaobo.plan_of(self.root, "r1"), old)
        replacement = "https://docs.example/revised"
        xiaobo.change_reference(self.root, "r1", rev, replacement)
        current = xiaobo.plan_of(self.root, "r1")
        self.assertEqual(current["plan"]["brief"]["material"]["url"], replacement)
        self.assertEqual(current["state"], old["state"])
        with self.assertRaisesRegex(ValueError, "计划已更新"):
            xiaobo.change_reference(self.root, "r1", rev, "")
        xiaobo.change_reference(self.root, "r1", xiaobo.plan_revision(current), "")
        self.assertIsNone(xiaobo.plan_of(self.root, "r1")["plan"]["brief"]["material"])

    def test_the_owners_own_item_gets_only_a_brief(self):
        plan, problems = xiaobo.validate({"brief": BRIEF, "project": {"name": "人生模拟器", "kind": "项目"}}, owner=True)
        self.assertEqual(problems, [])
        self.assertTrue(plan["owner"])
        self.assertNotIn("小清的计划", xiaobo.render(plan))
        self.assertEqual(xiaobo.save(self.root, "r9", "v1", plan)["state"], "ok", "nothing to approve: the owner does it")
        xiaobo.watch(self.root, "r9")
        self.assertIn("r9", xiaobo.watching(self.root))
        a, b = xiaobo.owner_version({"标题": "x", "进度": "1"}), xiaobo.owner_version({"标题": "x", "进度": "2", "交付物链接": "https://a"})
        self.assertEqual(a, b, "our own writes (progress, the deliverable link) do not make it look again")
        self.assertNotEqual(a, xiaobo.owner_version({"标题": "x", "退回意见": "不对"}))
        xiaobo.unwatch(self.root, "r9")
        self.assertEqual(xiaobo.watching(self.root), {})

    def test_only_installed_skills_and_allowed_folders(self):
        skills = [{"name": "writing-prds", "path": "/x/SKILL.md"}]
        folder = self.root / "proj"
        folder.mkdir()
        _, problems = xiaobo.validate(good_plan(skills=["writing-prds", "made-up"], folders=[str(folder)]), skills=skills,
                                      folders_ok=lambda f: False)
        self.assertTrue(any("made-up" in p for p in problems))
        self.assertTrue(any("不在本人允许的范围" in p for p in problems))
        plan, problems = xiaobo.validate(good_plan(skills=["writing-prds"], folders=[str(folder)]), skills=skills, folders_ok=lambda f: True)
        self.assertEqual(problems, [])
        self.assertIn("writing-prds：`/x/SKILL.md`", xiaobo.render(plan, skills))

    def test_what_the_owner_should_see_first_waits_and_new_words_make_it_stale(self):
        self.assertEqual(xiaobo.status(self.root, "r1", "v1"), "none")
        xiaobo.save(self.root, "r1", "v1", xiaobo.validate(good_plan())[0])
        self.assertFalse(xiaobo.ready(self.root, "r1", "v1"), 'even a simple new plan waits for confirmation')
        xiaobo.save(self.root, "r2", "v1", xiaobo.validate(good_plan(tier="先给你看"))[0])
        self.assertEqual(xiaobo.status(self.root, "r2", "v1"), "waiting")
        self.assertFalse(xiaobo.ready(self.root, "r2", "v1"))
        xiaobo.save(self.root, "r3", "v1", xiaobo.validate(good_plan(question="第三阶段要不要付费？"))[0])
        self.assertEqual(xiaobo.status(self.root, "r3", "v1"), "waiting", "a question only the owner can answer waits too")
        xiaobo.approve(self.root, "r2")
        self.assertTrue(xiaobo.ready(self.root, "r2", "v1"))
        self.assertEqual(xiaobo.status(self.root, "r2", "v2"), "stale", "the owner added something: the plan is written again")
        self.assertTrue(xiaobo.needs(self.root, "r2", "v2"))
        xiaobo.skip(self.root, "r4", "v1", "写不出")
        self.assertFalse(xiaobo.ready(self.root, "r4", "v1"), "a failed plan cannot authorize execution")

    def test_a_renamed_agents_file_is_brought_up_to_date(self):
        # the product was renamed 小波/心响 → 小清/超级清单; an AGENTS.md written under the old name must self-heal,
        # or the butler keeps calling itself the old name
        home = xiaobo.home(self.root)
        (home / "AGENTS.md").write_text("# 小波\n\n你是小波，心响里的管家。本人加的一句规矩。", encoding="utf-8")
        text = (xiaobo.home(self.root) / "AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("小波", text)
        self.assertNotIn("心响", text)
        self.assertIn("你是小清，超级清单里的管家", text)
        self.assertIn("本人加的一句规矩", text, "the owner's own additions are kept")

    def test_a_dossier_keeps_the_version_before(self):
        xiaobo.write_dossier(self.root, "人生模拟器", "项目", "# 人生模拟器\n观己里的玩法")
        xiaobo.write_dossier(self.root, "人生模拟器", "项目", "# 人生模拟器\n观己里的玩法，第三阶段在做")
        (one,) = xiaobo.dossiers(self.root)
        self.assertEqual((one["name"], one["kind"]), ("人生模拟器", "项目"))
        self.assertIn("第三阶段", one["summary"])
        history = list((xiaobo.home(self.root) / "档案" / ".history" / "人生模拟器").glob("*.md"))
        self.assertEqual(len(history), 1)
        self.assertTrue((xiaobo.home(self.root) / "AGENTS.md").is_file(), "小清's own rules are in its workspace")


class LocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir(parents=True)
        p = patch("pathlib.Path.home", return_value=self.home)
        p.start()
        self.addCleanup(p.stop)

    def skill(self, base, name, desc):
        d = self.home / base / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n# {name}\n", encoding="utf-8")

    def test_skills_already_installed_are_found_and_used_as_they_are(self):
        self.skill(".claude/skills", "writing-prds", "写需求文档")
        self.skill(".agents/skills", "writing-prds", "写需求文档")
        self.skill(".codex/skills", "humanizer-zh", "去掉 AI 腔")
        self.skill(".claude/plugins/cache/x/skills", "pptx", "做演示稿")
        found = {s["name"]: s for s in xiaobo.installed_skills()}
        self.assertEqual(sorted(found), ["humanizer-zh", "pptx", "writing-prds"])
        self.assertEqual(found["writing-prds"]["where"], ["Claude", "通用"], "one skill seen by two AIs is listed once")
        self.assertEqual(found["humanizer-zh"]["description"], "去掉 AI 腔")

    def test_only_conversations_in_the_folders_the_owner_allowed(self):
        mine, other = self.home / "Desktop" / "01 项目", self.home / "secret"
        mine.mkdir(parents=True)
        other.mkdir(parents=True)
        xiaobo.set_folders(self.root, [str(mine)])
        for folder, text in ((mine, "人生模拟器第三阶段怎么做"), (other, "私事")):
            d = self.home / ".claude" / "projects" / xiaobo._encoded(str(folder))
            d.mkdir(parents=True, exist_ok=True)
            (d / "s.jsonl").write_text(json.dumps({"type": "user", "message": {"role": "user", "content": text}}, ensure_ascii=False) + "\n", encoding="utf-8")
        codex = self.home / ".codex" / "sessions" / "2026" / "11" / "26"
        codex.mkdir(parents=True)
        (codex / "a.jsonl").write_text(json.dumps({"type": "session_meta", "payload": {"cwd": str(mine / "app")}}) + "\n" +
                                       json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user",
                                                   "content": [{"type": "input_text", "text": "给第二阶段加路径选择"}]}}, ensure_ascii=False) + "\n", encoding="utf-8")
        got = xiaobo.sessions(self.root)
        self.assertEqual(sorted((s["ai"], s["first"]) for s in got), [("Claude Code", "人生模拟器第三阶段怎么做"), ("Codex", "给第二阶段加路径选择")])
        self.assertTrue(xiaobo.allowed(self.root, mine / "app"))
        self.assertFalse(xiaobo.allowed(self.root, other))
        xiaobo.set_folders(self.root, [])
        self.assertEqual(xiaobo.sessions(self.root), [], "nothing picked: nothing read")


class AllowAllTests(unittest.TestCase):
    """新手引导里一次全部允许：小清只读本人的项目文件夹和本人与其它 AI 的全部对话；收回以后一概不看。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir(parents=True)
        for p in (patch("pathlib.Path.home", return_value=self.home),
                  patch("agent_matrix.discover.scan", return_value={"projects": [{"path": str(self.home / "Desktop" / "人生模拟器")}]})):
            p.start()
            self.addCleanup(p.stop)
        project = self.home / "Desktop" / "01 项目"
        project.mkdir(parents=True)
        d = self.home / ".claude" / "projects" / xiaobo._encoded(str(project))
        d.mkdir(parents=True)
        for k in range(3):
            (d / f"s{k}.jsonl").write_text(json.dumps({"type": "user", "cwd": str(project), "message": {"role": "user", "content": f"人生模拟器第{k}阶段"}},
                                                       ensure_ascii=False) + "\n", encoding="utf-8")
        mine = self.home / ".claude" / "projects" / "-Users-x--agent-matrix-w1-rec1"
        mine.mkdir(parents=True)
        (mine / "a.jsonl").write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "小清自己的活"}}, ensure_ascii=False), encoding="utf-8")
        self.project = project

    def test_everything_once_allowed_and_nothing_once_taken_back(self):
        self.assertFalse(xiaobo.allowed(self.root, self.project))
        self.assertEqual((xiaobo.sessions(self.root), xiaobo.session_dirs(self.root)), ([], []))
        xiaobo.set_access(self.root, True)
        self.assertTrue(xiaobo.allowed(self.root, self.project))
        self.assertFalse(xiaobo.allowed(self.root, self.home / ".agent-matrix" / "w1"), "小清's own work folders are not the owner's")
        self.assertEqual(len(xiaobo.sessions(self.root)), 3, "小清's own runs are left out")
        (g,) = [x for x in xiaobo.session_dirs(self.root) if x["ai"] == "Claude Code"]
        self.assertEqual((g["count"], g["folder"]), (3, str(self.project)))
        self.assertIn(str(self.home / "Desktop" / "人生模拟器"), xiaobo.folders(self.root), "the projects found here are in reach")
        xiaobo.set_access(self.root, False)
        self.assertEqual(xiaobo.sessions(self.root), [])


class PlanJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def open_plan(self, rid="r9", **ref):
        from agent_matrix import drive
        folder = self.root / "work" / "plan"
        folder.mkdir(parents=True, exist_ok=True)
        job = {"id": "plan-1", "kind": "plan", "title": "小清写计划", "n": 9, "folder": str(folder), "lease_until": drive._lease(30),
               "instructions": "写计划", "output": ["计划.json"], "ref": {"record_id": rid, "version": "v1", **ref}}
        return drive._open(self.root, job, "Claude Code"), folder

    def submit(self, job, plan):
        from agent_matrix import drive
        (Path(job["folder"]) / "计划.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        with patch("agent_matrix.workenv.kick"):
            return drive.submit(self.root, Config(), job["id"])

    def test_a_plan_to_look_at_first_waits_and_tells_the_owner(self):
        from agent_matrix import inbox, thread
        job, _ = self.open_plan()
        out = self.submit(job, {**good_plan(tier="先给你看"), "dossier": "# 人生模拟器\n观己里的玩法"})
        self.assertEqual((out["status"], out["state"]), ("done", "waiting"))
        self.assertEqual(xiaobo.status(self.root, "r9", "v1"), "waiting")
        self.assertIn("等你看一眼", inbox.messages(self.root)[0]["title"])
        self.assertIn("计划写好了", thread.history(self.root)["r9"]["messages"][-1]["text"])
        self.assertEqual([d["name"] for d in xiaobo.dossiers(self.root)], ["人生模拟器"], "what it learned about the project is kept")

    def test_a_vague_plan_is_sent_back_and_after_two_tries_the_item_goes_on_as_before(self):
        job, _ = self.open_plan()
        bad = good_plan(done_when=[])
        self.assertEqual(self.submit(job, bad)["status"], "fix")
        self.assertEqual(self.submit(job, bad)["status"], "fix")
        out = self.submit(job, bad)
        self.assertTrue(out.get("skipped"))
        self.assertFalse(xiaobo.ready(self.root, "r9", "v1"))

    def test_the_owners_own_item_says_where_it_stands_and_points_at_the_real_material(self):
        from agent_matrix import drive, inbox, thread
        rows = [{"record_id": "r9", "编号": 9, "标题": "人生模拟器开脑洞", "状态": ["进行中"], "执行方": ["我"], "交付物链接": "https://x/old"},
                {"record_id": "r8", "编号": 8, "标题": "早办完的", "状态": ["完成"], "执行方": ["我"]}]
        xiaobo.watch(self.root, "r9")
        xiaobo.watch(self.root, "r8")
        with patch("agent_matrix.snapshot._snapshot", lambda root: {"rows": rows}):
            wanted = drive._owner_briefs_wanted(self.root)
            self.assertEqual([w[0] for w in wanted], ["r9"])
            self.assertNotIn("r8", xiaobo.watching(self.root), "done: nothing to watch")
            job, _ = self.open_plan(owner=True, version=wanted[0][1])
            commands = []
            with patch("agent_matrix.drive._reply_command", lambda root, c: commands.append(c) or True):
                out = self.submit(job, {"brief": {**BRIEF, "status": "本人在飞书写了一版草稿，写到第二个玩法。",
                                                  "material": {"url": "https://x/mine", "title": "我的开脑洞草稿", "who": "本人"},
                                                  "gaps": ["第二个玩法没写完", "没说用户带走什么"]},
                                        "project": {"name": "人生模拟器", "kind": "项目"}})
        self.assertTrue(out.get("owner"), out)
        self.assertEqual(commands, ["9 交付链接 https://x/mine"], "the deliverable is the owner's own material, not a new document of ours")
        said = thread.history(self.root)["r9"]["messages"][-1]["text"]
        for part in ("小清看过进度：本人在飞书写了一版草稿", "还缺：第二个玩法没写完；没说用户带走什么", "交付链接换成了你要交的那份：我的开脑洞草稿"):
            self.assertIn(part, said)
        self.assertIn("还缺", inbox.messages(self.root)[0]["title"])
        self.assertFalse(xiaobo.needs(self.root, "r9", wanted[0][1]), "looked at: not again until the item changes")

    def test_accepted_plan_can_require_a_single_short_line(self):
        from agent_matrix.itemwork import check_result
        work = self.root / "r7"
        work.mkdir()
        plan, _ = xiaobo.validate(good_plan(done_when=["只交一句开门提示。"]))
        xiaobo.approve(self.root, "r7", xiaobo.plan_revision(xiaobo.save(self.root, "r7", "v1", plan)))
        result = {"outcome": "done", "summary": "开门提示", "sources": ["任务单"], "done_when": [
            {"item": "只交一句开门提示", "status": "做到", "where": "交付.md 第一行"}]}
        write = lambda doc, res: ((work / "交付.md").write_text(doc, encoding="utf-8"),
                                  (work / "结果.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8"))
        write("白桦书店每天九点开门", result)
        self.assertIsNone(check_result(work, None, self.root)[1])
        write("白桦书店每天九点开门", {k: v for k, v in result.items() if k != "done_when"})
        self.assertIsNotNone(check_result(work, None, self.root)[1], "each of the plan's 「做到这些才算完」 answered")
        write("## ** **", result)
        self.assertIsNotNone(check_result(work, None, self.root)[1])

    def test_the_planned_item_reads_the_brief_then_the_core_then_only_its_kind(self):
        from agent_matrix.itemwork import MEMORY_GUIDE, planned_prompt
        work = self.root / "w"
        work.mkdir()
        plan, _ = xiaobo.validate(good_plan())
        text = planned_prompt(self.root, {"编号": 118, "标题": "人生模拟器开脑洞"}, xiaobo.render(plan), work, "想法")
        for part in ("## 要做什么", "## 为什么", "## 已经知道什么", "## 做到这些才算完", "出 3 屏原型"):
            self.assertIn(part, text)
        self.assertLess(text.index("## 要做什么"), text.index("## 要交出什么"), "the brief is what it reads first")
        self.assertIn("结果.json", text, "how to hand in stays")
        self.assertIn("这类事：想法", text)
        self.assertLess(len(text), 5000, "short: the brief is what matters")
        for noise in ("改代码", "Playwright", "memory_drafts 是草稿数组", "| `append` |"):
            self.assertNotIn(noise, text, "other kinds' rules and the memory-draft rules stay out")
        self.assertIn("| `append` |", (work / MEMORY_GUIDE).read_text(encoding="utf-8"), "read only when it needs them")
        self.assertEqual((work / "计划.md").read_text(encoding="utf-8"), xiaobo.render(plan))
        self.assertTrue((work / "计划.md").is_file())


class CheckTests(unittest.TestCase):
    """交回来先由小清核对：过了才交本人；没过发回原来的 AI 改，最多两轮；两轮还不过，带着问题交本人。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        plan, _ = xiaobo.validate(good_plan())
        xiaobo.save(self.root, "r5", "v1", plan)
        xiaobo.approve(self.root, "r5")

    def test_each_point_of_the_plan_is_answered_with_where(self):
        plan = xiaobo.plan_of(self.root, "r5")["plan"]
        self.assertIn("结果.json 要加 done_when", xiaobo.evidence_problem(plan, {}))
        half = {"done_when": [{"item": "写清第三阶段为什么做", "status": "做到", "where": "## 为什么做"}]}
        self.assertIn("出 3 屏原型", xiaobo.evidence_problem(plan, half))
        no_where = {"done_when": [{"item": "写清第三阶段为什么做", "status": "做到"}, {"item": "出 3 屏原型", "status": "做到", "where": "原型.html"}]}
        self.assertIn("要写在交付.md 哪一节", xiaobo.evidence_problem(plan, no_where))
        no_why = {"done_when": [{"item": "写清第三阶段为什么做", "status": "做到", "where": "## 为什么"}, {"item": "出 3 屏原型", "status": "没做到"}]}
        self.assertIn("要写原因", xiaobo.evidence_problem(plan, no_why))
        ok = {"done_when": [{"item": "写清第三阶段为什么做", "status": "做到", "where": "## 为什么"},
                            {"item": "出 3 屏原型", "status": "没法验证", "why": "没有设计稿权限"}]}
        self.assertIsNone(xiaobo.evidence_problem(plan, ok))

    def job(self):
        from agent_matrix import drive
        folder = self.root / "work" / "check"
        folder.mkdir(parents=True, exist_ok=True)
        job = {"id": "check-1", "kind": "check", "title": "小清核对", "n": 5, "folder": str(folder), "lease_until": drive._lease(30),
               "instructions": "核对", "output": ["核对.json"], "ref": {"record_id": "r5", "version": "v1"}}
        return drive._open(self.root, job, "Claude Code")

    def submit(self, verdict):
        from agent_matrix import drive
        job = self.job()
        (Path(job["folder"]) / "核对.json").write_text(json.dumps(verdict, ensure_ascii=False), encoding="utf-8")
        published, released = [], []

        class Queue:
            def __init__(self, state):
                pass

            def release(self, rid, version):
                released.append((rid, version))

        from contextlib import contextmanager

        @contextmanager
        def project(root, config, **k):
            yield None, None
        with patch("agent_matrix.itemwork.Item.publish", lambda item, result, tokens: published.append(result) or {"url": "u"}), \
             patch("agent_matrix.prework_store.WorkQueue", Queue), patch("agent_matrix.workenv.project", project), patch("agent_matrix.workenv.kick"):
            out = drive.submit(self.root, Config(), job["id"])
        return out, published, released

    def test_a_deliverable_that_passes_goes_to_the_owner(self):
        self.assertTrue(xiaobo.needs_check(xiaobo.plan_of(self.root, "r5")))
        xiaobo.request_check(self.root, "r5", "v1", {"summary": "原型和说明", "done_when": [{"item": "出 3 屏原型", "status": "做到", "where": "原型.html"}]})
        self.assertEqual(xiaobo.checks_due(self.root), [("r5", "v1")])
        out, published, released = self.submit({"pass": True, "summary": "原型三屏都能点，写清了为什么做"})
        self.assertEqual((out["passed"], len(published), released), (True, 1, []))
        view = xiaobo.view(self.root, "r5")
        self.assertEqual((view["check"]["state"], view["evidence"][0]["status"]), ("passed", "做到"))
        self.assertEqual(xiaobo.checks_due(self.root), [])

    def test_one_that_fails_goes_back_and_after_two_rounds_reaches_the_owner_with_its_problems(self):
        xiaobo.request_check(self.root, "r5", "v1", {"summary": "x"})
        out, published, released = self.submit({"pass": False, "summary": "没讲为什么做", "problems": [{"criterion": "写清第三阶段为什么做", "what": "补一节为什么做"}]})
        self.assertEqual((out["passed"], published, released), (False, [], [("r5", "v1")]), "back to the AI that did it, nothing to the owner")
        self.assertIn("补一节为什么做", xiaobo.rework_text(self.root, "r5", "v1"))
        xiaobo.request_check(self.root, "r5", "v1", {"summary": "x2"})
        self.assertEqual(xiaobo.plan_of(self.root, "r5")["check"]["round"], 2)
        out, published, released = self.submit({"pass": False, "summary": "还是没讲", "problems": [{"criterion": "读者", "what": "开头先讲用途"}]})
        self.assertEqual((out["passed"], len(published), released), (False, 1, []), "two rounds: handed in, with the problems said")
        self.assertEqual(xiaobo.view(self.root, "r5")["check"]["state"], "failed")
        from agent_matrix import thread
        self.assertIn("开头先讲用途", thread.history(self.root)["r5"]["messages"][-1]["text"])

    def test_what_the_owner_says_at_acceptance_is_the_score(self):
        for rid, verdict in (("r5", "revise"), ("r5", "usable"), ("r6", "elsewhere"), ("r7", "usable")):
            xiaobo.feedback(self.root, rid, verdict)
        self.assertEqual(xiaobo.scores(self.root), {"n": 3, "usable": 2, "revise": 0, "elsewhere": 1, "usable_rate": 67},
                         "the last word on each item counts")
        with self.assertRaises(ValueError):
            xiaobo.feedback(self.root, "r5", "great")

    def test_small_things_are_not_held_for_a_check(self):
        xiaobo.save(self.root, "r6", "v1", xiaobo.validate(good_plan(tier="直接做"))[0])
        self.assertFalse(xiaobo.needs_check(xiaobo.plan_of(self.root, "r6")))

if __name__ == "__main__":
    unittest.main()


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()

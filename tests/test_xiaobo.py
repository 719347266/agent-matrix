"""小波：每件交给 AI 的事先由它归档、写计划；计划由代码逐项检查；先给本人看的等本人点头；写不出就照旧做。
它只用本机已经装好的技能，只看本人允许的文件夹。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import xiaobo
from agent_matrix.models import Config


def good_plan(**over):
    plan = {"project": {"name": "人生模拟器", "kind": "项目", "sure": "高", "why": ""}, "tier": "计划后直接做",
            "goal": "定下第三阶段玩法", "reader": "本人和设计同事", "done_when": ["写清第三阶段为什么做", "出 3 屏原型"],
            "basis": [{"text": "要用前两阶段的经历", "from": "#118 退回意见 11-27"}], "assumptions": ["原型做成本地 HTML"],
            "steps": ["读项目文件夹的 README", "写玩法说明", "对照 done_when 自查"], "skills": [], "folders": [], "links": [], "question": ""}
    plan.update(over)
    return plan


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_a_good_plan_passes_and_a_vague_one_is_sent_back_with_what_to_fix(self):
        plan, problems = xiaobo.validate(good_plan())
        self.assertEqual(problems, [])
        self.assertEqual(plan["done_when"], ["写清第三阶段为什么做", "出 3 屏原型"])
        _, problems = xiaobo.validate(good_plan(project={"name": "", "kind": "部门", "sure": "低"}, tier="随便", goal="", reader="",
                                                done_when=[], steps=[], basis=[{"text": "会上说要原型", "from": ""}]))
        text = "；".join(problems)
        for part in ("project.name", "project.kind", "为什么拿不准", "tier", "goal", "reader", "done_when", "steps", "没写出处"):
            self.assertIn(part, text)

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
        self.assertTrue(xiaobo.ready(self.root, "r1", "v1"))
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
        self.assertTrue(xiaobo.ready(self.root, "r4", "v1"), "no plan could be written: the item goes on as before")

    def test_a_dossier_keeps_the_version_before(self):
        xiaobo.write_dossier(self.root, "人生模拟器", "项目", "# 人生模拟器\n观己里的玩法")
        xiaobo.write_dossier(self.root, "人生模拟器", "项目", "# 人生模拟器\n观己里的玩法，第三阶段在做")
        (one,) = xiaobo.dossiers(self.root)
        self.assertEqual((one["name"], one["kind"]), ("人生模拟器", "项目"))
        self.assertIn("第三阶段", one["summary"])
        history = list((xiaobo.home(self.root) / "档案" / ".history" / "人生模拟器").glob("*.md"))
        self.assertEqual(len(history), 1)
        self.assertTrue((xiaobo.home(self.root) / "AGENTS.md").is_file(), "小波's own rules are in its workspace")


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


class PlanJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def open_plan(self, rid="r9"):
        from agent_matrix import drive
        folder = self.root / "work" / "plan"
        folder.mkdir(parents=True, exist_ok=True)
        job = {"id": "plan-1", "kind": "plan", "title": "小波写计划", "n": 9, "folder": str(folder), "lease_until": drive._lease(30),
               "instructions": "写计划", "output": ["计划.json"], "ref": {"record_id": rid, "version": "v1"}}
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
        self.assertTrue(xiaobo.ready(self.root, "r9", "v1"))

    def test_the_planned_item_reads_the_plan_and_keeps_the_general_rules_in_a_file(self):
        from agent_matrix.itemwork import GUIDE_FILE, planned_prompt
        work = self.root / "w"
        work.mkdir()
        plan, _ = xiaobo.validate(good_plan())
        text = planned_prompt(self.root, {"编号": 118, "标题": "人生模拟器开脑洞"}, xiaobo.render(plan), work)
        self.assertIn("小波的计划", text)
        self.assertIn("出 3 屏原型", text)
        self.assertIn("结果.json", text, "how to hand in stays")
        self.assertNotIn("## 改全与核实", text)
        self.assertIn("## 改全与核实", (work / GUIDE_FILE).read_text(encoding="utf-8"))
        self.assertTrue((work / "计划.md").is_file())


if __name__ == "__main__":
    unittest.main()

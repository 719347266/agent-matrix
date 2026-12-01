"""量和改：每类交付的一次通过率、退回原因、本人改稿量、带入记忆的使用率；每晚整理时找拖后腿的记忆，回放验证，更好才改，可撤销。"""
from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import db as database, habits, improve, quality, replay, thread, tidy, tidytime

INDEX = {"D1": {"type": "doc", "title": "纸月｜会员｜需求", "era": "用 AI 之前", "kind": "需求文档", "file": "素材/D1.md"},
         "D2": {"type": "doc", "title": "纸月｜日记｜需求", "era": "用 AI 之后", "kind": "需求文档", "file": "素材/D2.md"}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        run = self.root / "run"
        (run / "素材").mkdir(parents=True)
        for sid in INDEX:
            (run / f"素材/{sid}.md").write_text("# 需求\n## 背景\n正文", encoding="utf-8")
        k = {"name": "需求文档", "like": "需求文档", "examples": ["D1"],
             "sections": {"结构": [{"text": "按背景、目标、需求、验收四块写", "from": ["D1", "D2"]}],
                          "标题": [{"text": "标题按「产品｜模块｜主题｜需求」", "from": ["D1", "D2"]}]}}
        clean, problems = habits.check({"kinds": [k]}, INDEX)
        self.assertEqual(problems, [])
        habits.apply(self.root, clean, INDEX, run)
        database.open(self.root, "xinxiang").close()

    def outcome(self, rid, at, verdict, reason="", template="需求文档"):
        with closing(database.open(self.root, "xinxiang")) as con, con:
            con.execute("INSERT INTO outcomes (record_id, at, verdict, reason, version, template) VALUES (?,?,?,?,1,?)",
                        (rid, at, verdict, reason, template))


class Measuring(Base):
    def test_first_pass_by_kind_and_why_work_was_sent_back(self):
        self.outcome("rec1", "2026-12-01T10:00", "退回", "整份重做。必须有原型，每个状态一张线框图")
        self.outcome("rec1", "2026-12-01T12:00", "通过")
        self.outcome("rec2", "2026-12-01T11:00", "通过")
        self.outcome("rec3", "2026-12-01T11:30", "要改", "标题别用任务名", template="方案")
        r = quality.report(self.root)
        self.assertEqual(r["kinds"]["需求文档"], {"items": 2, "first_pass": 1, "rate": 0.5})
        self.assertEqual(r["kinds"]["方案"]["first_pass"], 0)
        by = r["sendbacks"]["by"]
        self.assertEqual(r["sendbacks"]["total"], 2)
        self.assertEqual((by["方向和范围"]["count"], by["必有内容"]["count"], by["标题"]["count"]), (1, 1, 1),
                         "one send-back saying two things counts for both")
        self.assertIn("「需求文档」审过 2 件，一次通过 1 件（50%）", quality.lines(r))
        self.assertEqual(quality.reason_classes("我觉得做得很无聊"), ["其他"])

    def test_how_much_the_owner_changed_the_ai_draft(self):
        self.outcome("rec1", "2026-12-01T12:00", "通过")
        thread.add_deliverable(self.root, "rec1", summary="需求", url="https://x.feishu.cn/docx/a1")
        (self.root / "state/work/rec1").mkdir(parents=True)
        (self.root / "state/work/rec1/交付.md").write_text("# 需求\n背景：用户找不到入口。\n目标：一步进入。", encoding="utf-8")
        self.assertEqual(quality.edits(self.root)["items"], 0, "no fetch: the owner's documents are not read")
        same = quality.edits(self.root, fetch=lambda url: "# 需求\n背景：用户找不到入口。\n目标：一步进入。")
        self.assertEqual(same["each"][0]["changed"], 0.0)
        more = quality.edits(self.root, fetch=lambda url: "# 需求\n背景：用户找不到入口，老用户也常问。\n目标：首页一步进入，并有引导。")
        self.assertGreater(more["avg"], 0.1)
        self.assertEqual(more["by_kind"]["需求文档"]["items"], 1)

    def test_how_much_of_the_memory_brought_to_the_ai_it_used(self):
        work = self.root / "state/work/rec1"
        work.mkdir(parents=True)
        (work / "带了什么.json").write_text(json.dumps({"items": [
            {"key": "template:需求文档", "name": "本人的「需求文档」写法", "tier": "must"},
            {"key": "ai:/x/a.md", "name": "Cindy · 小组件按苹果规范", "tier": "full", "path": "/x/a.md"},
            {"key": "ai:/x/b.md", "name": "Claude · 旧版命名", "tier": "index", "path": "/x/b.md"}]}, ensure_ascii=False), encoding="utf-8")
        (work / "结果.json").write_text(json.dumps({"used": ["本人的「需求文档」写法", "小组件按苹果规范"]}, ensure_ascii=False), encoding="utf-8")
        thread.set_setting(self.root, "memory:usage", {"ai:/x/c.md": {"given": 6, "used": 0, "opened": 0}})
        m = quality.memory_use(self.root)
        self.assertEqual((m["runs"], m["given"], m["used"], m["rate"]), (1, 3, 2, 0.67))
        self.assertEqual(m["never_used"], ["ai:/x/c.md"])


class Improving(Base):
    def setUp(self):
        super().setUp()
        self.rows = [{"record_id": rid, "编号": n, "标题": f"写需求 {n}"} for n, rid in ((1, "rec1"), (2, "rec2"))]
        prepared = lambda root, config, client, rows, row, folder, habits_text=None: (
            folder.mkdir(parents=True, exist_ok=True), (folder / "习惯.md").write_text(habits_text, encoding="utf-8"), "写计划")[-1]
        for p in (patch.object(replay, "prepare", prepared),
                  patch.object(replay, "later_words", lambda root, row: ["每个状态都要画原型"])):
            p.start()
            self.addCleanup(p.stop)

    def sent_back(self):
        self.outcome("rec1", "2026-12-01T10:00", "退回", "必须有原型：每个状态都要画原型")
        self.outcome("rec2", "2026-12-01T11:00", "要改", "要画原型，每个状态都要画原型")

    def runner(self, prompt, folder):   # 小清's plan foresees what its way of writing tells it to
        said = (Path(folder) / "习惯.md").read_text(encoding="utf-8")
        return {"goal": "写需求", "steps": ["每个状态都要画原型"] if "每个状态都要画原型" in said else ["写背景"]}

    def test_a_section_the_owner_keeps_sending_back_for_gets_a_sentence_once_the_replay_shows_it_helps(self):
        self.sent_back()
        cands = improve.weak(self.root, quality.report(self.root))
        self.assertEqual([(c["kind"], c["section"]) for c in cands], [("需求文档", "必有内容")])
        self.assertIn("原型", cands[0]["sentence"])
        before = tidytime._last_change(self.root)
        out = improve.run(self.root, runner=self.runner, rows=self.rows, folder=self.root / "replay")
        result = out["verified"][0]["result"]
        self.assertEqual((result["old"], result["new"], result["better"]), (0.0, 1.0, True))
        self.assertEqual(len(out["adopted"]), 1)
        data = habits.load(self.root, "需求文档")
        self.assertIn(cands[0]["sentence"], [l["text"] for l in data["sections"]["必有内容"]])
        self.assertEqual(data["history"][-1]["by"], "整理")
        self.assertIn("回放 2 件", data["history"][-1]["why"])
        night = tidytime.changes(self.root, after=before)
        self.assertEqual([c["label"] for c in night], ["记忆模板"], "said the next morning, with the night's other changes")
        self.assertEqual(tidy.recent(self.root)[0]["type"], "template")
        self.assertEqual(tidy.undo(self.root, night[0]["id"], template=lambda kind, v: habits.undo(self.root, kind, v)), "")
        self.assertNotIn(cands[0]["sentence"], [l["text"] for l in habits.load(self.root, "需求文档")["sections"].get("必有内容") or []],
                         "撤销: as it was")
        self.assertTrue(tidytime.changes(self.root, ids=[night[0]["id"]])[0]["undone"])

    def test_no_better_no_change(self):
        self.sent_back()
        out = improve.run(self.root, runner=lambda prompt, folder: {"steps": ["写背景"]}, rows=self.rows, folder=self.root / "replay")
        self.assertFalse(out["verified"][0]["result"]["better"])
        self.assertEqual(out["adopted"], [])
        self.assertNotIn("必有内容", habits.load(self.root, "需求文档")["sections"])
        self.assertIn("lines", thread.setting(self.root, improve.LAST, {}))

    def test_a_replay_that_runs_out_of_time_is_not_a_try(self):
        self.sent_back()

        def slow(prompt, folder):
            raise improve.ReplayTimeout("回放超过 30 分钟")
        out = improve.run(self.root, runner=slow, rows=self.rows, folder=self.root / "replay")
        self.assertEqual(out["verified"][0]["result"]["timed_out"], "回放超过 30 分钟")
        self.assertEqual(out["adopted"], [])
        self.assertNotIn("必有内容", habits.load(self.root, "需求文档")["sections"], "not adopted")
        self.assertTrue(thread.setting(self.root, improve.LAST, {})["tried"][0]["result"]["timed_out"], "kept, to try again the next night")
        self.assertEqual(len(improve.weak(self.root, quality.report(self.root))), 1, "still a candidate for the next night")

    def test_the_replay_writes_plans_with_the_model_set_for_planning(self):
        from agent_matrix import taskmodels
        seen = {}

        class Run:
            def __init__(self, cfg, folder, **kw):
                seen.update(kw, cfg=cfg)

            def run(self, prompt):
                return type("R", (), {"timed_out": False})()
        cfg = type("C", (), {"extract_effort": "high"})()
        with patch.object(taskmodels, "resolve", lambda root, config, role, base: (seen.setdefault("role", role) and Run, cfg)):
            improve.model_runner(self.root, None)("写计划", self.root)
        self.assertEqual((seen["role"], seen["timeout_minutes"], seen["cfg"]), ("plan", improve.REPLAY_MINUTES, cfg))

    def test_one_items_own_demands_are_not_made_a_habit(self):
        self.outcome("rec1", "2026-12-01T10:00", "退回", "必须有原型：每个状态都要画原型")
        self.outcome("rec1", "2026-12-01T11:00", "要改", "还是要画原型")
        self.assertEqual(improve.weak(self.root, quality.report(self.root)), [], "said twice about one thing: it stays with that thing")

    def test_what_the_template_already_says_is_not_proposed_again(self):
        self.outcome("rec1", "2026-12-01T10:00", "退回", "标题按产品模块主题需求起")
        self.outcome("rec2", "2026-12-01T11:00", "要改", "标题按产品模块主题需求起")
        self.assertEqual(improve.weak(self.root, quality.report(self.root)), [])

    def test_with_no_ai_to_replay_with_it_only_measures(self):
        self.sent_back()
        out = improve.run(self.root, runner=None)
        self.assertEqual((len(out["verified"]), out["adopted"]), (1, []))
        self.assertIsNone(out["verified"][0]["result"])
        self.assertTrue((self.root / "state/quality").is_dir(), "the measures are kept")


class Scoring(unittest.TestCase):
    def test_the_share_of_the_owners_later_demands_the_plan_foresaw(self):
        later = ["整份重做。必须有原型，每个状态一张线框图；埋点要写清楚"]
        self.assertEqual(replay.score({"steps": ["画每个状态的原型线框图", "写清埋点"]}, later), 0.75, "「整份重做」no plan foresees")
        self.assertEqual(replay.score({"steps": ["写背景"]}, later), 0.0)
        self.assertIsNone(replay.score({"steps": ["x"]}, []))


if __name__ == "__main__":
    unittest.main()

"""记忆模板: once the owner is known, the AI goes through what they wrote and said (only theirs, never what the AI wrote
as them) for how each kind of thing is written, every sentence with its source; in effect at once, again every week."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest

from agent_matrix import drive, memory, specs
from agent_matrix.thread import set_setting

DOC = "## 背景\n用户每天打开 App 才看得到运势。\n## 目标\n不打开也能看到。\n## 需求\n" + "需求一：小组件显示今日运势，点开进入运势页。\n" * 12


class FakeFeishu:
    """docs +search finds three documents the owner owns; one of them the AI wrote (it is an item's deliverable)."""
    def __init__(self):
        self.fetched = []

    def _exec(self, argv):
        if argv[:2] == ["docs", "+search"]:
            meta = lambda t, token, at: {"title_highlighted": t, "result_meta": {"owner_id": "ou_me", "doc_types": "DOCX", "token": token,
                                                                    "url": f"https://x.feishu.cn/docx/{token}", "create_time_iso": at, "update_time_iso": at}}
            return {"results": [meta("观己｜社区｜树洞 2.1｜需求", "A" * 20, "2025-10-14"), meta("观己｜工具｜小组件 2.4｜需求", "B" * 20, "2026-11-20"),
                                meta("撰写桌面小组件需求文档", "C" * 20, "2026-11-30")]}
        if argv[:2] == ["docs", "+fetch"]:
            self.fetched.append(argv[3])
            return {"document": {"content": DOC}}
        raise AssertionError(argv)


class Catalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_it_waits_for_the_owner_to_be_known_runs_once_and_again_a_week_later(self):
        now = drive.now()
        self.assertFalse(specs.catalog_due(self.root, now), "who the owner is comes first")
        memory.set_profile(self.root, "## 岗位\n产品经理")
        self.assertTrue(specs.catalog_due(self.root, now))
        specs.catalog_mark(self.root, "tried", now)
        self.assertFalse(specs.catalog_due(self.root, now + timedelta(hours=1)), "a round under way or just failed waits")
        specs.catalog_mark(self.root, "at", now)
        self.assertFalse(specs.catalog_due(self.root, now + timedelta(days=6)))
        self.assertTrue(specs.catalog_due(self.root, now + timedelta(days=8)), "again a week later: new documents and words come in")
        set_setting(self.root, "catalog:asked", (now + timedelta(days=8)).isoformat())
        self.assertTrue(specs.catalog_due(self.root, now + timedelta(days=8, minutes=1)), "at once when the owner asks")

    def test_the_material_is_what_the_owner_wrote_not_what_the_ai_wrote_as_them(self):
        from types import SimpleNamespace
        from agent_matrix import habits, thread
        from agent_matrix.state import State
        state = State(self.root / "state/state.db")   # this system first wrote for the owner on 11-16
        state.db.execute("INSERT INTO operations VALUES ('k', 'done', '{}', '2026-11-16T10:00:00+08:00')")
        state.db.commit()
        state.db.close()
        thread.add_deliverable(self.root, "r1", summary="小组件需求", url="https://x.feishu.cn/docx/" + "B" * 20)
        client = FakeFeishu()
        config = SimpleNamespace(owner_open_id="ou_me", owner_name="我")
        index = habits.collect(self.root, config, self.root / "run", client=client, consent=["feishu"], home=self.root)
        docs = {v["title"] for v in index.values() if v["type"] == "doc"}
        self.assertEqual(docs, {"观己｜社区｜树洞 2.1｜需求"}, "the AI's deliverable and a task-named draft are not the owner's writing")
        self.assertTrue((self.root / "run/素材/D1.md").read_text(encoding="utf-8").count("需求一") >= 1)
        self.assertTrue((self.root / "run/本人明确说过.md").is_file())

    def test_the_job_distills_templates_with_sources_and_sends_back_what_is_unsourced(self):
        from unittest import mock
        from agent_matrix import habits
        memory.set_profile(self.root, "## 岗位\n产品经理")
        set_setting(self.root, "profile_checked_sources", {"feishu": "x", "ai:cindy": "y"})
        index = {"D1": {"type": "doc", "title": "观己｜社区｜树洞 2.1｜需求", "url": "https://x.feishu.cn/docx/a", "era": "用 AI 之前", "kind": "需求文档", "file": "素材/D1.md"},
                 "D2": {"type": "doc", "title": "观己｜工具｜小组件 2.4｜需求", "url": "https://x.feishu.cn/docx/b", "era": "用 AI 之后", "kind": "需求文档", "file": "素材/D2.md"},
                 "A1": {"type": "ai_chat", "app": "Cindy", "title": "需求怎么写", "at": "2026-11-30", "file": "素材/A1.md"}}

        def collect(root, config, folder, **kw):
            (folder / "素材").mkdir(parents=True, exist_ok=True)
            for sid in index:
                (folder / f"素材/{sid}.md").write_text(DOC if sid[0] == "D" else "- 我要的是背景、目标、需求、验收这个框架来写需求", encoding="utf-8")
            (folder / "素材.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
            return index

        from agent_matrix import tidytime
        with mock.patch.object(habits, "collect", collect):
            self.assertIsNone(drive._prepare_catalog(self.root, None, "本机 GPT"), "not by day: in the round of sorting")
            tidytime.ask(self.root)
            tidytime.start(self.root)
            job = drive._prepare_catalog(self.root, None, "本机 GPT")
        self.assertEqual(job["output"], ["habits.json"])
        self.assertIn("habits.json", job["instructions"])
        self.assertEqual(job["ref"]["sources"], ["feishu", "ai:cindy"])
        job = drive._open(self.root, job, "本机 GPT")
        kind = {"name": "需求文档", "like": "需求文档", "needs_prototype": True, "examples": ["D1"],
                "sections": {"结构": [{"text": "现在、改成、规则", "from": ["D2"]}]}}
        (Path(job["folder"]) / "habits.json").write_text(json.dumps({"kinds": [kind]}, ensure_ascii=False), encoding="utf-8")
        out = drive.submit(self.root, None, job["id"])
        self.assertEqual(out["status"], "fix")
        self.assertIn("本人明确说过、却没写进模板：A1", out["problem"])
        kind["sections"]["结构"].insert(0, {"text": "整份按「背景、目标、需求、验收」四块写", "from": ["A1", "D1"]})
        (Path(job["folder"]) / "habits.json").write_text(json.dumps({"kinds": [kind], "role": "产品经理"}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(drive.submit(self.root, None, job["id"])["kinds"], ["需求文档"])
        self.assertIn("整份按「背景、目标、需求、验收」四块写（来自", specs.text(self.root, "需求文档"))
        self.assertEqual(habits.load(self.root, "需求文档")["history"][-1]["by"], "提炼")
        self.assertFalse(specs.catalog_due(self.root), "done for this week")

if __name__ == "__main__":
    unittest.main()

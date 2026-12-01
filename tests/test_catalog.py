"""我的交付物: once the owner is known, the AI looks through what they wrote for the kinds of things they produce,
each with how it is written and real examples; it is in effect at once and the work follows it."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest

from agent_matrix import drive, memory, specs, tidy
from agent_matrix.thread import set_setting

GOOD = {"name": "渠道复盘表", "like": "数据汇总", "where": "飞书运营盘点", "audience": "老板",
        "examples": [{"title": "11 月第 3 周渠道复盘", "url": "https://x.feishu.cn/sheets/a"}, {"title": "第 2 周", "url": "https://x.feishu.cn/sheets/b"}],
        "spec": "## 结构\n1. 结论\n2. 各渠道计划和实际对比表\n## 写法\n先给结论\n## 检查清单\n- 写了截至哪天\n## 范例\n- 第 3 周"}


class Catalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_it_waits_for_the_owner_to_be_known_runs_once_and_again_a_month_later(self):
        now = drive.now()
        self.assertFalse(specs.catalog_due(self.root, now), "who the owner is comes first")
        memory.set_profile(self.root, "## 岗位\n产品经理")
        self.assertTrue(specs.catalog_due(self.root, now))
        specs.catalog_mark(self.root, "tried", now)
        self.assertFalse(specs.catalog_due(self.root, now + timedelta(hours=1)), "a round under way or just failed waits")
        specs.catalog_mark(self.root, "at", now)
        self.assertFalse(specs.catalog_due(self.root, now + timedelta(days=7)))
        self.assertTrue(specs.catalog_due(self.root, now + timedelta(days=31)), "again a month later")
        set_setting(self.root, "catalog:asked", (now + timedelta(days=8)).isoformat())
        self.assertTrue(specs.catalog_due(self.root, now + timedelta(days=8, minutes=1)), "at once when the owner asks")

    def test_past_work_points_at_its_local_copy_so_it_can_be_an_example(self):
        from agent_matrix import thread
        memory.set_profile(self.root, "## 岗位\n研发")
        (self.root / "state/work/r1").mkdir(parents=True)
        (self.root / "state/work/r1/交付.md").write_text("## 结论\n不是我方缺陷", encoding="utf-8")
        thread.add_deliverable(self.root, "r1", summary="排查结论", url="http://127.0.0.1:8765/doc/r1/x")
        thread.add_deliverable(self.root, "r2", summary="没留本机副本", url="http://127.0.0.1:8765/doc/r2/x")
        job = drive._prepare_catalog(self.root, None, "本机 GPT")
        past = {p["summary"]: p for p in json.loads((Path(job["folder"]) / "past.json").read_text(encoding="utf-8"))}
        self.assertEqual(past["排查结论"]["path"], str(self.root / "state/work/r1/交付.md"))
        self.assertNotIn("path", past["没留本机副本"])

    def test_the_job_reads_the_history_and_what_it_finds_is_in_effect_and_undoable(self):
        memory.set_profile(self.root, "## 岗位\n运营")
        set_setting(self.root, "profile_checked_sources", {"feishu": "x", "wechat": "y"})
        job = drive._prepare_catalog(self.root, None, "本机 GPT")
        self.assertEqual(job["ref"]["sources"], ["feishu"], "only the places that hold documents")
        self.assertIn("近 3 个月", job["instructions"]); self.assertNotIn("{steps}", job["instructions"])
        kinds = json.loads((Path(job["folder"]) / "kinds.json").read_text(encoding="utf-8"))
        self.assertIn({"name": "需求文档", "by": "", "builtin": True}, kinds)
        self.assertIn("past.json", job["instructions"])
        self.assertIn("排查结论", job["instructions"], "work the AI did for the owner counts as theirs")
        job = drive._open(self.root, job, "本机 GPT")
        (Path(job["folder"]) / "catalog.json").write_text(json.dumps({"kinds": [GOOD, {"name": "没范例", "spec": GOOD["spec"], "examples": []}]}, ensure_ascii=False), encoding="utf-8")
        out = drive.submit(self.root, None, job["id"])
        self.assertEqual(out["status"], "fix"); self.assertIn("没范例", out["problem"])
        (Path(job["folder"]) / "catalog.json").write_text(json.dumps({"kinds": [GOOD]}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(drive.submit(self.root, None, job["id"])["kinds"], ["渠道复盘表"])
        self.assertIn("各渠道计划和实际对比表", specs.text(self.root, "渠道复盘表"))
        self.assertFalse(specs.catalog_due(self.root), "done for this month")
        [c] = [c for c in tidy.recent(self.root) if c["label"] == "我的交付物"]
        self.assertIn("照你 2 份范例", c["content"])
        self.assertEqual(tidy.undo(self.root, c["id"]), "")
        self.assertEqual(specs.text(self.root, "渠道复盘表"), "")


if __name__ == "__main__":
    unittest.main()

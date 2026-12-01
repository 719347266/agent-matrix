"""整理记忆: once a day, only when something is new; the AI proposes, nothing changes until the owner says 用."""
from datetime import datetime, timedelta
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_matrix import aidrivers, drive, memory, projects, tidy, versions
from agent_matrix import db as database
from agent_matrix.thread import set_setting
from agent_matrix.timeutil import TZ

ROWS = [{"record_id": f"r{n}", "编号": n, "标题": t, "状态": [s], "执行方": ["AI"]}
        for n, t, s in ((1, "定会员积分规则", "完成"), (2, "做会员页面", "进行中"), (3, "写上线通知", "未开始"))]


def snap(rows=ROWS):
    return patch("agent_matrix.snapshot._snapshot", return_value={"rows": rows})


class Tidy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "state").mkdir()
        aidrivers.hello(self.root, "Antigravity")

    def moment(self, text, kind="decision", at="2026-11-10T10:00:00+08:00"):
        db = database.open(self.root, "xinxiang")
        try:
            with db:
                cur = db.execute("INSERT INTO moments (source, source_id, source_title, at, kind, text, created) VALUES (?,?,?,?,?,?,?)",
                                 ("meeting", text, "周会", at, kind, text, datetime.now(TZ).isoformat(timespec="seconds")))
                return cur.lastrowid
        finally:
            db.close()

    def job(self, plan):
        with snap():
            job = take(self.root)
        self.assertEqual(job["kind"], "tidy")
        (Path(job["folder"]) / "tidy.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        with snap():
            return job, drive.submit(self.root, None, job["id"])

    def test_it_runs_only_when_something_is_new_and_at_most_once_a_day(self):
        self.assertIn("tidy", drive.kinds_for(self.root, "Antigravity"))
        with snap([]):
            self.assertIsNone(tidy.due(self.root), "nothing new: no tidy")
            self.assertIsNone(take(self.root))
        memory.record_outcome(self.root, "r1", "退回", "太长了")
        with snap():
            self.assertEqual(tidy.due(self.root), {"verdicts": 1, "moments": 0, "items": 3})
            job = take(self.root)
            for name in ("记忆/目录.md", "moments.json", "versions.json", "profile.md", "outcomes.json", "unplaced.json"):
                self.assertTrue((Path(job["folder"]) / name).is_file(), name)
            self.assertIn("第几步/共几步", job["instructions"])
            self.assertIn("tidy.json", job["instructions"])
            self.assertIsNone(drive._prepare_tidy(self.root, None, "Antigravity"), "one at a time")
        (Path(job["folder"]) / "tidy.json").write_text('{"changes": []}', encoding="utf-8")
        with snap():
            self.assertEqual(drive.submit(self.root, None, job["id"])["proposed"], 0)
            set_setting(self.root, "tidied_at", (datetime.now(TZ) - timedelta(minutes=1)).isoformat(timespec="seconds"))
            memory.record_outcome(self.root, "r2", "通过")
            self.assertIsNone(tidy.due(self.root), "within a day: not again")
            later = datetime.now(TZ) + timedelta(hours=25)
            self.assertGreaterEqual(tidy.due(self.root, now=later)["verdicts"], 1, "a day later, with a new verdict: again")
            set_setting(self.root, "tidy_tried_at", (datetime.now(TZ) - timedelta(hours=25)).isoformat(timespec="seconds"))
            # A second verdict arrived after the input snapshot. Complete the next round to consume it.
            next_job = take(self.root)
            (Path(next_job["folder"]) / "tidy.json").write_text('{"changes":[]}')
            self.assertEqual(drive.submit(self.root, None, next_job["id"])["status"], "done")
            self.assertIsNone(tidy.due(self.root, now=later), "both verdicts have now been seen")

    def test_old_evidence_cannot_create_a_fresh_profile_change(self):
        memory.set_profile(self.root, "偏好简短")
        plan = {"changes": [{"type": "profile", "old": "简短", "new": "先列结论", "why": "较早的评审", "evidence": "outcome:1"}]}
        ok, problems = tidy.check(self.root, plan, profile_evidence=["outcome:2"])
        self.assertFalse(ok)
        self.assertTrue(problems)
        plan["changes"][0]["evidence"] = "outcome:2"
        self.assertEqual(len(tidy.check(self.root, plan, profile_evidence=["outcome:2"])[0]), 1)

    def test_submit_checks_the_plan_and_a_lesson_added_is_in_effect_and_can_be_undone(self):
        from agent_matrix import library
        memory.record_outcome(self.root, "r1", "退回", "太长了")
        before = library.get(self.root, library.GENERAL)["raw"]
        job, out = self.job({"changes": [{"type": "memory", "mode": "revise", "name": library.GENERAL, "old_text": "没有这句", "body": "x", "why": "w"},
                                          {"type": "memory", "mode": "append", "name": "没有这份", "body": "## a\nb", "why": "w"}]})
        self.assertEqual(out["status"], "fix")
        self.assertIn("第 1 条", out["problem"]); self.assertIn("第 2 条", out["problem"])
        (Path(job["folder"]) / "tidy.json").write_text("not json", encoding="utf-8")
        with snap():
            self.assertEqual(drive.submit(self.root, None, job["id"])["status"], "fix")
        (Path(job["folder"]) / "tidy.json").write_text(json.dumps({"changes": [
            {"type": "memory", "mode": "append", "name": library.GENERAL, "body": "## 少问多找\n先自己查。", "why": "两条常一起用"},
            {"type": "bogus", "why": "x"}]}, ensure_ascii=False), encoding="utf-8")
        with snap():
            out = drive.submit(self.root, None, job["id"])   # out of fix rounds: the good ones are kept
        self.assertEqual((out["status"], out["proposed"]), ("done", 1))
        self.assertIn("## 少问多找", library.get(self.root, library.GENERAL)["raw"], "adding a lesson does not wait for the owner")
        self.assertEqual(tidy.updates(self.root), [], "nothing waits")
        [c] = tidy.recent(self.root)
        self.assertEqual((c["label"], c["state"], c["why"]), ("经验库", "已记下", "两条常一起用"))
        self.assertIn("加上：少问多找", c["content"])
        [made] = tidy.updates(self.root, status="used")
        again = {k: v for k, v in made["data"].items() if not k.startswith("_")}
        self.assertEqual(tidy.save(self.root, [("memory", made["content"], made["why"], again)]), 0, "the same one is not made twice")
        self.assertEqual(tidy.undo(self.root, c["id"]), "")
        self.assertEqual(library.get(self.root, library.GENERAL)["raw"], before, "撤销: back as it was")
        self.assertEqual(tidy.recent(self.root)[0]["state"], "已撤销")
        self.assertTrue(tidy.undo(self.root, c["id"]), "not twice")

    def test_every_change_is_made_and_the_memory_ones_can_be_undone(self):
        pid = projects.create(self.root, "示例 App")
        v22 = versions.upsert(self.root, "示例 App", "2.2", "当前")
        versions.upsert(self.root, "示例 App", "2.3", "下一版")
        versions.place(self.root, "r1", v22)
        memory.set_profile(self.root, "## 岗位\n产品经理\n\n## 在做的事\n会员体系")
        from agent_matrix import library
        seeded = library.get(self.root, library.GENERAL)["sections"][2][1]   # 没有人明确承接的话不算待办
        old = self.moment("年卡先不做", at=datetime.now(TZ).isoformat(timespec="seconds"))
        new = self.moment("年卡这周做", at=datetime.now(TZ).isoformat(timespec="seconds"))
        _, out = self.job({"changes": [
            {"type": "memory", "mode": "append", "name": library.GENERAL, "body": "## 对外文案先给两版让我挑\n先给两版。", "why": "重复退回"},
            {"type": "memory", "mode": "remove", "name": library.GENERAL, "old_text": seeded, "why": "本人改主意了"},
            {"type": "stale_moment", "id": old, "by": new, "why": "改主意了"},
            {"type": "place_item", "n": 2, "project": "示例 App", "version": "2.3", "why": "会员页在 2.3"},
            {"type": "place_item", "n": 3, "project": "小清", "why": "上线通知"},
            {"type": "version_status", "project": "示例 App", "version": "2.2", "status": "已完成", "why": "上线了"},
            {"type": "profile", "old": "## 在做的事\n会员体系", "new": "## 在做的事\n会员体系改版，下一步年卡", "why": "最近都在谈年卡", "evidence": f"moment:{new}"},
            {"type": "profile", "old": "", "new": "## 常一起干活的人\n张三（设计）", "why": "会上常出现", "evidence": f"moment:{new}"},
        ]})
        self.assertEqual((out["status"], out["proposed"]), ("done", 7), "all but the new project: making one is the owner's")
        titles = [t for t, _ in library.get(self.root, library.GENERAL)["sections"]]
        self.assertIn("对外文案先给两版让我挑", titles)
        self.assertNotIn("没有人明确承接的话不算待办，不要硬凑", titles, "removing what is written does not wait either")
        self.assertEqual(next(m for m in memory.moments(self.root) if m["id"] == old)["status"], "stale")
        self.assertEqual(versions.of(self.root, "r2")["name"], "2.3")
        self.assertIsNone(projects.chosen(self.root).get("r3")); self.assertEqual(len(projects.all(self.root)), 1)
        self.assertEqual({v["name"]: v["status"] for v in versions.all(self.root)}, {"2.2": "done", "2.3": "next"})
        text = memory.profile(self.root)["text"]
        self.assertIn("会员体系改版，下一步年卡", text); self.assertTrue(text.strip().endswith("张三（设计）"))
        self.assertEqual(tidy.updates(self.root), [], "nothing waits for the owner")
        self.assertEqual({c["label"] for c in tidy.recent(self.root)}, {"经验库", "关于你"}, "only the memory is shown; the rest is facts kept in order")
        removed = next(c for c in tidy.recent(self.root) if "删掉" in c["content"])
        self.assertEqual(tidy.undo(self.root, removed["id"]), "")
        self.assertIn("没有人明确承接的话不算待办，不要硬凑", [t for t, _ in library.get(self.root, library.GENERAL)["sections"]], "撤销 brings it back")
        self.assertEqual(pid, versions.all(self.root)[0]["project_id"])

    def test_a_profile_change_that_does_not_fit_is_not_made_and_undo_respects_later_edits(self):
        memory.set_profile(self.root, "## 在做的事\n别的")
        self.assertEqual(tidy.save(self.root, [("profile", "## 在做的事\n年卡", "谈得多", {"old": "## 在做的事\n会员体系", "new": "## 在做的事\n年卡"})]), 0)
        self.assertEqual(memory.profile(self.root)["text"].strip(), "## 在做的事\n别的")
        self.assertEqual(tidy.updates(self.root), [])
        tidy.save(self.root, [("profile", "## 在做的事\n年卡", "谈得多", {"old": "## 在做的事\n别的", "new": "## 在做的事\n年卡"})])
        self.assertIn("年卡", memory.profile(self.root)["text"])
        memory.set_profile(self.root, "## 在做的事\n年卡，本人又改过")
        [c] = tidy.recent(self.root)
        self.assertTrue(tidy.undo(self.root, c["id"]), "the owner edited it since: not overwritten")
        self.assertIn("本人又改过", memory.profile(self.root)["text"])

    def test_the_page_shows_what_the_ai_changed_and_undo_goes_through_the_app(self):
        from agent_matrix import app
        from agent_matrix import library
        secs = library.get(self.root, library.GENERAL)["sections"]
        before = library.get(self.root, library.GENERAL)["raw"]
        _, summary, d = library.check_draft(self.root, {"mode": "revise", "name": library.GENERAL, "old_text": secs[1][1], "body": "## 写满三页\n做法", "why": "退回多"})
        tidy.save(self.root, [("memory", summary, d["why"], d)])
        with snap():
            view = app.memory_view(self.root, [])["memory"]
        self.assertEqual(view["updates"], [], "nothing waits")
        [c] = view["changed"]
        self.assertEqual((c["label"], c["why"], c["state"]), ("经验库", "退回多", "已记下"))
        import http.client, threading
        server = app.make_server(self.root, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        def post(path, body):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            conn.request("POST", path, json.dumps(body), {"Host": f"127.0.0.1:{server.server_address[1]}",
                                                          "X-Xinxiang-Token": server.token, "Content-Type": "application/json"})
            return json.loads(conn.getresponse().read())
        self.assertTrue(post("/api/memory/undo", {"id": c["id"]})["ok"])
        self.assertEqual(library.get(self.root, library.GENERAL)["raw"], before)
        self.assertFalse(post("/api/memory/undo", {"id": c["id"]})["ok"], "not twice")


if __name__ == "__main__":
    unittest.main()


def take(root):
    """The tidy job alone (in next_job it waits behind any other work: see TidyWaitsForRealWork), in a round of sorting
    started by 立即整理 (tidytime)."""
    from agent_matrix import tidytime
    tidytime.ask(root)
    tidytime.start(root)
    job = drive._prepare_tidy(root, None, "Antigravity")
    return drive._open(root, job, "Antigravity") if job else None


class TidyWaitsForRealWork(unittest.TestCase):
    def test_an_item_waiting_goes_first_and_tidying_comes_when_idle(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from agent_matrix import aidrivers, drive
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            aidrivers.hello(root, "Antigravity")
            order = []
            fake_item = lambda root, config, driver, **k: order.append("item") or None
            fake_tidy = lambda root, config, driver: order.append("tidy") or None
            with patch.object(drive, "_prepare_item", fake_item), patch.object(drive, "_prepare_tidy", fake_tidy), \
                 patch.object(drive, "_prepare_triage", lambda *a: None), patch.object(drive, "_prepare_meeting", lambda *a: None), \
                 patch.object(drive, "_prepare_chat", lambda *a: None), patch.object(drive, "_prepare_learn", lambda *a: None):
                drive.next_job(root, None, "Antigravity")
            self.assertEqual(order, ["item", "tidy"])


class PlaceMatchesExisting(unittest.TestCase):
    def test_a_near_project_name_lands_in_the_existing_project_and_settled_proposals_close(self):
        import tempfile
        from agent_matrix import projects, versions
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            pid = projects.create(root, "示例 App")
            self.assertEqual(projects.find(root, "示例")["id"], pid)
            self.assertIsNone(projects.find(root, "小清"))
            tidy._apply(root, "place_item", {"rid": "r1", "project": "示例", "version": ""})
            self.assertEqual(projects.chosen(root)["r1"], pid)
            self.assertEqual([p["name"] for p in projects.all(root)], ["示例 App"], "no second project")
            tidy.save(root, [("place_item", "#2 x → 示例", "y", {"n": 2, "rid": "r2", "project": "示例", "version": ""}),
                             ("place_item", "#3 x → 示例", "y", {"n": 3, "rid": "r3", "project": "示例", "version": ""})], "tidy-1")
            self.assertEqual(tidy.updates(root), [], "placing an item does not wait for the owner")
            self.assertEqual(projects.place(root, [{"record_id": "r3", "标题": "x"}])["r3"], (pid, projects.GUESS), "it is a guess on the item")
            projects.assign(root, ["r3"], 0)
            self.assertNotIn("r3", projects.place(root, [{"record_id": "r3", "标题": "x"}]), "the owner's word beats the AI's pick")


# These business-unit tests use a verified owner; authentication boundaries are tested in test_account_gate.py.
def setUpModule():
    from unittest.mock import patch
    global _auth_allowed, _auth_status
    _auth_allowed=patch("agent_matrix.account_gate.allowed",return_value=True)
    _auth_status=patch("agent_matrix.account_gate.status",return_value={"allowed":True,"state":"ready","user":"test-owner"})
    _auth_allowed.start();_auth_status.start()

def tearDownModule():
    _auth_allowed.stop();_auth_status.stop()

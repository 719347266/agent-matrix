"""工作流: the built-in roles with their workflows; the owner takes one (as it is or edited), items sit on a step,
and the AI doing the item reads where it is and the role's way of doing things."""
from pathlib import Path
import tempfile
import unittest

from agent_matrix import workflows as wf


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_seven_roles_each_with_workflows_and_a_way_of_doing_things(self):
        self.assertEqual(wf.roles(self.root), ["产品", "运营", "设计", "研发", "项目管理", "销售", "客户成功"])
        for r in wf.library(self.root):
            self.assertGreaterEqual(len(r["flows"]), 3, r["name"]); self.assertGreaterEqual(len(r["tips"]), 4, r["name"])
            for f in r["flows"]:
                self.assertTrue(f["when"], f["name"])
                self.assertEqual(wf.clean_steps(f["steps"]), f["steps"], f"{r['name']}/{f['name']}: every step is well formed")

    def test_the_owner_takes_a_workflow_as_it_is_or_edited_and_it_becomes_theirs(self):
        ref = wf.adopt(self.root, "builtin:产品/requirement")
        self.assertEqual(ref, "mine:产品-requirement")
        self.assertEqual(wf.adopt(self.root, "builtin:产品/requirement"), ref, "taking it again: the same one")
        self.assertFalse(wf.find(self.root, ref)["own"])
        steps = wf.find(self.root, ref)["steps"][:3] + [{"name": "发给老板过目", "who": "你", "deliver": ""}]
        self.assertEqual(wf.adopt(self.root, ref, steps=steps), ref)
        mine = wf.find(self.root, ref)
        self.assertTrue(mine["own"]); self.assertEqual(mine["steps"][-1]["name"], "发给老板过目")
        with self.assertRaises(ValueError):
            wf.adopt(self.root, ref, steps=[])

    def test_an_item_on_a_step_tells_the_ai_where_it_is_and_the_roles_way(self):
        wf.set_role(self.root, "产品")
        ref = wf.adopt(self.root, "builtin:产品/requirement")
        wf.attach(self.root, "r1", ref, step=1)
        v = wf.view(self.root, "r1")
        self.assertEqual((v["name"], v["step"], v["state"], v["steps"][2]["who_label"]), ("需求", 1, "on", "你来"))
        text = wf.work_text(self.root, "r1")
        for part in ("「需求」流程里：第 2 步，共 5 步", "前面：① 调研和对齐目标（AI 做）", "这一步：② 写需求文档（AI 做），交：需求文档",
                     "后面：③ 需求评审（你来）", "只做这一步", "「产品」这个角色的做法", "验收标准写成能逐条打勾的句子"):
            self.assertIn(part, text)
        wf.attach(self.root, "r2", "builtin:产品/research", state="suggest")
        self.assertNotIn("流程里", wf.work_text(self.root, "r2"), "not confirmed yet: not followed yet")
        wf.attach(self.root, "r3", None, state="none")
        self.assertEqual(wf.view(self.root, "r3"), {"state": "none"})

    def test_a_guess_never_replaces_the_owners_role(self):
        wf.set_role(self.root, "运营", by="本人")
        wf.set_role(self.root, "产品", by="AI")
        self.assertEqual(wf.role(self.root), "运营")
        with self.assertRaises(ValueError):
            wf.set_role(self.root, "厨师")


class ThroughTheApp(unittest.TestCase):
    def test_the_owner_confirms_edits_skips_and_records_the_next_step(self):
        import http.client, json, threading
        from unittest.mock import patch
        from agent_matrix import app, thread
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "state").mkdir()
            server = app.make_server(root, 0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
            def post(body):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
                conn.request("POST", "/api/workflow", json.dumps(body), {"Host": f"127.0.0.1:{server.server_address[1]}",
                                                                         "X-Xinxiang-Token": server.token, "Content-Type": "application/json"})
                return json.loads(conn.getresponse().read())
            thread.judge(root, "r1", "ai", "写需求")
            wf.attach(root, "r1", "builtin:产品/requirement", 1, state="suggest")
            steps = [{"name": "写需求文档", "who": "AI", "deliver": "需求文档"}, {"name": "发给老板", "who": "你"}]
            out = post({"rid": "r1", "op": "use", "steps": steps, "name": "我的需求"})
            self.assertEqual((out["ok"], out["decision"]), (True, "ai"), "the page then starts the AI on it")
            self.assertEqual((wf.of_item(root, "r1")["state"], wf.of_item(root, "r1")["step"]), ("on", 1))
            self.assertEqual([x["name"] for x in wf.mine(root)], ["我的需求"])
            with patch("agent_matrix.manual.add", return_value={"n": 90, "record_id": "r90"}) as add, patch("agent_matrix.itemlinks.link") as link:
                self.assertFalse(post({"rid": "r1", "op": "next"})["ok"], "already the last step")
                wf.attach(root, "r1", out["ref"], 0)
                self.assertEqual(post({"rid": "r1", "op": "next", "title": "会员需求"})["n"], 90)
            self.assertEqual(add.call_args[0][1:3], ("发给老板：会员需求", "我"), "a step for the owner is the owner's item")
            link.assert_called_once()
            self.assertEqual(wf.of_item(root, "r90")["step"], 1)
            self.assertTrue(post({"rid": "r2", "op": "none"})["ok"]); self.assertEqual(wf.of_item(root, "r2"), {"state": "none"})
            self.assertTrue(post({"op": "role", "role": "销售"})["ok"]); self.assertEqual(wf.role(root), "销售")
            self.assertTrue(post({"op": "save", "ref": "builtin:销售/lead"})["ok"])
            self.assertTrue(post({"op": "remove", "ref": "mine:销售-lead"})["ok"]); self.assertNotIn("销售-lead", [x["id"] for x in wf.mine(root)])


if __name__ == "__main__":
    unittest.main()

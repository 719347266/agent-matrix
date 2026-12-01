"""M3 事项关系补全: triage also proposes what comes before / after a new item and what its version will bring;
expected things with a date are told in 小清 the day before and on the day, once each."""
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import drive, inbox, itemlinks, projects, thread, versions, project_memory, xiaobo
from agent_matrix.models import MatrixError
from agent_matrix.models import Config


class Done:
    stdout = "✓"


class TriageRelations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "state").mkdir()
        self.vid = versions.upsert(self.root, "示例 App", "2.3", "当前")
        versions.place(self.root, "r60", self.vid)

    def submit(self, verdicts, ref):
        folder = self.root / "t"
        folder.mkdir(exist_ok=True)
        job = drive._open(self.root, {"id": "triage-1", "kind": "triage", "folder": str(folder), "ref": ref,
                                      "lease_until": drive._lease(30), "instructions": ""}, "Claude Code")
        (folder / "triage.json").write_text(json.dumps(verdicts, ensure_ascii=False), encoding="utf-8")
        with patch("agent_matrix.drive.subprocess.run", lambda argv, **k: Done()):
            return drive.submit(self.root, Config(), job["id"])

    def test_links_and_expected_are_written_and_wrong_numbers_dropped(self):
        items = [{"n": 60, "record_id": "r60", "who": "我"}, {"n": 61, "record_id": "r61", "who": "我"},
                 {"n": 62, "record_id": "r62", "who": "我"}]
        numbers = {"31": "r31", "52": "r52", "60": "r60", "61": "r61", "62": "r62"}
        out = self.submit([
            {"n": 60, "decision": "ai", "reason": "起草", "before": [31, 999, 60], "after": ["#52"],
             "expected": [{"title": "上线前验收", "why": "请本人确认", "due": "2099-11-28", "url":"https://example.com/table","row":"row1","for_owner":True}, {"why": "没有标题"}]},
            {"n": 61, "decision": "prep", "reason": "要拍板", "before": "60",
             "expected": [{"title": "不在版本里，跳过"}]},
            {"n": 62, "decision": "skip", "reason": "对方说不用了", "before": [31]},   # closed: nothing linked
        ], {"items": items, "numbers": numbers})
        self.assertEqual(out["status"], "done")
        self.assertEqual(set(itemlinks.pairs(self.root)), {("r31", "r60"), ("r60", "r52"), ("r60", "r61")})
        self.assertEqual(set(itemlinks.made_by(self.root).values()), {"AI"})
        exp = next(v for v in versions.all(self.root) if v["id"] == self.vid)["expected"]
        self.assertEqual([(e["title"], e["due"]) for e in exp], [("上线前验收", "2099-11-28")])
        self.assertEqual({a["n"]: (a.get("links"), a.get("expected")) for a in out["applied"]},
                         {60: (2, 1), 61: (1, None), 62: (None, None)})
        self.assertIn("串上了 2 件前后的事", thread.history(self.root)["r60"]["messages"][0]["text"])

    def test_a_new_item_is_put_in_an_existing_version_and_then_gets_its_expected_things(self):
        items = [{"n": 61, "record_id": "r61", "who": "我"}, {"n": 62, "record_id": "r62", "who": "我"}]
        self.submit([{"n": 61, "decision": "ai", "reason": "起草", "version": {"project": "示例 App", "version": "2.3"},
                      "expected": [{"title": "配套帮助文档", "why": "请本人写说明","url":"https://example.com/table","row":"row2","for_owner":True}]},
                     {"n": 62, "decision": "ai", "reason": "起草", "version": {"project": "示例 App", "version": "9.9"}}],   # no such version
                    {"items": items, "numbers": {}})
        self.assertEqual((versions.of(self.root, "r61") or {}).get("name"), "2.3")
        self.assertIsNone(versions.of(self.root, "r62"), "only a version that exists")
        self.assertIn("配套帮助文档", [e["title"] for e in next(v for v in versions.all(self.root) if v["id"] == self.vid)["expected"]])

    def test_old_format_and_old_jobs_still_go_through(self):
        items = [{"n": 60, "record_id": "r60", "who": "我"}, {"n": 61, "record_id": "r61", "who": "我"}]
        out = self.submit([{"n": 60, "decision": "ai", "reason": "起草"},
                           {"n": 61, "decision": "me", "reason": "本人出面", "before": [60, 31]}],   # 31 unknown to an old job
                          {"items": items})
        self.assertEqual([a["n"] for a in out["applied"]], [60, 61])
        self.assertEqual(itemlinks.pairs(self.root), [("r60", "r61")])
        self.assertEqual(thread.judgments(self.root)["r60"]["decision"], "ai")

    def test_the_items_the_ai_sees(self):
        rows = [{"record_id": "r1", "编号": 1, "标题": "定规则", "状态": ["完成"]},
                {"record_id": "r60", "编号": 60, "标题": "做页面", "状态": ["进行中"]},
                {"record_id": "r61", "编号": "61", "标题": "写通知", "状态": "待确认"},
                {"record_id": "rx", "编号": None, "标题": "没编号"}]
        others, numbers = drive._triage_others(self.root, rows)
        self.assertEqual([(o["n"], o["version"]) for o in others], [(60, "示例 App · 2.3"), (61, "")])
        self.assertEqual(numbers, {"60": "r60", "61": "r61"})


class ExpectedDue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "state").mkdir()
        self.vid = versions.upsert(self.root, "示例 App", "2.3", "当前")

    def offer(self, title="验收", row="r1"):
        return versions.expect(self.root,self.vid,title,"排期原文要求本人确认",ref="https://example.com/table",row=row,owner=True)

    def test_only_grounded_current_actions_and_stable_source_row(self):
        self.assertFalse(versions.expect(self.root,self.vid,"按惯例验收"))
        self.assertTrue(self.offer())
        self.assertFalse(self.offer("换一种说法验收"))
        self.assertEqual(len(versions.suggestions(self.root)),1)
        versions.upsert(self.root,"示例 App","2.3","已提审")
        self.assertEqual(versions.suggestions(self.root),[])
        self.assertFalse(self.offer("提审前验收","r2"))
        self.assertEqual(inbox.messages(self.root),[])

    def test_ignore_and_accept_are_idempotent(self):
        self.offer()
        eid=versions.suggestions(self.root)[0]["id"]
        versions.decide_expected(self.root,eid,"ignore",None)
        self.assertFalse(self.offer("换一种说法"))
        self.offer("核对文档","r2")
        eid=versions.suggestions(self.root)[0]["id"]
        with patch("agent_matrix.manual.add",return_value={"record_id":"added","n":12}) as add:
            for _ in range(2):
                versions.decide_expected(self.root,eid,"accept",add)
            self.assertEqual(add.call_count,1)
        self.assertEqual(versions.of(self.root,"added")["id"],self.vid)
        self.assertEqual(versions.suggestions(self.root),[])

    def test_expiry_and_dates(self):
        self.offer()
        versions.expire_expected(self.root,date.today()+timedelta(days=32))
        self.assertEqual(versions.suggestions(self.root),[])
        self.assertEqual(versions.due_date("1-5",date(2026,11,21)),date(2027,1,5))
        self.assertIsNone(versions.due_date("下周"))
        self.assertIsNone(versions.due_date("2026-02-30"))

    def test_project_resources_group_records_but_keep_distinct_tables(self):
        book = "https://example.feishu.cn/base/Abc"
        def source(table, row, name=""):
            return f"飞书《排期》{name} {book}?view=ve1&record={row}&table={table}"
        for version, url in [("1", source("tblA", "r1")), ("2", source("tblA", "r2")), ("3", f"《排期》{book}；《评审稿》https://example.feishu.cn/docx/Notes")]:
            versions.upsert(self.root, "示例 App", version, source=url)
        c = project_memory.cards(self.root)[0]
        self.assertEqual(c["resources"].splitlines(), [f"[排期]({book}?table=tblA)", "[评审稿](https://example.feishu.cn/docx/Notes)"])
        versions.upsert(self.root, "示例 App", "4", source=source("tblA", "r3", "数据表「需求池」"))
        versions.upsert(self.root, "示例 App", "5", source=source("tblB", "r4", "子表《发版》"))
        c = project_memory.cards(self.root)[0]
        self.assertEqual(c["resources"].splitlines(), [f"[排期 · 需求池]({book}?table=tblA)", f"[排期 · 发版]({book}?table=tblB)", "[评审稿](https://example.feishu.cn/docx/Notes)"])

    def test_project_resources_preserve_specific_links_and_distinct_documents(self):
        book = "https://demo.larksuite.com/base/FAKE"
        reference = book + "?table=tbl1&record=r1"
        other = "https://example.org/view?document=1#review"
        index = project_memory._resource_index
        self.assertEqual(index([("记录", reference, ""), ("评审", other, "")]), f"[记录]({reference})\n[评审]({other})")
        self.assertEqual(index([("资料", book+"?table=tbl1", ""), ("资料", book+"?table=tbl2", "")]).splitlines(),
                         [f"[资料 · 数据表 1]({book}?table=tbl1)", f"[资料 · 数据表 2]({book}?table=tbl2)"])
        self.assertEqual(len(index([("同名", other, ""), ("同名", other.replace("=1","=2"), "")]).splitlines()), 2)

    def test_project_memory_edit_is_used_for_work_and_survives_ai_refresh(self):
        xiaobo.write_dossier(self.root,"示例 App","项目","# 示例 App\n排期应用。第二句。\n- 定过：发布前评审\n资料：[评审稿](https://example.com/review)")
        c=project_memory.cards(self.root)[0]
        self.assertEqual(c["summary"],"排期应用。")
        self.assertIn("评审稿",c["resources"])
        v=dict(c["versions"][0],name="2.3 beta",status="review",note="核对体验")
        edited=project_memory.save(self.root,c["id"],c["revision"],{"decisions":"一律先评审"},[v])
        with self.assertRaises(MatrixError):
            project_memory.save(self.root,c["id"],c["revision"],{"summary":"旧编辑"},[])
        xiaobo.write_dossier(self.root,"示例 App","项目","说明变了。\n- 定过：过期的决定")
        for alias in ("2.3","2.3 beta"):
            self.assertEqual(versions.upsert(self.root,"示例 App",alias,"done",note="AI 改了"),self.vid)
        self.assertEqual(project_memory.cards(self.root)[0]["versions"],edited["versions"])
        versions.place(self.root,"r",self.vid)
        ctx=versions.context_text(self.root,"r")
        for fact in ("一律先评审","核对体验","2.3 beta","已提审"):self.assertIn(fact,ctx)
        self.assertNotIn("过期的决定",ctx)
        self.assertIn("一律先评审",xiaobo.dossiers(self.root)[0]["project_memory"])
    def test_unversioned_project_work_reads_its_own_card(self):
        pid = project_memory.cards(self.root)[0]["id"]
        projects.assign(self.root, ["r"], pid)
        self.assertIn("2.3", versions.context_text(self.root, "r"))
        versions.place(self.root, "r", self.vid)
        projects.assign(self.root, ["r"], 0)
        self.assertEqual(versions.context_text(self.root, "r"), "")


if __name__ == "__main__":
    unittest.main()

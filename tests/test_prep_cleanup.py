"""旧的「备材料：」事项：启动时并回原事项、再删掉（先备份），可重复跑；删掉的经 outbox 也从飞书 / Notion 删；
任何时候都不单独成行。"""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent_matrix import db as database
from agent_matrix import itemstore, manual, prep_cleanup, thread, xiaobo_chat
from agent_matrix.config import save
from agent_matrix.models import Config, MatrixError
from agent_matrix.prework import notes_path


class _Connections:
    def connect(self, path):
        """A connection closed before the temporary folder goes (Windows will not delete an open database)."""
        conn = sqlite3.connect(path)
        self.addCleanup(conn.close)
        return conn


class PrepCleanup(_Connections, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        save(self.root / "config.yaml", Config(item_store="device", worker_enabled=False, intake_mode="manual"))
        self.p_open = self.item("调研洞察卡新牌型", "进行中")
        self.p_done = self.item("看小组件文档", "完成")
        self.p_wait = self.item("聚光方案撰写", "卡住", 卡点="等#99备材料")
        self.p_old = self.item("对齐新手引导原型", "完成", 卡点="等#98备材料")
        self.c_open = self.prep("调研洞察卡新牌型", self.p_open, "待验收", "https://x.feishu.cn/docx/A")
        self.c_done = self.prep("看小组件文档", self.p_done, "待验收", "https://x.feishu.cn/docx/B")
        self.c_closed = self.prep("聚光方案撰写", self.p_wait, "完成", "https://x.feishu.cn/docx/C")
        self.c_cancel = self.prep("对齐新手引导原型", self.p_old, "取消", None)
        self.split = itemstore.create(self.root, {"标题": "核对标签文档并整理待确认清单", "状态": ["完成"], "执行方": ["AI"],
                                                  "父事项": [{"id": self.p_done}]})   # an AI draft split off long ago: not a 备材料
        for rid, (summary, url, confirm) in {self.c_open: ("建议先试塔罗意象", "https://x.feishu.cn/docx/A", "是否先打样？"),
                                              self.c_done: ("两项设计稿", "https://x.feishu.cn/docx/B", "要不要投票？")}.items():
            thread.add_deliverable(self.root, rid, summary=summary, url=url, confirm=confirm, at="2026-11-27T12:00:00+08:00")
            thread.add(self.root, rid, "ai", "deliver", summary, url=url, driver="外部 AI", at="2026-11-27T12:00:00+08:00")
        thread.add_deliverable(self.root, self.c_closed, summary="聚光方案初稿", url="https://x.feishu.cn/docx/C")
        # what hangs on one old 备材料: notebook, its work copy, a 预做 run, its prompt, a plan, a job and its AI folder,
        # 预做 queue and marks, links, a project, a notice about it, its own conversation
        rid = self.c_open
        notes_path(self.root, rid).parent.mkdir(parents=True, exist_ok=True)
        notes_path(self.root, rid).write_text("[11-27 12:00] 已交付 v1\n", encoding="utf-8")
        for path in (self.root / "state/work" / rid / "交付.md", self.root / f"state/prework/{rid}-abc/context.json",
                     self.root / "state/prompts" / f"{rid}.md", self.root / "state/xiaobo/计划" / f"{rid}.json"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        from agent_matrix.workenv import work_base
        self.ai_folder = work_base(self.root) / rid
        self.ai_folder.mkdir(parents=True, exist_ok=True)
        self.elsewhere = self.root.parent / f"{self.root.name}-another-copy" / rid   # another data folder's AI folder
        self.elsewhere.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.elsewhere.parent, ignore_errors=True))
        x = database.open(self.root, "xinxiang")
        with x:
            for jid, folder in (("item-a", str(self.ai_folder)), ("item-b", str(self.elsewhere))):
                x.execute("INSERT INTO jobs (id, kind, title, ref, folder, status, created, updated) VALUES (?,?,?,?,?,?,?,?)",
                          (jid, "item", "t", json.dumps({"record_id": rid}), folder, "done", "2026-11-27", "2026-11-27"))
            x.execute("INSERT INTO jobs (id, kind, title, ref, folder, status, created, updated) VALUES (?,?,?,?,?,?,?,?)",
                      ("triage-1", "triage", "t", json.dumps({"items": [{"record_id": rid}, {"record_id": self.p_open}]}), "", "done", "x", "x"))
            x.execute("INSERT INTO item_links (earlier, later, created) VALUES (?,?,?)", (rid, self.p_open, "x"))
            x.execute("INSERT INTO item_projects (record_id, project_id, created) VALUES (?,?,?)", (rid, 1, "x"))
            x.execute("INSERT INTO settings (key, value) VALUES (?,?)", ("projects:ai", json.dumps({rid: 1, self.p_open: 1})))
        x.close()
        s = database.open(self.root, "state")
        with s:
            s.execute("INSERT INTO kv (key, value) VALUES (?, ?)", (f"prework:{rid}:abc:published", "{}"))
            s.execute("INSERT INTO prework_queue (record_id, input_version, candidate, status, datekey, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                      (rid, "abc", "{}", "done", "2026-11-27", "x", "x"))
        s.close()
        n = self.n(rid)
        i = database.open(self.root, "inbox")
        with i:
            for key, title in ((f"prework-now-{rid}", f"#{n} AI 已备好材料"), ("prework-now-other", f"#{n} AI 卡住了"),
                               ("feishu:brief:morning", f"今天：#{n} 和别的事")):
                i.execute("INSERT INTO messages (key, at, kind, title, summary, blocks, read, superseded) VALUES (?,?,?,?,?,?,0,0)",
                          (key, "2026-11-27T12:00", "done", title, "", "[]"))
        i.close()
        self.cid = xiaobo_chat.for_item(self.root, rid, n, "备材料")
        xiaobo_chat._append(self.root, {"from": "me", "text": "好了吗"}, self.cid)

    def item(self, title, status, **extra):
        rid = manual.add(self.root, title, who="我")["record_id"]
        itemstore.update(self.root, rid, {"状态": [status], **extra})
        return rid

    def prep(self, title, parent, status, url):
        return itemstore.create(self.root, {"标题": "备材料：" + title, "状态": [status], "执行方": ["AI"], "来源": ["手动"],
                                            "父事项": [{"id": parent}], **({"交付物链接": url} if url else {})})

    def rows(self):
        return {r["record_id"]: r for r in itemstore.rows(self.root)}

    def n(self, rid):
        return self.rows()[rid]["编号"]

    def said(self, rid):
        return [(m["from"], m["kind"], m["text"], m["driver"], m["url"]) for m in (thread.history(self.root, [rid]).get(rid) or {}).get("messages") or []]

    def test_folded_into_their_items_then_gone_with_everything_on_them(self):
        n = {rid: self.n(rid) for rid in (self.c_open, self.c_done, self.c_closed, self.c_cancel)}
        out = prep_cleanup.run(self.root)
        self.assertEqual(out["done"], 4)
        rows = self.rows()
        self.assertFalse({self.c_open, self.c_done, self.c_closed, self.c_cancel} & rows.keys())
        self.assertIn(self.split, rows, "an old AI draft that is not a 备材料 stays")
        # the item still open: its delivery now, the owner accepts it there
        p = rows[self.p_open]
        self.assertEqual((p["状态"], p["进度"], p["卡点"]), (["待验收"], "已交付", None))
        self.assertIn("https://x.feishu.cn/docx/A", p["交付物链接"])
        dv = thread.history(self.root, [self.p_open])[self.p_open]["deliverables"]
        self.assertEqual([(d["v"], d["summary"], d["url"], d["confirm"]) for d in dv], [(1, "建议先试塔罗意象", "https://x.feishu.cn/docx/A", "是否先打样？")])
        self.assertEqual(self.said(self.p_open)[-1], ("ai", "deliver", f"旧的备材料 #{n[self.c_open]} 已并入：建议先试塔罗意象", "外部 AI", "https://x.feishu.cn/docx/A"))
        shown = xiaobo_chat.with_thread(self.root, [], rid=self.p_open)[-1]
        self.assertEqual((shown["v"], shown["text"]), (1, f"交付 v1：旧的备材料 #{n[self.c_open]} 已并入：建议先试塔罗意象"), "opens as 打开文档 v1")
        self.assertIn(f"旧的备材料 #{n[self.c_open]} 已并入", notes_path(self.root, self.p_open).read_text(encoding="utf-8"), "the AI working on it sees it")
        # the item already over: kept as a record of what was delivered, nothing to accept
        self.assertEqual(rows[self.p_done]["状态"], ["完成"])
        dv = thread.history(self.root, [self.p_done])[self.p_done]["deliverables"]
        self.assertEqual([(d["v"], d["confirm"]) for d in dv], [(1, "")])
        self.assertEqual(self.said(self.p_done)[-1][:3], ("system", "say", f"旧的备材料 #{n[self.c_done]} 已并入，交付留作记录：两项设计稿"))
        # the rest: one line in their item, with the link when there was one; 「等#N备材料」 cleared, the waiting one goes on
        self.assertEqual(self.said(self.p_wait)[-1], ("system", "say", f"旧的备材料 #{n[self.c_closed]} 已并入：聚光方案撰写（完成）", None, "https://x.feishu.cn/docx/C"))
        self.assertEqual(self.said(self.p_old)[-1][:3], ("system", "say", f"旧的备材料 #{n[self.c_cancel]} 已并入：对齐新手引导原型（取消）"))
        self.assertEqual((rows[self.p_wait]["状态"], rows[self.p_wait]["卡点"], rows[self.p_wait]["进度"]), (["进行中"], None, "材料已并入"))
        self.assertEqual((rows[self.p_old]["状态"], rows[self.p_old]["卡点"]), (["完成"], None))
        # nothing left that points at it
        rid = self.c_open
        self.assertEqual(thread.history(self.root, [rid]).get(rid), None)
        for path in (notes_path(self.root, rid), self.root / "state/work" / rid, self.root / f"state/prework/{rid}-abc",
                     self.root / "state/prompts" / f"{rid}.md", self.root / "state/xiaobo/计划" / f"{rid}.json", self.ai_folder):
            self.assertFalse(path.exists(), path)
        self.assertTrue(self.elsewhere.exists(), "another data folder's AI folder is never touched")
        x = self.connect(self.root / "state/xinxiang.db")
        self.assertEqual([j for (j,) in x.execute("SELECT id FROM jobs ORDER BY id")], ["triage-1"], "its own jobs go; a batch stays as history")
        self.assertEqual(x.execute("SELECT count(*) FROM item_links WHERE earlier=? OR later=?", (rid, rid)).fetchone()[0], 0)
        self.assertEqual(x.execute("SELECT count(*) FROM item_projects WHERE record_id=?", (rid,)).fetchone()[0], 0)
        self.assertEqual(json.loads(x.execute("SELECT value FROM settings WHERE key='projects:ai'").fetchone()[0]), {self.p_open: 1})
        s = self.connect(self.root / "state/state.db")
        self.assertEqual(s.execute("SELECT count(*) FROM kv WHERE key LIKE ?", (f"%{rid}%",)).fetchone()[0], 0)
        self.assertEqual(s.execute("SELECT count(*) FROM prework_queue WHERE record_id=?", (rid,)).fetchone()[0], 0)
        i = self.connect(self.root / "state/inbox.db")
        self.assertEqual(dict(i.execute("SELECT key, superseded FROM messages")),
                         {f"prework-now-{rid}": 1, "prework-now-other": 1, "feishu:brief:morning": 0}, "notices about it go; a brief naming it stays")
        self.assertNotIn(self.cid, [c["id"] for c in xiaobo_chat._index(self.root)["list"]])
        # the backup copy is told to delete it too
        o = self.connect(self.root / "state/items.db")
        self.assertEqual(o.execute("SELECT count(*) FROM outbox WHERE op='delete' AND state='pending'").fetchone()[0], 4)
        # backed up first, under backups/ with the time
        dest = Path(out["backup"])
        self.assertEqual(dest.parent, self.root / "backups")
        self.assertRegex(dest.name, r"^prep-cleanup-\d{8}-\d{6}(-\d+)?$")
        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(i["record_id"] for i in manifest["items"]), sorted(n))
        self.assertTrue((dest / "items.db").is_file() and (dest / "xinxiang.db").is_file())
        self.assertTrue((dest / "files/state/work" / rid / "交付.md").is_file())
        self.assertIn("已删除", (dest / "log.txt").read_text(encoding="utf-8"))
        backed = self.connect(dest / "items.db")
        self.assertEqual(backed.execute("SELECT count(*) FROM items WHERE record_id=?", (rid,)).fetchone()[0], 1, "the backup holds what was deleted")
        # once done, again is nothing (and no new backup)
        self.assertEqual(prep_cleanup.run(self.root), {"done": 0})
        self.assertEqual(len(list((self.root / "backups").iterdir())), 1)
        self.assertEqual(len(thread.setting(self.root, prep_cleanup.SETTING, [])), 1)

    def test_half_done_runs_finish_the_next_time(self):
        real = prep_cleanup.purge
        calls = []

        def stop_after_one(root, rid, *a, **k):
            if calls:
                raise RuntimeError("the computer went to sleep")
            calls.append(rid)
            return real(root, rid, *a, **k)
        with patch.object(prep_cleanup, "purge", stop_after_one), self.assertRaises(RuntimeError):
            prep_cleanup.run(self.root)
        self.assertEqual(prep_cleanup.run(self.root)["done"], 3)
        self.assertEqual(len([m for m in self.said(self.p_open) if "已并入" in m[2]]), 1, "said once, however often it ran")
        self.assertEqual(len(thread.history(self.root, [self.p_open])[self.p_open]["deliverables"]), 1)

    def test_only_on_a_local_item_store(self):
        save(self.root / "config.yaml", Config(item_store="feishu", worker_enabled=False, intake_mode="manual"))
        self.assertEqual(prep_cleanup.run(self.root)["done"], 0)
        self.assertIn(self.c_open, self.rows())

    def test_the_app_folds_them_in_when_it_starts_and_still_opens_when_that_fails(self):
        from agent_matrix import app
        with patch.object(prep_cleanup, "run") as run, patch.object(app, "_Server"), patch("agent_matrix.instance_command.install"):
            app.make_server(self.root, 0)
        run.assert_called_once_with(self.root)
        with patch.object(prep_cleanup, "run", side_effect=RuntimeError("boom")), patch.object(app, "_Server"), \
                patch("agent_matrix.instance_command.install"):
            app.make_server(self.root, 0)   # no exception: the page still opens


class DeletedItemsLeaveTheBackupToo(_Connections, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        save(self.root / "config.yaml", Config(item_store="device", worker_enabled=False, intake_mode="manual"))
        self.local = manual.add(self.root, "本机新建、备份过", who="我")["record_id"]
        self.never = manual.add(self.root, "本机新建、还没备份", who="我")["record_id"]
        db = database.open(self.root, "items")
        with db:
            db.execute("INSERT OR REPLACE INTO idmap VALUES (?,?)", (self.local, "recFeishu1"))
            db.execute("UPDATE outbox SET state='done' WHERE record_id=?", (self.local,))
            db.execute("INSERT INTO items VALUES (?,?,?,?)", ("recFromFeishu1", 900, json.dumps({"编号": "900", "标题": "飞书来的"}), "x"))
        db.close()

    def test_deleted_here_then_in_the_table(self):
        for rid in (self.local, self.never, "recFromFeishu1"):
            self.assertTrue(itemstore.delete(self.root, rid))
        self.assertFalse(itemstore.delete(self.root, self.local), "already gone")
        db = self.connect(self.root / "state/items.db")
        self.assertEqual(db.execute("SELECT state, error FROM outbox WHERE record_id=? AND op='create'", (self.never,)).fetchone(),
                         ("done", "事项已删除，不再备份这条改动"), "a create that never went out is dropped")
        deleted = []

        class Client:
            config = Config(base_token="base", tables={"事项表": "tblItems"})

            def delete_item(self, rid):
                deleted.append(rid)
        out = itemstore.backup(self.root, Client())
        self.assertEqual(out["pending"], 0)
        self.assertEqual(deleted, ["recFeishu1", "recFromFeishu1"], "the table's own ids; nothing to delete for one never sent")
        self.assertEqual(db.execute("SELECT count(*) FROM idmap").fetchone()[0], 0)

    def test_notion_moves_its_page_to_the_trash(self):
        from agent_matrix import notion
        db = database.open(self.root, "items")
        with db:
            db.execute("INSERT INTO notion_pages VALUES (?,?)", (self.local, "page-1"))
        db.close()
        itemstore.delete(self.root, self.local)
        calls = []
        push = notion.push(Config(notion_token="ntn_x", notion_database_id="db1"), api=lambda *a: calls.append(a) or {})
        db = database.open(self.root, "items")
        try:
            push(db, "delete", self.local, "{}")
            self.assertEqual(calls, [("ntn_x", "PATCH", "pages/page-1", {"archived": True})])
            self.assertIsNone(db.execute("SELECT 1 FROM notion_pages WHERE record_id=?", (self.local,)).fetchone())
        finally:
            db.close()

    def test_feishu_deletes_one_item_record_after_a_dry_run_and_never_anything_else(self):
        from agent_matrix.feishu import Feishu, FeishuError
        client = Feishu(Config(base_token="base", tables={"事项表": "tblItems"}), self.root)
        seen = []
        with patch.object(Feishu, "_exec", lambda self, argv, **k: seen.append(argv) or {"ok": True}):
            client.delete_item("recAbc12345")
        self.assertEqual([a[-1] for a in seen], ["--dry-run", "--yes"])
        self.assertIn("+record-delete", seen[1]); self.assertIn("tblItems", seen[1]); self.assertIn("recAbc12345", seen[1])
        for bad in ("recLlocal0001", "tblItems", "", "rec;rm"):
            with self.assertRaises(MatrixError):
                client.delete_item(bad)

        def gone(self, argv, **k):
            raise FeishuError("RecordIdNotFound")
        with patch.object(Feishu, "_exec", gone):
            self.assertEqual(client.delete_item("recAbc12345"), {"gone": "recAbc12345"}, "already deleted in the table: done")


if __name__ == "__main__":
    unittest.main()

"""换设备迁移包：只带必要数据、不带凭证，导入前备份，坏包和越界路径一律拒绝。"""
from contextlib import closing
import gzip
import io
import json
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path

from agent_matrix import migrate
from agent_matrix.models import MatrixError


def make_root(tmp, items=2):
    state = Path(tmp) / "state"
    (state / "memory").mkdir(parents=True)
    (state / "xiaobo" / "附件").mkdir(parents=True)
    (state / "cloud").mkdir()
    (state / "cloud" / "account.json").write_text('{"refresh_token":"secret"}')
    (state / "app-token").write_text("secret")
    (state / "memory" / "做事通用规矩.md").write_text("规矩")
    (state / "xiaobo" / "对话.jsonl").write_text("你好")
    (state / "xiaobo" / "附件" / "big.bin").write_bytes(b"x" * 100)
    for name in ("items.db", "xinxiang.db"):
        db = sqlite3.connect(state / name)
        db.execute("CREATE TABLE items (id INTEGER)")
        db.executemany("INSERT INTO items VALUES (?)", [(i,) for i in range(items)])
        db.commit()
        db.close()
    return Path(tmp)


def names(data):
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data))) as t:
        return t.getnames()


class MigrateTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = tempfile.TemporaryDirectory(), tempfile.TemporaryDirectory()
        self.addCleanup(self.a.cleanup)
        self.addCleanup(self.b.cleanup)

    def test_bundle_has_user_data_but_no_credentials(self):
        data, manifest = migrate.make_bundle(make_root(self.a.name))
        got = names(data)
        self.assertIn("items.db", got)
        self.assertIn("memory/做事通用规矩.md", got)
        self.assertIn("xiaobo/对话.jsonl", got)
        self.assertFalse([n for n in got if "cloud" in n or "token" in n or "附件" in n])
        self.assertEqual(manifest["version"], migrate.VERSION)

    def test_restore_into_empty_computer(self):
        data, _ = migrate.make_bundle(make_root(self.a.name, items=3))
        b = Path(self.b.name)
        r = migrate.restore_bundle(b, data)
        with closing(sqlite3.connect(b / "state/items.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM items").fetchone()[0], 3)
        self.assertEqual((b / "state/memory/做事通用规矩.md").read_text(), "规矩")
        self.assertIsNone(r["backup"])

    def test_existing_items_need_confirmation_and_are_backed_up(self):
        data, _ = migrate.make_bundle(make_root(self.a.name, items=3))
        b = make_root(self.b.name, items=1)
        with self.assertRaises(MatrixError):
            migrate.restore_bundle(b, data)
        r = migrate.restore_bundle(b, data, replace=True)
        self.assertTrue((b / "state" / r["backup"] / "items.db").is_file())
        with closing(sqlite3.connect(b / "state/items.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM items").fetchone()[0], 3)

    def test_restore_with_an_open_wal_preserves_committed_changes_in_backup(self):
        source = make_root(self.a.name, items=3)
        dest = make_root(self.b.name, items=1)
        data, _ = migrate.make_bundle(source)
        with closing(sqlite3.connect(dest / "state/items.db")) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO items VALUES (42)")
            db.commit()
            result = migrate.restore_bundle(dest, data, replace=True)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM items").fetchone(), (3,))
            with closing(sqlite3.connect(dest / "state" / result["backup"] / "items.db")) as old:
                self.assertEqual(old.execute("SELECT id FROM items WHERE id=42").fetchone(), (42,))

    def test_destination_with_only_memory_requires_confirmation(self):
        source = make_root(self.a.name)
        dest = Path(self.b.name)
        note = dest / "state/memory/做事通用规矩.md"
        note.parent.mkdir(parents=True)
        note.write_text("原有规矩")
        with self.assertRaises(MatrixError):
            migrate.restore_bundle(dest, migrate.make_bundle(source)[0])
        self.assertEqual(note.read_text(), "原有规矩")

    def test_rejects_unsafe_and_broken_bundles(self):
        for bad in (b"not a bundle", gzip.compress(b"nope")):
            with self.assertRaises(MatrixError):
                migrate.restore_bundle(self.b.name, bad)
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as t:
            for name in ("../evil", "cloud/account.json"):
                info = tarfile.TarInfo(name); info.size = 1
                t.addfile(info, io.BytesIO(b"x"))
        with self.assertRaises(MatrixError):
            migrate.restore_bundle(self.b.name, gzip.compress(raw.getvalue()))
        self.assertFalse((Path(self.b.name) / "evil").exists())

    def test_wrong_version_rejected(self):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as t:
            body = json.dumps({"version": 99}).encode()
            info = tarfile.TarInfo("manifest.json"); info.size = len(body)
            t.addfile(info, io.BytesIO(body))
        with self.assertRaises(MatrixError):
            migrate.restore_bundle(self.b.name, gzip.compress(raw.getvalue()))

    def test_frames_roundtrip_in_any_order_and_detect_damage(self):
        data = bytes(range(256)) * 700
        fs = migrate.frames(data, size=10000)
        self.assertGreater(len(fs), 1)
        asm = migrate.Assembler()
        for f in reversed(fs):
            asm.add(f["i"], f["n"], f["sha"], f["d"])
        self.assertEqual(asm.result(), data)
        bad = migrate.Assembler()
        for f in fs:
            bad.add(f["i"], f["n"], f["sha"], f["d"][:-1] if f["i"] == 0 else f["d"])
        with self.assertRaises(MatrixError):
            bad.result()
        with self.assertRaises(MatrixError):
            migrate.Assembler().add(5, 2, "x", b"")


if __name__ == "__main__":
    unittest.main()

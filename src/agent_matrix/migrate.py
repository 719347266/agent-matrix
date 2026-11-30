"""换设备：把这台电脑上的事项、人物、记忆和对话打成一个迁移包，在另一台电脑上恢复。

只打必要的用户数据，不含登录凭证、云端账号、各平台授权和 AI 订阅。迁移包在发出前由传输层加密（见 migrate_link），
这里只负责「打包」「分片」和「安全导入」。导入前一定先备份本机现有数据。
"""
import gzip
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path

from . import db as database
from .models import MatrixError

VERSION = 1
MAX_BYTES = 12 * 1024 * 1024   # 压缩后的上限；超过就拒绝，不静默丢数据
MAX_FILE = 4 * 1024 * 1024     # 单个附件上限，超出的文件跳过并记在清单里
FRAME = 48 * 1024              # 每片明文大小，加密后仍在中转的 64 KB 信封内

DB_FILES = ("items.db", "xinxiang.db")            # 事项、事项归属、人物之外的主库
DIRS = ("memory", "xiaobo")                       # 记忆画像、小清的对话和档案
SKIP_PARTS = {"附件", "盲测"}                      # 体积大且可重新生成的子目录
ALLOWED = set(DB_FILES) | set(DIRS)


def _state(root):
    return Path(root) / "state"


def _snapshot_db(path):
    """SQLite 在写入中时不能直接拷文件：用在线备份得到一致的副本（连库统一走 db.py）。"""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy.db"
        database.backup(path, copy)
        return copy.read_bytes()


def _add(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = int(time.time())
    info.mode = 0o600
    tar.addfile(info, io.BytesIO(data))


def make_bundle(root):
    """→ (压缩后的字节, 清单)。清单里有包含的文件数和被跳过的文件，界面可以如实告诉用户。"""
    state = _state(root)
    skipped, files = [], []
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for name in DB_FILES:
            p = state / name
            if p.is_file():
                _add(tar, name, _snapshot_db(p))
                files.append(name)
        for d in DIRS:
            base = state / d
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                rel = p.relative_to(state).as_posix()
                if not p.is_file() or p.is_symlink() or SKIP_PARTS & set(p.relative_to(base).parts):
                    continue
                if p.stat().st_size > MAX_FILE:
                    skipped.append(rel)
                    continue
                _add(tar, rel, p.read_bytes())
                files.append(rel)
        manifest = {"version": VERSION, "created": int(time.time()), "files": len(files), "skipped": skipped}
        _add(tar, "manifest.json", json.dumps(manifest, ensure_ascii=False).encode())
    data = gzip.compress(raw.getvalue(), 6)
    if len(data) > MAX_BYTES:
        raise MatrixError("要迁移的数据太大，请先清理旧对话后再试。")
    return data, manifest


def _safe(name):
    parts = Path(name).parts
    return bool(parts) and not Path(name).is_absolute() and ".." not in parts and (name == "manifest.json" or parts[0] in ALLOWED)


def _local_items(root):
    p = _state(root) / "items.db"
    if not p.is_file():
        return 0
    try:
        db = database.read(p)
    except sqlite3.Error:
        return 0
    try:
        return db.execute("SELECT count(*) FROM items").fetchone()[0]
    except sqlite3.Error:
        return 0
    finally:
        db.close()


def restore_bundle(root, data, replace=False):
    """把迁移包导入本机。本机已有事项时默认拒绝（避免覆盖），确认后用 replace=True，并先留一份备份。"""
    try:
        raw = gzip.decompress(data)
        tar = tarfile.open(fileobj=io.BytesIO(raw), mode="r")
    except (OSError, EOFError, tarfile.TarError):
        raise MatrixError("迁移包已损坏，无法导入。")
    with tar:
        members = tar.getmembers()
        if any(not m.isfile() or not _safe(m.name) for m in members):
            raise MatrixError("迁移包包含不允许的内容，已拒绝导入。")
        try:
            manifest = json.loads(tar.extractfile("manifest.json").read())
        except (KeyError, ValueError):
            raise MatrixError("迁移包缺少清单，无法导入。")
        if manifest.get("version") != VERSION:
            raise MatrixError("迁移包版本与当前程序不一致，请两台电脑都更新到最新版再试。")
        if _local_items(root) and not replace:
            raise MatrixError("这台电脑已有事项。确认后会先备份现有数据再覆盖。")
        state = _state(root)
        state.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = state / f"backup-before-migrate-{stamp}"
        staging = state / f".migrate-{os.getpid()}"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        try:
            names = [m.name for m in members if m.name != "manifest.json"]
            for m in members:
                if m.name == "manifest.json":
                    continue
                target = staging / m.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(m).read())
            for name in names:   # 数据库先试开一次，坏的不会替换掉现有的
                if name in DB_FILES:
                    try:
                        check = database.read(staging / name)
                        check.execute("PRAGMA schema_version").fetchone()
                        check.close()
                    except sqlite3.Error:
                        raise MatrixError("迁移包里的数据库已损坏，已拒绝导入。")
            for name in names:
                dest, old = state / name, None
                if dest.exists():
                    old = backup / name
                    old.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest, old)
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staging / name, dest)
                for ext in ("-wal", "-shm"):   # 旧库残留的日志不能接到新库上
                    (state / (name + ext)).unlink(missing_ok=True)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return {"files": len(names), "backup": backup.name if backup.exists() else None, "skipped": manifest.get("skipped", [])}


def frames(data, size=FRAME):
    """切成带序号、总数和整包摘要的小片，逐片加密发送；接收端用 Assembler 拼回。"""
    total = max(1, -(-len(data) // size))
    digest = hashlib.sha256(data).hexdigest()
    return [{"i": i, "n": total, "sha": digest, "d": data[i * size:(i + 1) * size]} for i in range(total)]


class Assembler:
    def __init__(self):
        self.parts, self.total, self.sha = {}, None, None

    def add(self, i, n, sha, chunk):
        if self.total is None:
            self.total, self.sha = n, sha
        if (n, sha) != (self.total, self.sha) or not 0 <= i < n:
            raise MatrixError("收到的迁移数据不属于同一份，已中止。")
        self.parts[i] = chunk
        return self.done

    @property
    def done(self):
        return self.total is not None and len(self.parts) == self.total

    def result(self):
        data = b"".join(self.parts[i] for i in range(self.total))
        if hashlib.sha256(data).hexdigest() != self.sha:
            raise MatrixError("迁移数据校验失败，请重新发送。")
        return data

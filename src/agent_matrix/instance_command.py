"""Executable callbacks bound to one installation and one data directory."""
from hashlib import sha256
import os
from pathlib import Path
import shlex
import sys
import tempfile


def instance_id(root):
    return sha256(os.fsencode(os.path.normcase(str(Path(root).resolve())))).hexdigest()[:16]


def path_for(root, name="xinxiang"):
    root = Path(root).resolve()
    folder = root / "state" / "bin"
    # Codex's shell tool needs ASCII paths. Keep its alternative private to the same data root.
    if not str(root).isascii() and str(Path.home()).isascii():
        folder = Path.home() / ".agent-matrix" / "instances" / instance_id(root) / "bin"
    return folder / (name + ".cmd" if os.name == "nt" else name)


def argument(value):
    value = str(value)
    return "'" + value.replace("'", "''") + "'" if os.name == "nt" else shlex.quote(value)


def invocation(path):
    return ("& " if os.name == "nt" else "") + argument(path)


def command(root, name="xinxiang"):
    return invocation(path_for(root, name))


def check_config(parser, path):
    """A scoped wrapper can never be redirected to another instance by an old --config flag."""
    bound = os.environ.pop("XINXIANG_BOUND_ROOT", None)
    if bound and Path(path).resolve().parent != Path(bound).resolve():
        parser.error("此命令属于另一个数据目录，请使用目标实例提供的命令。")


def install(root, name="xinxiang"):
    root = Path(root).resolve()
    path = path_for(root, name)
    module = {"xinxiang": "agent_matrix.drive", "xinxiang-setup": "agent_matrix.setupcheck"}[name]
    site = Path(__file__).resolve().parents[1]
    python = Path(sys.executable)
    if os.name == "nt":
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")

        def batch(value):
            return str(value).replace("%", "%%")

        body = (f'@echo off\r\nsetlocal DisableDelayedExpansion\r\nchcp 65001 >nul\r\nset "PYTHONUTF8=1"\r\n'
                f'set "XINXIANG_BOUND_ROOT={batch(root)}"\r\nset "PYTHONPATH={batch(site)}"\r\ncd /d "{batch(root)}" || exit /b 1\r\n'
                f'"{batch(python)}" -P -m {module} %*\r\n')
    else:
        body = (f'#!/bin/sh\ncd {shlex.quote(str(root))} || exit 1\n'
                f'export XINXIANG_BOUND_ROOT={shlex.quote(str(root))} PYTHONPATH={shlex.quote(str(site))}\n'
                f'exec {shlex.quote(str(python))} -P -m {module} "$@"\n')
    contents = body.encode("utf-8")
    if path.is_file() and path.read_bytes() == contents and os.access(path, os.X_OK):
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(contents)
        os.chmod(tmp, 0o700)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return path

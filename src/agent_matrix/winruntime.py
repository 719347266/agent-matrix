"""Check the two native Windows components used by the listener and desktop integration."""
import importlib
import os
from pathlib import Path
import sys

# These files share the version of the embedded interpreter that ships in this installer.
FILES = ("_ssl.pyd", "libssl-3.dll", "libcrypto-3.dll", "_ctypes.pyd", "libffi-8.dll")
ARCHIVE = "runtime-repair.zip"


def make_repair_archive(runtime):
    from zipfile import ZIP_DEFLATED, ZipFile

    with ZipFile(runtime.parent / ARCHIVE, "w", compression=ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(runtime / name, name)


def problems():
    errors = []
    for module, label in (("ssl", "安全连接"), ("ctypes", "Windows 系统组件")):
        try:
            lib = importlib.import_module(module)
            if module == "ssl":
                lib.SSLContext(lib.PROTOCOL_TLS_CLIENT)
            elif os.name == "nt":
                lib.WinDLL("user32")
        except (ImportError, OSError) as exc:
            errors.append(f"{label}（{module}）：{exc}")
    return errors


def restore(runtime, archive):
    from tempfile import NamedTemporaryFile

    for name in FILES:
        original = archive.read(name)  # ZipFile verifies the CRC before we replace anything.
        target = runtime / name
        if target.exists() and target.read_bytes() == original:
            continue
        tmp = NamedTemporaryFile(dir=runtime, delete=False)
        path = Path(tmp.name)
        try:
            with tmp:
                tmp.write(original)
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)


def check():
    errors = problems()
    if not errors:
        return []
    # Source / virtualenv launches never rewrite an external Python installation.
    runtime = Path(sys.executable).resolve().parent
    archive = runtime.parent / ARCHIVE
    if runtime.name.lower() == "python" and (runtime.parent / "BUILD.json").is_file() and archive.is_file():
        from zipfile import BadZipFile, ZipFile
        from zlib import error as DecompressionError
        try:
            with ZipFile(archive) as bundle:
                restore(runtime, bundle)
        except (BadZipFile, DecompressionError, KeyError, OSError, EOFError, RuntimeError) as exc:
            return [*errors, f"无法读取或写入修复文件：{exc}"]
        importlib.invalidate_caches()
        return problems()
    return errors

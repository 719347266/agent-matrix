"""Exercise the installed runtime with the same native loading failures seen in the field."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def verify(app, root):
    runtime = app / "python"
    env = dict(os.environ, XINXIANG_HOME=str(root))
    args = [str(runtime / "python.exe"), "-I", "-X", "utf8", "-m", "agent_matrix.winclient"]
    config = root / "config.yaml"
    original = b"app_port: 47992\n"
    config.write_bytes(original)
    # Test in the CI machine's installed copy, before any of its processes start.
    names = ("libssl-3.dll", "libffi-8.dll", "_ssl.pyd", "_ctypes.pyd")
    hashes = {n: hashlib.sha256((runtime / n).read_bytes()).digest() for n in names}
    archive = app / "runtime-repair.zip"
    saved = archive.with_suffix(".saved")
    archive.rename(saved)
    try:
        for n in names:
            (runtime / n).unlink()
        result = subprocess.run(args + ["--headless"], env=env, timeout=20)
        assert result.returncode == 1, result.returncode
        report = (root / "logs/startup-failure.txt").read_text(encoding="utf-8-sig")
        assert all(word in report for word in ("ssl", "ctypes", "覆盖安装")), report
        assert not (root / "logs/listen.log").exists()
    finally:
        saved.rename(archive)
    # Leave a broken file present, too. Existence alone would incorrectly pass it.
    (runtime / names[0]).write_bytes(b"not a DLL")
    subprocess.run(args + ["--check-runtime"], env=env, check=True, timeout=20)
    for n in names:
        assert hashlib.sha256((runtime / n).read_bytes()).digest() == hashes[n], n
    subprocess.run(args[:4] + ["-c", "import ssl, ctypes; ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); ctypes.WinDLL('user32')"],
                   env=env, check=True, timeout=20)
    assert config.read_bytes() == original
    assert not (root / "state").exists()
    print("Verified installed DLL failure, offline repair, reload and data preservation.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        verify(Path(sys.argv[1]), Path(root))

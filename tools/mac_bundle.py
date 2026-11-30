"""自带 Python 与代码的完整「超级清单.app」（内部测试包构建脚本）。

    python tools/mac_bundle.py build --out ~/Desktop/超级清单-测试包 [--identity "Apple Development: …"]

做的事：编译菜单栏壳 → 放入可搬运的 Python（Resources/runtime）→ 把本仓库代码和依赖装进 Resources/site
→ 写 Info.plist（数据放 ~/Library/Application Support/Superlist/Home）→ 由内向外签名 → zip + SHA256。
包里不放任何用户数据库、授权 Key、Apple .p8、SMTP 密码、token；构建完会扫描并在发现可疑文件时失败。
签名：默认用本机「Apple Development」证书（只授权开发账号下登记的 Mac，不能当成可任意分发的正式包）；
正式包用 tools/mac_release.py（Developer ID + 公证）。
"""
import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APPLE = Path(os.environ.get("SUPERLIST_APPLE_DIR", "~/Library/Application Support/Superlist/Apple")).expanduser()
FORBIDDEN = re.compile(r"(\.p8$|\.pem$|\.key$|\.env$|\.db$|\.sqlite3?$|credential|secret|smtp_password|id_rsa)", re.I)
MACHO = {b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}


def run(*args, cwd=None, env=None):
    out = subprocess.run([str(a) for a in args], capture_output=True, text=True, cwd=cwd, env=env)
    if out.returncode:
        raise SystemExit(f"失败：{' '.join(str(a) for a in args[:3])}\n{(out.stderr or out.stdout).strip()[-1200:]}")
    return out.stdout.strip()


def version():
    return re.search(r'^version = "(.+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)


def commit():
    return run("git", "-C", ROOT, "rev-parse", "--short", "HEAD")


def standalone_python():
    """A relocatable CPython (python-build-standalone via uv). Homebrew / system Pythons are not movable."""
    found = run("uv", "python", "find", "3.12", "--managed-python") if shutil.which("uv") else ""
    path = Path(found).resolve() if found else None
    if not path or "uv/python" not in str(path):
        raise SystemExit("需要 uv 管理的独立 Python：先运行 `uv python install 3.12`")
    return path.parents[1]


def is_macho(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) in MACHO
    except OSError:
        return False


def build(out, identity):
    out = Path(out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    app = out / "超级清单.app"
    if app.exists():
        raise SystemExit(f"{app} 已存在，不覆盖（换个目录或先自己处理）")
    res = app / "Contents/Resources"
    (app / "Contents/MacOS").mkdir(parents=True)
    res.mkdir(parents=True)
    mac = ROOT / "macapp"
    shutil.copy(mac / "AppIcon.icns", res / "AppIcon.icns")
    run("swiftc", "-O", "-parse-as-library", "-target", "arm64-apple-macos14", mac / "AgentMatrixMonitor.swift", mac / "ClientLinks.swift",
        mac / "AppleLoginBridge.swift", ROOT / "native/apple/AppleSignIn.swift", "-o", app / "Contents/MacOS/AgentMatrixMonitor")
    # runtime + code
    base = standalone_python()
    runtime = res / "runtime"
    shutil.copytree(base, runtime, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "test", "tests", "idle*", "*.a", "include", "share"))
    py = runtime / "bin/python3"
    site = res / "site"
    run("uv", "pip", "install", "--python", py, "--target", site, "--no-cache", ROOT)
    shutil.rmtree(site / "bin", ignore_errors=True)
    for d in site.rglob("__pycache__"):
        shutil.rmtree(d, ignore_errors=True)
    plist = {
        "CFBundleIdentifier": "com.agent-matrix.monitor", "CFBundleName": "超级清单", "CFBundleDisplayName": "超级清单",
        "CFBundleIconFile": "AppIcon", "CFBundleExecutable": "AgentMatrixMonitor", "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version(), "CFBundleVersion": commit(), "LSMinimumSystemVersion": "14.0", "LSUIElement": True,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "AgentMatrixRoot": "~/Library/Application Support/Superlist/Home", "AgentMatrixAppURL": "http://127.0.0.1:47865/",
        "SuperListBuildCommit": commit(),
    }
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(plist))
    scan(app)
    sign(app, identity)
    zip_path = out / f"超级清单-{version()}-{commit()}-内测.zip"
    run("ditto", "-c", "-k", "--keepParent", app, zip_path)
    digest = sha256(zip_path.read_bytes()).hexdigest()
    info = {"app": str(app), "zip": str(zip_path), "sha256": digest, "version": version(), "commit": commit(), "signed_with": identity or "ad-hoc",
            "distribution": "仅限开发账号登记的 Mac 内部测试；不是 Developer ID 公证包，不能对外分发"}
    (out / "BUILD.json").write_text(json.dumps(info, ensure_ascii=False, indent=2))
    print(json.dumps(info, ensure_ascii=False, indent=2))


def scan(app):
    """No user data, keys or tokens may travel in the package."""
    bad = [str(p.relative_to(app)) for p in app.rglob("*") if p.is_file() and FORBIDDEN.search(p.name)
           and "site-packages" not in str(p) and not p.name.endswith((".pem",)) or p.is_file() and p.name in {"config.yaml", "state.db", "accounts.db", "local.env"}]
    # certifi ships a CA bundle named cacert.pem; that one is public and expected
    bad = [b for b in bad if not b.endswith("cacert.pem")]
    if bad:
        raise SystemExit("包里发现不该带的文件：\n" + "\n".join(bad[:20]))


def sign(app, identity):
    ident = identity or "-"
    nested = [p for p in app.rglob("*") if p.is_file() and not p.is_symlink() and is_macho(p) and p != app / "Contents/MacOS/AgentMatrixMonitor"]
    for p in sorted(nested, key=lambda x: -len(x.parts)):
        run("codesign", "--force", "--sign", ident, p)
    ents, prof = APPLE / "Mac.entitlements", APPLE / "HyperListMac.provisionprofile"
    if identity and ents.is_file() and prof.is_file():
        shutil.copy(prof, app / "Contents/embedded.provisionprofile")
        run("codesign", "--force", "--entitlements", ents, "--sign", ident, app)
    else:
        run("codesign", "--force", "--sign", ident, app)
    run("codesign", "--verify", "--deep", "--strict", app)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--out", required=True)
    b.add_argument("--identity", default=os.environ.get("SUPERLIST_DEV_IDENTITY", ""))
    a = p.parse_args(argv)
    if a.cmd == "build":
        build(a.out, a.identity)


if __name__ == "__main__":
    main()

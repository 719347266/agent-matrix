"""自带 Python 与代码的完整「超级清单.app」（内部测试包构建脚本）。

    python tools/mac_bundle.py build --out ~/Desktop/超级清单-测试包 [--identity "Apple Development: …"]
    python tools/mac_bundle.py build --out … --release     # 正式安装包（tools/package.py 用）：才用正式版的 ID

ID：只有正式安装包是 com.agent-matrix.monitor（通知、通知权限、通知上的图标、偏好设置都认它）；内部测试包是
com.agent-matrix.monitor.test、名字带「测试版」，装在哪都不会和本人装好的超级清单抢。

正式包默认做安装包保护（tools/protect.py：源码转字节码、提示词加密）；内部测试包用 --allow-unprotected 保持原样。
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mac_usage  # noqa: E402  why it reads protected folders (macOS shows this when it asks)

ROOT = Path(__file__).resolve().parents[1]
APPLE = Path(os.environ.get("SUPERLIST_APPLE_DIR", "~/Library/Application Support/Superlist/Apple")).expanduser()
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


RELEASE_ID, TEST_ID = "com.agent-matrix.monitor", "com.agent-matrix.monitor.test"


def build(out, identity, protect=True, release=False):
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
    shutil.copy(ROOT / "native/startup/startup.html", res / "startup.html")
    shutil.copy(ROOT / "src/agent_matrix/app/xiaobo/curious.png", res / "startup-face.png")
    run("swiftc", "-O", "-parse-as-library", "-target", "arm64-apple-macos14", mac / "AgentMatrixMonitor.swift", mac / "Permissions.swift", mac / "ClientLinks.swift",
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
    from protect import dev_problems, strip_dev_only, ui_problems
    strip_dev_only(site / "agent_matrix")   # 开发者账号的密码登录只在开发版里有：内部测试包也不带
    missing = ui_problems(site / "agent_matrix") + dev_problems(site / "agent_matrix")
    if missing:
        raise SystemExit("\n".join(missing))
    if protect:   # 正式包默认保护：只带字节码、提示词加密（用包内 Python 编，字节码才和它对得上）；内部测试包可加 --allow-unprotected
        run(py, ROOT / "tools/protect.py", "build", site / "agent_matrix")
        run(py, ROOT / "tools/protect.py", "check", site / "agent_matrix")
    plist = {
        "CFBundleIdentifier": RELEASE_ID if release else TEST_ID,
        "CFBundleName": "超级清单" if release else "超级清单 测试版", "CFBundleDisplayName": "超级清单" if release else "超级清单 测试版",
        "CFBundleIconFile": "AppIcon", "CFBundleExecutable": "AgentMatrixMonitor", "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version(), "CFBundleVersion": commit(), "LSMinimumSystemVersion": "14.0", "LSUIElement": True,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "AgentMatrixRoot": "~/Library/Application Support/Superlist/Home", "AgentMatrixAppURL": "http://127.0.0.1:47865/",
        "SuperListBuildCommit": commit(), **mac_usage.USAGE,
    }
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(plist))
    # Use the source build's account endpoint unless the packager chose a specific service.
    endpoint = os.environ.get("SUPERLIST_CLOUD_URL")
    (res / "default-config.yaml").write_text(json.dumps({"cloud_cn_url": endpoint} if endpoint else {}) + "\n")
    scan(app)
    sign(app, identity)
    zip_path = out / f"超级清单-{version()}-{commit()}-内测.zip"
    run("ditto", "-c", "-k", "--keepParent", app, zip_path)
    digest = sha256(zip_path.read_bytes()).hexdigest()
    info = {"app": str(app), "zip": str(zip_path), "sha256": digest, "version": version(), "commit": commit(), "signed_with": identity or "ad-hoc", "protected": protect,
            "distribution": "仅限开发账号登记的 Mac 内部测试；不是 Developer ID 公证包，不能对外分发"}
    (out / "BUILD.json").write_text(json.dumps(info, ensure_ascii=False, indent=2))
    print(json.dumps(info, ensure_ascii=False, indent=2))


def scan(app):
    """No user data, keys or tokens may travel in the package: by file name, and by private-key / secret markers inside text files."""
    names = re.compile(r"(\.p8$|\.key$|\.env$|\.db$|\.sqlite3?$|^config\.yaml$|^local\.env$|^id_rsa)", re.I)
    marker = re.compile(rb"(BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY|smtp_password\s*[:=]\s*\S|xox[abp]-[\w-]{10,}|sk-[A-Za-z0-9]{20,})")
    bad = []
    for p in app.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        if names.search(p.name):
            bad.append(str(p.relative_to(app)))
        elif p.stat().st_size < 2_000_000 and not is_macho(p):
            try:
                if marker.search(p.read_bytes()):
                    bad.append(str(p.relative_to(app)) + "（含密钥/令牌特征）")
            except OSError:
                pass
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
    b.add_argument("--allow-unprotected", action="store_true", help="只用于内部测试包：包里保留 .py 源码和明文提示词，不能公开分发")
    b.add_argument("--release", action="store_true", help="正式安装包：用正式版的 ID（只给 tools/package.py 用）")
    a = p.parse_args(argv)
    if a.cmd == "build":
        if a.release and a.allow_unprotected:
            raise SystemExit("正式安装包必须做安装包保护，不能加 --allow-unprotected")
        build(a.out, a.identity, protect=not a.allow_unprotected, release=a.release)


if __name__ == "__main__":
    main()

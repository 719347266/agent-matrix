"""Developer ID 签名 + Apple 公证 + 上传到公开发布仓库：可重复执行，仓库里不放任何密钥。

公开分发的 Mac 包必须用「Developer ID Application」证书签名并通过 Apple 公证，别人下载后才能直接打开。
本脚本只调用系统自带的 codesign / hdiutil / xcrun notarytool / stapler / spctl 和已登录的 gh：

    python tools/mac_release.py doctor                         # 检查证书、描述文件、公证凭据是否就绪（不打印任何密钥）
    python tools/mac_release.py sign  path/超级清单.app          # 由内向外签名 + 校验
    python tools/mac_release.py dmg   path/超级清单.app out.dmg  # 打成 dmg 并签名
    python tools/mac_release.py notarize out.dmg               # 提交公证、等待结果、钉票、Gatekeeper 校验
    python tools/mac_release.py all   path/超级清单.app out.dmg  # 以上三步
    python tools/mac_release.py upload v1.0.0 out.dmg [更多文件]  # 传到 MILESMAKMAK/hyperlist-releases 的 Release

一次性准备（本人在自己电脑上做，密钥只进钥匙串或 ~/Library/Application Support/Superlist/Apple/，不进仓库）：
  1. 钥匙串里有「Developer ID Application: YUHAO LIN (ZMN7Q8RTTG)」证书和私钥；
  2. 描述文件（App 用了「通过 Apple 登录」，所以需要 Developer ID 类型的描述文件）放在
     ~/Library/Application Support/Superlist/Apple/HyperListMac-DeveloperID.provisionprofile；
  3. 公证凭据存进钥匙串（App Store Connect API Key，.p8 只在本机）：
     xcrun notarytool store-credentials hyperlist-notary --key <AuthKey_XXXX.p8 路径> --key-id <Key ID> --issuer <Issuer ID>

可用环境变量覆盖：SUPERLIST_DEVID_IDENTITY、SUPERLIST_TEAM_ID、SUPERLIST_NOTARY_PROFILE、SUPERLIST_APPLE_DIR、
SUPERLIST_APP_ENTITLEMENTS、SUPERLIST_DEVID_PROFILE。
"""
import argparse
import importlib.util
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEAM = os.environ.get("SUPERLIST_TEAM_ID", "ZMN7Q8RTTG")
NOTARY = os.environ.get("SUPERLIST_NOTARY_PROFILE", "hyperlist-notary")
APPLE_DIR = Path(os.environ.get("SUPERLIST_APPLE_DIR", "~/Library/Application Support/Superlist/Apple")).expanduser()
PUBLIC = "MILESMAKMAK/hyperlist-releases"
# 内嵌的 Python 解释器要能执行 JIT/ctypes 生成的代码；只给嵌套的可执行文件，不给主程序
NESTED_ENTITLEMENTS = HERE / "mac" / "nested.entitlements"
BUNDLE_SUFFIXES = (".app", ".framework", ".bundle", ".xpc", ".appex", ".plugin")
MACHO_MAGIC = {b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
               b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}


class Stop(Exception):
    pass


def run(*args, check=True, quiet=False):
    out = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise Stop(f"{Path(str(args[0])).name} {' '.join(str(a) for a in args[1:3])} …失败：{(out.stderr or out.stdout).strip()[-800:]}")
    if not quiet and out.stdout.strip():
        print(out.stdout.strip())
    return out


# ---------- 找证书、描述文件 ----------

def identities(text):
    """`security find-identity` 输出里的 Developer ID Application 证书名（只有名字，不含指纹以外的东西）。"""
    return re.findall(r'"(Developer ID Application: [^"]+)"', text)


def identity():
    name = os.environ.get("SUPERLIST_DEVID_IDENTITY")
    if name:
        return name
    found = [n for n in identities(run("security", "find-identity", "-v", "-p", "codesigning", quiet=True).stdout)
             if n.endswith(f"({TEAM})")]
    if not found:
        raise Stop(f"钥匙串里没有团队 {TEAM} 的「Developer ID Application」证书。先在 developer.apple.com 创建并安装（见 doctor）。")
    return found[0]


def profile_path():
    return Path(os.environ.get("SUPERLIST_DEVID_PROFILE") or APPLE_DIR / "HyperListMac-DeveloperID.provisionprofile")


def profile_info(path):
    raw = run("security", "cms", "-D", "-i", path, quiet=True).stdout
    data = plistlib.loads(raw.encode())
    return {"name": data.get("Name"), "team": (data.get("TeamIdentifier") or [""])[0],
            "developer_id": bool(data.get("ProvisionsAllDevices")), "expires": str(data.get("ExpirationDate")),
            "entitlements": data.get("Entitlements") or {}}


def app_entitlements(profile):
    """主程序的 entitlements：只取描述文件允许、且本 App 真正用到的那几项。"""
    custom = os.environ.get("SUPERLIST_APP_ENTITLEMENTS")
    if custom:
        return Path(custom)
    allowed = profile["entitlements"]
    keep = {k: allowed[k] for k in ("com.apple.application-identifier", "com.apple.developer.team-identifier",
                                    "com.apple.developer.applesignin") if k in allowed}
    if "keychain-access-groups" in allowed:
        keep["keychain-access-groups"] = [f"{TEAM}.*"]
    path = Path(tempfile.mkdtemp()) / "app.entitlements"
    path.write_bytes(plistlib.dumps(keep))
    return path


# ---------- 签名 ----------

def is_macho(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) in MACHO_MAGIC
    except OSError:
        return False


def sign_order(app):
    """由内向外：先所有 Mach-O 文件（深的先），再嵌套的 bundle（深的先），最后才是 App 本身。"""
    app = Path(app)
    try:
        main_exe = app / "Contents" / "MacOS" / plistlib.loads((app / "Contents" / "Info.plist").read_bytes())["CFBundleExecutable"]
    except (OSError, KeyError, ValueError):
        main_exe = None
    files, bundles = [], []
    for p in app.rglob("*"):
        if p.is_symlink():
            continue
        if p.is_dir() and p.suffix in BUNDLE_SUFFIXES:
            bundles.append(p)
        elif p.is_file() and p != main_exe and is_macho(p):
            files.append(p)
    depth = lambda p: len(p.relative_to(app).parts)
    return sorted(files, key=depth, reverse=True) + sorted(bundles, key=depth, reverse=True)


def protection_problems(app):
    """Source or plain prompts still inside the bundle (see tools/protect.py)."""
    spec = importlib.util.spec_from_file_location("protect", HERE / "protect.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.problems(Path(app))


def sign(app, allow_unprotected=False):
    app = Path(app)
    if not (app / "Contents" / "Info.plist").is_file():
        raise Stop(f"{app} 不是 .app")
    bad = protection_problems(app)
    if bad and not allow_unprotected:
        raise Stop("包里还有源码或明文提示词，先用包里自带的 Python 运行 tools/protect.py build <agent_matrix 目录>：\n  " + "\n  ".join(bad[:10]))
    who = identity()
    prof = profile_path()
    nested = sign_order(app)
    print(f"用「{who}」签名 {len(nested)} 个嵌套文件 + App 本身")
    for p in nested:
        extra = ["--entitlements", NESTED_ENTITLEMENTS] if p.is_file() and os.access(p, os.X_OK) and p.suffix not in (".so", ".dylib") else []
        run("codesign", "--force", "--timestamp", "--options", "runtime", *extra, "--sign", who, p, quiet=True)
    args = ["codesign", "--force", "--timestamp", "--options", "runtime", "--sign", who]
    if prof.is_file():
        info = profile_info(prof)
        if info["team"] != TEAM or not info["developer_id"]:
            raise Stop(f"描述文件 {prof.name} 不是团队 {TEAM} 的 Developer ID 描述文件")
        shutil.copy2(prof, app / "Contents" / "embedded.provisionprofile")
        args += ["--entitlements", app_entitlements(info)]
    else:
        print(f"注意：没有 {prof.name}，App 不带「通过 Apple 登录」能力签名（其他登录方式不受影响）")
        (app / "Contents" / "embedded.provisionprofile").unlink(missing_ok=True)
    run(*args, app, quiet=True)
    run("codesign", "--verify", "--deep", "--strict", "--verbose=2", app, quiet=True)
    print("签名校验通过")


def dmg(app, out):
    app, out = Path(app), Path(out)
    if out.exists():
        raise Stop(f"{out} 已存在，不覆盖")
    with tempfile.TemporaryDirectory() as d:
        stage = Path(d) / "超级清单"
        stage.mkdir()
        run("ditto", app, stage / app.name, quiet=True)
        (stage / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-volname", "超级清单", "-srcfolder", stage, "-ov", "-format", "UDZO", out, quiet=True)
    run("codesign", "--force", "--timestamp", "--sign", identity(), out, quiet=True)
    print(f"已生成并签名：{out}")


def notarize(path):
    path = Path(path)
    print("提交 Apple 公证并等待结果（通常几分钟）…")
    out = run("xcrun", "notarytool", "submit", path, "--keychain-profile", NOTARY, "--wait", check=False, quiet=True)
    text = out.stdout + out.stderr
    sub = re.search(r"id: ([0-9a-f-]{36})", text)
    if out.returncode != 0 or "status: Accepted" not in text:
        log = run("xcrun", "notarytool", "log", sub.group(1), "--keychain-profile", NOTARY, check=False, quiet=True).stdout if sub else ""
        raise Stop("公证没有通过：\n" + text.strip()[-1200:] + ("\n" + log[-2000:] if log else ""))
    run("xcrun", "stapler", "staple", path, quiet=True)
    kind = ["--type", "open", "--context", "context:primary-signature"] if path.suffix == ".dmg" else ["--type", "execute"]
    run("spctl", "--assess", *kind, "--verbose=2", path, quiet=True)
    print(f"公证通过，已钉票，Gatekeeper 校验通过：{path}")


def upload(tag, files):
    files = [Path(f) for f in files]
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        raise Stop("找不到：" + "、".join(missing))
    have = run("gh", "release", "view", tag, "--repo", PUBLIC, check=False, quiet=True).returncode == 0
    if have:
        run("gh", "release", "upload", tag, *files, "--repo", PUBLIC, "--clobber")
    else:
        run("gh", "release", "create", tag, *files, "--repo", PUBLIC, "--title", f"超级清单 {tag}",
            "--notes", "下载对应系统的安装包：Mac 用 .dmg，Windows 用带 Setup 的 .exe。", "--latest")
    print(f"已上传：https://github.com/{PUBLIC}/releases/tag/{tag}")


def doctor(app=None):
    ok = True
    if app:
        bad = protection_problems(app)
        if bad:
            ok = False
            print(f"安装包保护：{len(bad)} 项没处理（有源码或明文提示词），例如 {bad[0]}")
        else:
            print("安装包保护：包里没有源码和明文提示词")
    else:
        print("安装包保护：没指定 --app，未检查包内容（python tools/mac_release.py doctor --app 路径/超级清单.app）")
    try:
        print("证书：", identity())
    except Stop as e:
        ok = False
        print("证书：缺少 ——", e)
    prof = profile_path()
    if prof.is_file():
        info = profile_info(prof)
        good = info["team"] == TEAM and info["developer_id"]
        ok &= good
        print(f"描述文件：{info['name']}（团队 {info['team']}，到期 {info['expires']}）" + ("" if good else " —— 不是 Developer ID 类型"))
    else:
        print(f"描述文件：没有 {prof}（不影响签名，但 App 内「通过 Apple 登录」需要它）")
    notary = run("xcrun", "notarytool", "history", "--keychain-profile", NOTARY, check=False, quiet=True)
    if notary.returncode == 0:
        print(f"公证凭据：钥匙串里的 {NOTARY} 可用")
    else:
        ok = False
        print(f"公证凭据：钥匙串里没有可用的 {NOTARY}（用 xcrun notarytool store-credentials 存一次）")
    sys.path.insert(0, str(HERE.parent / "src"))
    from agent_matrix import trust
    if trust.production_ready():
        print("会员公钥：已内置生产公钥")
    else:
        ok = False
        print("会员公钥：trust.BUILT_IN 里只有开发钥。发版前把生产账号服务的公钥（curl <服务地址>/.well-known/entitlement-key）加进去，否则用户的会员凭证会被当成不受信、降级为免费版")
    print("就绪" if ok else "还没就绪：按上面缺的补齐")
    return ok


def main(argv=None):
    p = argparse.ArgumentParser(description="超级清单 Mac 包：Developer ID 签名、公证、上传")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor").add_argument("--app", default=None)
    sg = sub.add_parser("sign")
    sg.add_argument("app")
    sg.add_argument("--allow-unprotected", action="store_true", help="只用于内部测试包，不能公开分发")
    d = sub.add_parser("dmg")
    d.add_argument("app")
    d.add_argument("out")
    sub.add_parser("notarize").add_argument("path")
    a = sub.add_parser("all")
    a.add_argument("app")
    a.add_argument("out")
    u = sub.add_parser("upload")
    u.add_argument("tag")
    u.add_argument("files", nargs="+")
    args = p.parse_args(argv)
    try:
        if args.cmd == "doctor":
            return 0 if doctor(args.app) else 1
        if args.cmd in ("sign", "all"):
            sign(args.app, getattr(args, "allow_unprotected", False))
        if args.cmd in ("dmg", "all"):
            dmg(args.app, args.out)
        if args.cmd == "all":
            notarize(args.out)
        if args.cmd == "notarize":
            notarize(args.path)
        if args.cmd == "upload":
            upload(args.tag, args.files)
    except Stop as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

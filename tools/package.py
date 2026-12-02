"""一条命令打出超级清单的 Mac 和 Windows 安装包，放进「下载/超级清单-<版本>」。

    python3 tools/package.py                  # 测试 → Mac 包（Developer ID 签名）+ Windows 包（GitHub 虚拟机构建）
    python3 tools/package.py --notarize       # Mac 包再提交 Apple 公证（发给别人前用，多等几分钟）
    python3 tools/package.py --publish        # 打完传到公开下载仓库 hyperlist-releases 的 v<版本>
    python3 tools/package.py --mac-only / --windows-only / --skip-tests / --ref <提交>

做的事：
  1. 只打已提交、已推送的代码：在临时目录检出 --ref（默认当前提交），本地有没提交的改动也不会混进包里；
  2. 同一提交已有成功或正在跑的 Windows 构建就直接用，不重复编；没有才在 GitHub 上启动（约 17 分钟），
     和 Mac 打包同时进行；
  3. 跑桌面测试和三套前端检查（--skip-tests 可跳过；Windows 虚拟机上还会再跑一遍）；
  4. Mac：tools/mac_bundle.py 生成 .app（自带 Python、字节码、提示词加密）→ tools/mac_release.py 签名 → dmg，
     挂载 dmg 校验签名、版本号、提交号，并确认没有指向本机开发账号服务、没有开发者账号的登录入口；
  5. 等 Windows 构建完成，下载安装包；
  6. 两个包和「校验值.txt」放进 ~/Downloads/超级清单-<版本>/；同版本不同提交另建「超级清单-<版本>-<提交>」，不覆盖。

Windows 构建失败时，脚本会给出构建页地址；在网页上重跑失败的部分后，再执行同一条命令就会接着用这次构建。
"""
import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = os.environ.get("SUPERLIST_CI_REPO", "MILESMAKMAK/agent-matrix")   # 私有仓库，Windows 构建在这里跑
WORKFLOW = "windows.yml"
ARTIFACT = "Xinxiang-Windows"
LOCAL_ACCOUNT = re.compile(r"127\.0\.0\.1|localhost|0\.0\.0\.0")


class Stop(Exception):
    pass


def run(*args, cwd=None, env=None, log=None, check=True):
    out = subprocess.run([str(a) for a in args], cwd=cwd, env=env, capture_output=True, text=True)
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"$ {' '.join(str(a) for a in args)}\n{out.stdout}{out.stderr}\n")
    if check and out.returncode:
        tail = (out.stderr or out.stdout).strip()[-1500:]
        raise Stop(f"{Path(str(args[0])).name} {' '.join(str(a) for a in args[1:3])} 失败" + (f"（完整输出：{log}）" if log else "") + f"\n{tail}")
    return out.stdout.strip()


def say(text):
    print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def version_at(src):
    return re.search(r'^version = "(.+)"', (src / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)


def output_dir(downloads, version, commit):
    """同版本同提交就放回原处；同版本另一个提交另建目录，绝不覆盖已经发出去的包。"""
    first = downloads / f"超级清单-{version}"
    record = first / "校验值.txt"
    if not first.exists() or (record.is_file() and f"提交：{commit}" in record.read_text(encoding="utf-8")):
        return first
    return downloads / f"超级清单-{version}-{commit}"


def preflight(args):
    for tool in ("git", "gh") + (() if args.windows_only else ("uv", "swiftc", "codesign", "hdiutil")):
        if not shutil.which(tool):
            raise Stop(f"缺少 {tool}")
    if LOCAL_ACCOUNT.search(os.environ.get("SUPERLIST_CLOUD_URL", "")):
        raise Stop("SUPERLIST_CLOUD_URL 指向本机开发账号服务，安装包不能带它：先 unset SUPERLIST_CLOUD_URL")
    sha = run("git", "-C", ROOT, "rev-parse", args.ref)
    if not args.mac_only:
        run("git", "-C", ROOT, "fetch", "-q", "origin")
        remote = run("git", "-C", ROOT, "branch", "-r", "--contains", sha)
        if not remote.strip():
            raise Stop(f"提交 {sha[:7]} 还没推到 origin，Windows 虚拟机拿不到：测试通过后先 git push")
    return sha


# ---------- Windows（GitHub 虚拟机） ----------

def windows_run(sha, log):
    """同一提交已有成功或正在跑的构建就用它；否则在包含该提交的分支上启动一次。"""
    runs = json.loads(run("gh", "run", "list", "-R", REPO, "--workflow", WORKFLOW, "-L", "30",
                          "--json", "databaseId,headSha,headBranch,status,conclusion,url", log=log))
    mine = [r for r in runs if r["headSha"] == sha]
    for r in mine:
        if r["status"] != "completed" or r["conclusion"] == "success":
            return r
    branch = next((b.strip().removeprefix("origin/") for b in run("git", "-C", ROOT, "branch", "-r", "--points-at", sha).splitlines()
                   if b.strip().startswith("origin/") and "->" not in b), None)
    if not branch:
        raise Stop(f"origin 上没有分支正好指向 {sha[:7]}（虚拟机只能按分支构建）。把它推到一个分支上再来")
    run("gh", "workflow", "run", WORKFLOW, "-R", REPO, "--ref", branch, log=log)
    for _ in range(30):
        time.sleep(4)
        runs = json.loads(run("gh", "run", "list", "-R", REPO, "--workflow", WORKFLOW, "-L", "5",
                              "--json", "databaseId,headSha,headBranch,status,conclusion,url", log=log))
        fresh = [r for r in runs if r["headSha"] == sha and r["databaseId"] not in {m["databaseId"] for m in mine}]
        if fresh:
            return fresh[0]
    raise Stop("启动了 Windows 构建，但两分钟内没在 GitHub 上看到它")


def windows(sha, work, log, result):
    try:
        r = windows_run(sha, log)
        say(f"Windows：构建 {r['url']}（{'沿用已有' if r['status'] == 'completed' else '进行中'}）")
        if r["status"] != "completed":
            done = subprocess.run(["gh", "run", "watch", str(r["databaseId"]), "-R", REPO, "--exit-status", "--interval", "30"],
                                  capture_output=True, text=True)
            if done.returncode:
                raise Stop(f"Windows 构建没通过：{r['url']}\n在网页上点「Re-run failed jobs」，通过后再执行同一条命令会接着用这次构建")
        dest = work / "windows"
        shutil.rmtree(dest, ignore_errors=True)
        run("gh", "run", "download", str(r["databaseId"]), "-R", REPO, "-n", ARTIFACT, "-D", dest, log=log)
        exe = sorted(dest.glob("Xinxiang-Setup-*.exe"))
        if len(exe) != 1:
            raise Stop(f"Windows 构建产物里应该正好一个安装包，实际 {len(exe)} 个")
        result.update(exe=exe[0], url=r["url"])
        say(f"Windows：安装包已下载（{exe[0].stat().st_size / 1e6:.0f} MB）")
    except Stop as e:
        result["error"] = str(e)
    except Exception as e:   # 线程里的意外也要报回主流程
        result["error"] = f"Windows：{type(e).__name__}: {e}"


# ---------- 测试与 Mac ----------

def tests(src, log):
    py = ROOT / ".venv/bin/python"
    if not py.exists():
        raise Stop("没有 .venv（测试要用它的依赖）：先 uv sync，或加 --skip-tests")
    env = {**os.environ, "PYTHONPATH": str(src / "src")}
    say("测试：桌面单元测试…")
    run(py, "-m", "unittest", "discover", "-s", "tests", cwd=src, env=env, log=log)
    for name in ("test_client", "test_client_live", "test_client_navigation"):
        run("node", f"tests/{name}.cjs", cwd=src, log=log)
    say("测试：全部通过")


def mac(src, work, version, sha, notarize, log):
    out = work / "mac"
    py = sys.executable
    say("Mac：生成 .app（自带 Python，代码转字节码，提示词加密）…")
    env = {k: v for k, v in os.environ.items() if k != "SUPERLIST_DEV_IDENTITY"}   # 先不签开发证书，下一步统一签 Developer ID
    run(py, src / "tools/mac_bundle.py", "build", "--out", out, "--release", cwd=src, env=env, log=log)
    app = out / "超级清单.app"
    default = (app / "Contents/Resources/default-config.yaml").read_text(encoding="utf-8")
    if LOCAL_ACCOUNT.search(default):
        raise Stop(f"Mac 包的默认配置指向本机开发账号服务：{default.strip()}")
    say("Mac：Developer ID 签名…")
    run(py, src / "tools/mac_release.py", "sign", app, cwd=src, log=log)
    dmg = work / f"超级清单-{version}-Mac-arm64.dmg"
    run(py, src / "tools/mac_release.py", "dmg", app, dmg, cwd=src, log=log)
    verify_dmg(dmg, version, sha, log)
    forget(app, log)   # the copy in the work folder is not an installed app: macOS must not keep it under the release ID
    if notarize:
        say("Mac：提交 Apple 公证（通常几分钟）…")
        run(py, src / "tools/mac_release.py", "notarize", dmg, cwd=src, log=log)
    say("Mac：安装包已生成并校验")
    return dmg


def verify_dmg(dmg, version, sha, log):
    run("codesign", "--verify", "--strict", dmg, log=log)
    mount = Path(tempfile.mkdtemp(prefix="hyperlist-dmg-"))
    run("hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, dmg, log=log)
    try:
        app = mount / "超级清单.app"
        run("codesign", "--verify", "--deep", "--strict", app, log=log)
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
        if info.get("CFBundleIdentifier") != "com.agent-matrix.monitor":
            raise Stop(f"dmg 里的 App ID 不是正式版的：{info.get('CFBundleIdentifier')}")
        if info.get("CFBundleShortVersionString") != version or not sha.startswith(info.get("SuperListBuildCommit", "-")):
            raise Stop(f"dmg 里的版本/提交不对：{info.get('CFBundleShortVersionString')} {info.get('SuperListBuildCommit')}")
        site = app / "Contents/Resources/site/agent_matrix"
        if list(site.rglob("*.py")) or list((site / "prompts").rglob("*.md")):
            raise Stop("dmg 里的程序带着源码或明文提示词（没做安装包保护）")
        leaks = dev_problems(site)
        if leaks:
            raise Stop("dmg 里带着开发者账号的登录入口（只能留在开发版）：" + "；".join(leaks[:5]))
    finally:
        forget(app, log)
        run("hdiutil", "detach", mount, log=log, check=False)


LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"


def forget(app, log=None):
    """Take a built copy off macOS's list of apps (only the registration; the files stay). Copies left registered under
    the release ID lend their icon to the owner's notifications and share its notification settings."""
    if Path(LSREGISTER).exists():
        run(LSREGISTER, "-u", app, log=log, check=False)


def dev_problems(package):
    """The same check the build runs (tools/protect.py): the developer-only sign-in must not be in a release."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("protect", Path(__file__).resolve().parent / "protect.py")
    protect = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(protect)
    return protect.dev_problems(package)


# ---------- 汇总 ----------

def deliver(files, version, sha, notes, downloads):
    dest = output_dir(downloads, version, sha[:7])
    dest.mkdir(parents=True, exist_ok=True)
    lines = [f"超级清单 {version}", f"提交：{sha[:7]}（{sha}）", f"生成时间：{time.strftime('%Y-%m-%d %H:%M')}", *notes, ""]
    placed = []
    for label, src in files:
        target = dest / label
        shutil.copy2(src, target)
        lines.append(f"{label}  SHA-256 {sha256(target)}")
        placed.append(target)
    (dest / "校验值.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest, placed


def publish(version, mac_file, win_file, notarized, src, log):
    if mac_file and not notarized:
        say("提醒：Mac 包没公证，别人第一次打开会被系统拦一下（右键 → 打开）。要省掉这一步，加 --notarize")
    stage = Path(tempfile.mkdtemp(prefix="hyperlist-publish-"))
    names = []
    if mac_file:
        names.append(shutil.copy2(mac_file, stage / f"HyperList-{version}-macOS-arm64.dmg"))
    if win_file:
        names.append(shutil.copy2(win_file, stage / f"Xinxiang-Setup-{version}-x64.exe"))
    run(sys.executable, src / "tools/mac_release.py", "upload", f"v{version}", *names, cwd=src, log=log)
    return f"https://github.com/MILESMAKMAK/hyperlist-releases/releases/tag/v{version}"


def main(argv=None):
    p = argparse.ArgumentParser(description="打超级清单 Mac + Windows 安装包")
    p.add_argument("--ref", default="HEAD", help="打哪个提交（默认当前提交，必须已提交；打 Windows 还要已推送）")
    side = p.add_mutually_exclusive_group()
    side.add_argument("--mac-only", action="store_true")
    side.add_argument("--windows-only", action="store_true")
    p.add_argument("--skip-tests", action="store_true")
    p.add_argument("--notarize", action="store_true", help="Mac 包提交 Apple 公证")
    p.add_argument("--publish", action="store_true", help="传到公开下载仓库 MILESMAKMAK/hyperlist-releases")
    p.add_argument("--downloads", default=str(Path.home() / "Downloads"), help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="hyperlist-package-"))
    log = work / "打包日志.txt"
    src = work / "source"
    try:
        sha = preflight(args)
        run("git", "-C", ROOT, "worktree", "add", "--detach", src, sha, log=log)
        version = version_at(src)
        say(f"超级清单 {version}，提交 {sha[:7]}；过程记录：{log}")
        win = {}
        thread = None
        if not args.mac_only:
            thread = threading.Thread(target=windows, args=(sha, work, log, win), daemon=True)
            thread.start()
        if not args.skip_tests:
            tests(src, log)
        dmg = None if args.windows_only else mac(src, work, version, sha, args.notarize, log)
        if thread:
            if thread.is_alive():
                say("等 Windows 构建完成…")
            thread.join()
            if win.get("error"):
                raise Stop(win["error"] + (f"\nMac 包已生成：{dmg}" if dmg else ""))
        files, notes = [], []
        if dmg:
            files.append((dmg.name, dmg))
            notes.append("Mac：Apple 芯片，Developer ID 签名" + ("，已公证" if args.notarize else "，未公证"))
        if win.get("exe"):
            files.append((f"超级清单-{version}-Windows-x64.exe", win["exe"]))
            notes.append(f"Windows：x64，未做代码签名；构建与安装实测 {win['url']}")
        dest, placed = deliver(files, version, sha, notes, Path(args.downloads))
        page = publish(version, dmg and dest / dmg.name, win.get("exe") and placed[-1], args.notarize, src, log) if args.publish else None
        say("完成：" + str(dest))
        for f in placed:
            print(f"  {f.name}  {f.stat().st_size / 1e6:.0f} MB")
        if page:
            print(f"  公开下载页：{page}")
        run("git", "-C", ROOT, "worktree", "remove", "--force", src, check=False)
        shutil.rmtree(work / "mac", ignore_errors=True)
        return 0
    except Stop as e:
        say(f"没打完：{e}")
        print(f"临时目录保留在 {work}，过程记录 {log}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

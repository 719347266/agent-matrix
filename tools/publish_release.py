"""Copy one release from the (private) code repository to the public one that only holds installers.

The code stays private; 超级清单 checks for updates, and people download the installer, from the public repository. Run it
after the tag's Windows build has attached the installer (it waits for that), with the owner's own `gh` login; no key
is stored anywhere:

    python tools/publish_release.py v0.4.32
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CODE = "MILESMAKMAK/hyperlist"
PUBLIC = "MILESMAKMAK/hyperlist-releases"
INSTALLER = "Xinxiang-Setup-"


def gh(*args, check=True):
    out = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise SystemExit(f"gh {' '.join(args[:3])} …：{out.stderr.strip()[:300]}")
    return out


def public_notes(body):
    """The notes as anyone reads them: no 「用有仓库访问权限的账号登录」 (the installers here need no login)."""
    keep = [line for line in str(body).splitlines() if not re.search(r"仓库访问权限|登录后.{0,20}下载|private", line)]
    keep.append("- Windows：下载下面的 Xinxiang-Setup，双击安装或升级，不需要登录，也不需要另外装 Python。")
    return "\n".join(keep).strip()


def release(repo, tag):
    out = gh("release", "view", tag, "--repo", repo, "--json", "tagName,name,body,assets", check=False)
    return json.loads(out.stdout) if out.returncode == 0 else None


def main(argv=None):
    p = argparse.ArgumentParser(description="把一个版本的安装包同步到公开的发布仓库")
    p.add_argument("tag")
    p.add_argument("--wait", type=int, default=40, help="最多等几分钟，等 Windows 安装包构建好")
    a = p.parse_args(argv)
    deadline = time.monotonic() + a.wait * 60
    while True:   # the build attaches the installer at its end
        got = release(CODE, a.tag)
        files = [x["name"] for x in (got or {}).get("assets") or [] if x["name"].startswith(INSTALLER)]
        if files:
            break
        if time.monotonic() > deadline:
            raise SystemExit(f"{a.tag} 的安装包还没构建好（{a.wait} 分钟），稍后再运行一次。")
        print("等 Windows 安装包构建好…", flush=True)
        time.sleep(30)
    with tempfile.TemporaryDirectory() as d:
        for name in files:
            gh("release", "download", a.tag, "--repo", CODE, "--pattern", name, "--dir", d, "--clobber")
        paths = [str(Path(d) / name) for name in files]
        title = str(got.get("name") or a.tag).replace("心响", "超级清单").replace("小波", "超级清单").replace("小清", "超级清单")
        notes = public_notes(got.get("body") or "")
        if release(PUBLIC, a.tag):
            gh("release", "upload", a.tag, *paths, "--repo", PUBLIC, "--clobber")
        else:
            gh("release", "create", a.tag, *paths, "--repo", PUBLIC, "--title", title, "--notes", notes, "--latest")
    print(f"已同步：https://github.com/{PUBLIC}/releases/tag/{a.tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

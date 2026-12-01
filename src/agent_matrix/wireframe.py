"""原型图：执行的 AI 把每个关键状态写成一个 HTML（或 SVG）线框，这里在本机渲染成 PNG，插进交付文档。

    xinxiang wireframe 原型/01-默认.html [原型/02-失败.html …] [--size 390x844]

用本机的 Chrome / Edge / Chromium 无头截图（不联网，不装东西）；都没有时，macOS 上 SVG 用系统的快速查看出图。
HTML 里可以写 <meta name="size" content="390x844"> 指定这一张的尺寸。
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

DEFAULT_SIZE = (390, 844)   # a phone screen
MAX_SIDE = 4000


def browser():
    """A Chromium-family browser on this computer, or None."""
    env = os.environ
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ]
    for base in (env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("LOCALAPPDATA")):
        if base:
            candidates += [str(Path(base) / "Google/Chrome/Application/chrome.exe"), str(Path(base) / "Microsoft/Edge/Application/msedge.exe")]
    for path in candidates:
        if Path(path).is_file():
            return path
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def size_of(text, given=None):
    """(width, height) from --size, the page's <meta name="size">, or a phone screen."""
    m = re.fullmatch(r"\s*(\d{2,4})\s*[xX×]\s*(\d{2,4})\s*", str(given or "")) or \
        re.search(r'<meta\s+name="size"\s+content="(\d{2,4})\s*[xX×]\s*(\d{2,4})"', text or "")
    if not m:
        return DEFAULT_SIZE
    return min(int(m.group(1)), MAX_SIDE), min(int(m.group(2)), MAX_SIDE)


def blank_share(png):
    """How much of a picture is empty background around its content (0–1), or None when it cannot be read."""
    box = _content_box(png)
    if not box:
        return None
    (left, top, right, bottom), (width, height) = box
    return 1 - ((right - left) * (bottom - top)) / float(width * height or 1)


def _content_box(png):
    try:
        from PIL import Image, ImageChops
        with Image.open(png) as im:
            im = im.convert("RGB")
            corner = im.getpixel((im.width - 1, im.height - 1))
            box = ImageChops.difference(im, Image.new("RGB", im.size, corner)).getbbox()
            return (box or (0, 0, im.width, im.height)), im.size
    except Exception:
        return None


def crop(png, margin=24):
    """Cut the empty background around a screen drawn smaller than the window (a widget on a phone-sized page), keeping a
    small margin. Returns True when it was cut. Without Pillow nothing happens."""
    box = _content_box(png)
    if not box:
        return False
    (left, top, right, bottom), (width, height) = box
    keep = (max(0, left - margin), max(0, top - margin), min(width, right + margin), min(height, bottom + margin))
    if keep == (0, 0, width, height):
        return False
    from PIL import Image
    with Image.open(png) as im:
        im.crop(keep).save(png)
    return True


def render(src, out=None, size=None, *, run=subprocess.run, chrome=None):
    """src (.html / .htm / .svg) → PNG next to it (or at out). Returns the PNG's path; raises RuntimeError saying why not."""
    src = Path(src).resolve()
    if not src.is_file():
        raise RuntimeError(f"找不到 {src}")
    out = Path(out).resolve() if out else src.with_suffix(".png")
    text = src.read_text(encoding="utf-8", errors="ignore")
    page = src
    width, height = size_of(text, size)
    work = Path(tempfile.mkdtemp(prefix="wireframe-"))
    try:
        # the page laid out exactly as wide as asked (a headless window is never narrower than ~500px); pictures and
        # styles it points at are found next to the original
        frame = (f'<base href="{src.parent.as_uri()}/"><style>html{{width:{width}px!important;min-width:0!important;'
                 f'overflow:hidden!important}}</style>')
        page = work / "page.html"
        if src.suffix.lower() == ".svg":   # an SVG on a white page
            page.write_text(f'<!doctype html><meta charset="utf-8">{frame}<style>body{{margin:0;background:#fff}}</style>{text}', encoding="utf-8")
        else:
            page.write_text(re.sub(r"(?i)(<head[^>]*>)", lambda m: m.group(1) + frame, text, count=1) if re.search(r"(?i)<head", text)
                            else frame + text, encoding="utf-8")
        chrome = chrome or browser()
        if chrome:
            if out.exists():
                out.unlink()
            run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
                 f"--user-data-dir={work / 'profile'}", "--force-device-scale-factor=2", f"--window-size={width},{height}",
                 f"--screenshot={out}", page.as_uri()], capture_output=True, timeout=90)
            if out.is_file() and out.stat().st_size > 0:
                crop(out)   # as big as what is drawn, not the whole window
                return out
        if sys.platform == "darwin" and src.suffix.lower() == ".svg" and shutil.which("qlmanage"):
            run(["qlmanage", "-t", "-s", str(max(width, height)), "-o", str(work), str(src)], capture_output=True, timeout=60)
            made = work / (src.name + ".png")
            if made.is_file():
                shutil.move(str(made), out)
                return out
        raise RuntimeError("这台电脑上没有能出图的浏览器（Chrome、Edge 或 Chromium）")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    p = argparse.ArgumentParser(prog="xinxiang wireframe", description="把 HTML / SVG 线框渲染成 PNG，插进交付文档")
    p.add_argument("files", nargs="+", type=Path, help="原型/01-默认.html 这样的文件，可以一次给几个")
    p.add_argument("--size", help="宽x高，默认 390x844（手机屏）")
    p.add_argument("--crop", action="store_true", help="只把已有的 PNG 按内容裁掉四周空白")
    a = p.parse_args(argv)
    made, failed = [], []
    if a.crop:
        for f in a.files:
            (made if f.is_file() and crop(f) else failed).append(str(f))
        print(json.dumps({"ok": True, "cropped": made, "unchanged": failed}, ensure_ascii=False))
        return 0
    for f in a.files:
        try:
            made.append(str(render(f, size=a.size)))
        except RuntimeError as exc:
            failed.append({"file": str(f), "error": str(exc)})
    print(json.dumps({"ok": not failed, "images": made, **({"failed": failed} if failed else {}),
                      "next": "在交付.md 对应需求下面插图：![这一张画的是什么](原型/xxx.png)"}, ensure_ascii=False))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

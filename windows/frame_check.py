"""Compare real Windows caption pixels with the app in each appearance mode."""
from ctypes import byref, windll, wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from PIL import ImageColor, ImageGrab
from agent_matrix import uiassets, winclient


# This script is appended only to the isolated preview served below. The normal
# page changes the theme, opens onboarding and handles notification links.
SCENARIOS = """
<script type="module">
(async () => {
  async function capture(name) {
    await new Promise(r => setTimeout(r, 450));
    await fetch("/capture", {method:"POST", body:JSON.stringify({
      name, color:document.querySelector('meta[name="theme-color"]').content,
      side:document.querySelector("#side").getBoundingClientRect().left
    })});
  }
  if(location.hash==="#inbox"){
    if(!openFromHash() || S.view!=="inbox") throw Error("inbox link failed");
    go("all"); setTheme("light"); await capture("light");
    obOpen(true); await capture("onboarding");
    S.ob=null; setTheme("dark"); await capture("dark");
    location.reload();
  }else{
    if(savedTheme()!=="dark") throw Error("lost theme on reload");
    await capture("reload-dark"); setTheme("auto");
    await capture(matchMedia("(prefers-color-scheme: dark)").matches?"system-dark":"system-light");
  }
})().catch(e=>fetch("/error",{method:"POST",body:String(e)}));
</script>
"""


def check(shots, profile):
    data = {"items": [], "threads": {}, "deliverables": {}, "inbox": [], "worker": {}, "settings": {}, "commands": []}
    assets = Path(winclient.__file__).with_name("app")
    page = uiassets.snapshot(assets / "xinxiang.html")
    html = page.html(data=data).replace("</body>", SCENARIOS + "</body>")
    done, errors, captured = threading.Event(), [], []
    user32 = windll.user32

    class Preview(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/ui/"):
                asset = page.asset(self.path)
                if asset is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", asset[1])
                self.end_headers()
                self.wfile.write(asset[0])
                return
            icon = self.path == "/icon.png"
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if icon else "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((assets / "icon.png").read_bytes() if icon else html.encode())

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            try:
                if self.path != "/capture":
                    raise AssertionError(raw.decode())
                state = json.loads(raw)
                name = state["name"]
                assert name in {"light", "onboarding", "dark", "reload-dark", "system-dark", "system-light"}
                hwnd = user32.FindWindowW(None, "超级清单")
                assert hwnd, "no native window"
                origin, bounds = wintypes.POINT(), wintypes.RECT()
                user32.ClientToScreen(hwnd, byref(origin))
                user32.GetClientRect(hwnd, byref(bounds))
                image = ImageGrab.grab()
                image.save(shots / (name + ".png"))
                pixel = image.getpixel((origin.x + bounds.right * 2 // 3, origin.y - 12))[:3]
                expected = ImageColor.getrgb(state["color"])
                print(f"{name}: native {pixel}, page {expected}, sidebar {state['side']}", flush=True)
                assert max(abs(a-b) for a,b in zip(pixel, expected)) <= 8
                if name in {"light","dark"}:
                    assert (sum(pixel) > 384) == (name == "light")
                assert state["side"] == 0
                captured.append(name)
                if name.startswith("system-"):
                    done.set()
            except Exception as exc:
                errors.append(repr(exc))
                done.set()
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Preview)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    python = Path("dist/Xinxiang/python/python.exe").resolve()
    url = f"http://127.0.0.1:{server.server_port}/#inbox"
    popen = subprocess.Popen
    processes = []

    def launch(args, **kwargs):
        processes.append(popen(args, **kwargs))
        return processes[-1]

    try:
        with patch.dict(os.environ, {"XINXIANG_HOME": str(profile)}), patch.object(sys, "executable", str(python)), patch.object(subprocess, "Popen", launch):
            assert winclient.open_window(url) == "native"
        assert done.wait(45), "window did not run the preview"
        assert not errors, errors
        assert captured[:4] == ["light","onboarding","dark","reload-dark"] and len(captured) == 5, captured
        user32.PostMessageW(user32.FindWindowW(None, "超级清单"), 0x0010, 0, 0)
        assert processes[0].wait(timeout=15) == 0
    finally:
        for proc in processes:
            if proc.poll() is None:
                ImageGrab.grab().save(shots / "last-window.png")
                proc.terminate()
                proc.wait(timeout=15)
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    windll.user32.SetProcessDPIAware()
    shots = Path("frame-shots")
    shots.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        check(shots, Path(tmp))

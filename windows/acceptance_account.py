"""Run installer checks with a disposable data directory and an in-memory account service."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import shutil
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def run(script, *args):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_cloudaccount import FakeCloud

    cloud = FakeCloud()
    cloud.email = True
    try:
        tmp = tempfile.mkdtemp(prefix="hyperlist-install-test-")
        env = dict(os.environ, SUPERLIST_CLOUD_CN=cloud.url, SUPERLIST_CLOUD_GLOBAL="",
                   XINXIANG_HOME=tmp, HYPERLIST_INSTALL_FIXTURE=cloud.url)
        result = subprocess.run(["pwsh", "-NoProfile", "-File", script, *args], env=env,
                                stdout=sys.stdout, stderr=sys.stderr)
        if result.returncode:
            print(f"Installer check returned {result.returncode}; test data at {tmp}", flush=True)
            return result.returncode
        for attempt in range(10):
            try:
                shutil.rmtree(tmp)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(1)
        return 0
    finally:
        cloud.stop()


def login(root, url):
    fixture = os.environ.get("HYPERLIST_INSTALL_FIXTURE", "")
    if not fixture or fixture != os.environ.get("SUPERLIST_CLOUD_CN") or urlsplit(fixture).hostname != "127.0.0.1":
        raise RuntimeError("An isolated test account service is required")
    if urlsplit(url).hostname != "127.0.0.1" or Path(root).resolve() != Path(os.environ["XINXIANG_HOME"]).resolve():
        raise RuntimeError("The check needs the disposable client workspace")
    token = (Path(root) / "state/app-token").read_text().strip()

    def api(path, body=None):
        request = Request(url + path, data=None if body is None else json.dumps(body).encode(),
                          headers={"Content-Type": "application/json", "X-Xinxiang-Token": token})
        with urlopen(request, timeout=60) as response:
            return json.load(response)

    if api("api/state")["gate"]["state"] != "login":
        raise RuntimeError("A new workspace must start at the login page")
    address = "installer@example.invalid"
    for fields in ({"op": "email_code"}, {"op": "email_login", "code": "123456"}):
        if not api("api/cloud", {**fields, "email": address, "region": "cn"})["ok"]:
            raise RuntimeError("The test mailbox could not sign in")
    if not api("api/state")["gate"]["allowed"]:
        raise RuntimeError("The client did not open the test account")


if __name__ == "__main__":
    if sys.argv[1] == "login":
        login(*sys.argv[2:])
    else:
        sys.exit(run(*sys.argv[1:]))

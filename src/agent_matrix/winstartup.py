"""Local startup receipts for the installed Windows window. One file per launch attempt."""

from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

LOG_CODES = (
    "PermissionError",
    "FileNotFoundError",
    "ModuleNotFoundError",
    "ImportError",
    "OperationalError",
    "OSError",
    "TimeoutError",
    "WinError 10048",
    "WinError 5",
    "WinError 126",
    "WinError 193",
)


def safe_tail(root):
    summaries = []
    try:
        with (Path(root) / "logs/listen.log").open("rb") as log:
            log.seek(0, 2)
            log.seek(max(0, log.tell() - 8192))
            lines = log.read().decode("utf8", "replace").splitlines()[-12:]
    except OSError:
        return []
    for line in lines:
        # Logs may contain entire messages and unlabelled credentials. Share recognized events only.
        event = next((code for code in LOG_CODES if code in line), "")
        if not event and "listener started" in line:
            event = "后台开始运行"
        if event and event not in summaries:
            summaries.append(event)
    return summaries


def probe(root, url):
    """Identify the installed listener without sending local credentials or following redirects/proxies."""
    conn = HTTPConnection("127.0.0.1", urlsplit(url).port, timeout=0.15)
    try:
        try:
            conn.connect()
        except OSError:
            return "down"
        conn.sock.settimeout(0.6)
        conn.request("GET", "/api/startup")
        reply = conn.getresponse()
        body = reply.read(100)
        if reply.status == 200:
            from .spaces import token_path
            token = token_path(root).read_text(encoding="ascii").strip()
            if (
                re.fullmatch("[a-f0-9]{32}", token)
                and body == sha256(("startup:" + token).encode()).hexdigest().encode()
            ):
                return "ready"
        return "occupied"
    except (TimeoutError, ConnectionError, HTTPException, FileNotFoundError, OSError, UnicodeError):
        return "unidentified"
    finally:
        conn.close()


class Receipt:
    def __init__(self, root, attempt):
        if not re.fullmatch("[a-f0-9]{32}", attempt):
            raise ValueError("Invalid startup attempt")
        self.root = Path(root)
        self.path = self.root / "logs" / "startup" / (attempt + ".jsonl")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = {"step": 0, "times": {}}
        self.mark("python")

    def cancelled(self):
        return self.path.with_suffix(".cancel").exists()

    def mark(self, name, step=None, **fields):
        if step is not None:
            self.data["step"] = step
        self.data["times"][name] = round(time.time() * 1000)
        self.data.update(fields)
        # One writer per launch. A Windows reader (or scanner) can prevent replacing
        # an open file; an append-only stream lets it consume the last complete line.
        with self.path.open("ab") as journal:
            journal.write(json.dumps(self.data).encode("ascii") + b"\n")

    def fail(self, code, **fields):
        self.mark("failure", failure=code, log=safe_tail(self.root), **fields)

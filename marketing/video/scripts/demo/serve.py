"""Serve the fictional demo folder with the product's own page and API, for screen capture only.

The demo folder has no account, so the account check is answered "allowed" in this process only; HOME must point
at an empty folder (the caller sets it) so nothing on this computer (AI sessions, WeChat, folders) is read.

    HOME=<empty> PYTHONPATH=<src> python serve.py <demo root> <port>
"""
import sys
from pathlib import Path

root, port = Path(sys.argv[1]).resolve(), int(sys.argv[2])
assert "demo" in str(root), "only the demo folder"
from agent_matrix import account_gate, app  # noqa: E402

account_gate.status = lambda root, verify=True: {"allowed": True, "state": "ready", "offline": True, "user": "demo"}
server = app.make_server(root, port)
print(f"http://127.0.0.1:{port}/", flush=True)
server.serve_forever()

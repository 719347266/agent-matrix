"""Offer the bundled Mac client a one-time choice for the old, ambiguous loopback default."""
import os
from pathlib import Path
import re
import sys
import tempfile

from .models import Config

OLD = re.compile(rb"(?m)^cloud_cn_url: (['\"]?)http://127\.0\.0\.1:48020\1([ \t]*(?:\#[^\r\n]*)?)\r?$")


def update(root, apply=False):
    config = root / "config.yaml"
    if os.environ.get("SUPERLIST_CLOUD_CN") or (root / "state/cloud/account.json").exists() or config.is_symlink():
        return "keep"
    try:
        before = config.read_bytes()
    except FileNotFoundError:
        return "keep"
    if len(OLD.findall(before)) != 1:
        return "keep"
    if not apply:
        return "choose"
    replacement = b"cloud_cn_url: " + Config().cloud_cn_url.encode() + rb"\2"
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".account-address-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(OLD.sub(replacement, before))
            f.flush()
            os.fsync(f.fileno())
        if config.read_bytes() != before or (root / "state/cloud/account.json").exists():
            return "changed"
        os.replace(tmp, config)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return "updated"


if __name__ == "__main__":
    print(update(Path.cwd(), apply=sys.argv[1:] == ["apply"]))

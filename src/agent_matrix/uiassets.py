"""Pin the desktop shell and its relative ES module imports to one snapshot."""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
import re
from pathlib import Path


@dataclass(frozen=True)
class Page:
    version: str
    template: str
    assets: dict[str, bytes]

    def asset(self, path):
        match = re.fullmatch(r"/ui/([a-f0-9]{12})/([a-z]+\.(js|css))", path)
        if not match or match[1] != self.version or match[2] not in self.assets:
            return None
        mime = "text/javascript" if match[3] == "js" else "text/css"
        return self.assets[match[2]], mime + "; charset=utf-8"

    def html(self, token="", data=None):
        # Keep embedded fixture data inside the script, even if it contains HTML.
        def encode(value):
            return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")

        return (self.template.replace("__VERSION__", self.version)
                .replace('/*__TOKEN__*/""', encode(token))
                .replace('/*__PAGE__*/""', encode(self.version))
                .replace("/*__DATA__*/null", encode(data)))


def snapshot(shell: Path):
    paths = [shell, *sorted(shell.with_name("ui").glob("*.js")), *sorted(shell.with_name("ui").glob("*.css"))]
    # On Windows a same-size rewrite can retain every file timestamp used for caching.
    # Version exactly the bytes we will serve, even after such a rewrite.
    return _read(tuple((path.name, path.read_bytes()) for path in paths))


@lru_cache(maxsize=2)
def _read(files):
    digest = sha256()
    content = dict(files)
    for name, data in files:
        digest.update(name.encode() + b"\0" + sha256(data).digest())
    shell = content.pop(files[0][0]).decode("utf-8")
    return Page(digest.hexdigest()[:12], shell, content)

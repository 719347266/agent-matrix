"""The owner's own documents, wherever they keep them: the material their writing habits are learnt from (habits).

One provider per place: Feishu (habits.feishu_docs, handed in), the document services connected in 数据接入 whose
pages are already read into this computer (Notion, 语雀, 思源, Obsidian), Google Docs through the Google Workspace
connection in 数据接入 (its read-only Drive scope: the documents the owner owns and wrote, told by their revisions), the
ones with no document reader yet (Microsoft 365, 钉钉, 企业微信: they say 「未接入」 and give nothing), and files on this computer in the folders the
owner allowed (Word, PowerPoint, Excel, PDF, Pages/Keynote/Numbers; Markdown only when it names the owner as author).
A file counts only when it says the owner wrote it. Read-only; nothing leaves the computer.

Every provider returns the dicts habits expects: {type: doc|file, source, title, url, path, token, at, updated, kind,
era, text, images}. PROVIDERS can be swapped (tests, a newly connected service).
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import zipfile

from .timeutil import TZ

TEXT_CHARS, MIN_CHARS = 15000, 300
SCAN_FILES, SCAN_SECONDS = 20000, 8.0
DAYS = 730   # two years back: the documents from before the owner used AI are the surest of their own hand
OFFICE = {".docx", ".pptx", ".xlsx"}
IWORK = {".pages", ".key", ".numbers"}
PLAIN = {".md", ".markdown", ".txt"}
FILE_TYPES = OFFICE | IWORK | PLAIN | {".pdf"}
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", "Library", ".Trash", ".agent-matrix", "dist", "build"}
AI_PATHS = re.compile(r"(?i)report|review|cursor|gemini|claude|codex|agent|\bai\b|output|生成")   # what other AIs wrote there
SENSITIVE = re.compile(r"(?i)token|secret|password|passwd|credential|密码|密钥|\.env|id_rsa|\.pem$|\.key\.|keychain|cookie")
ENGLISH = {   # an English title says its kind too
    "需求文档": r"\b(?:PRD|requirements?|spec(?:ification)?)\b", "方案": r"\b(?:proposal|plan|solution|design doc)\b",
    "调研报告": r"\b(?:research|competitive|market analysis|survey)\b", "周报": r"\b(?:weekly|status report|retro(?:spective)?)\b",
    "会议材料": r"\b(?:deck|agenda|review deck|minutes)\b", "数据汇总": r"\b(?:metrics|dashboard|data report)\b",
}
SYNCED = {"notion": ("notion_pages", "Notion"), "yuque": ("yuque", "语雀"), "siyuan": ("siyuan", "思源笔记"), "obsidian": ("obsidian", "Obsidian")}
NOT_CONNECTED = {"microsoft": "Microsoft 365", "dingtalk": "钉钉文档", "wecom": "企业微信文档"}


class Ask:
    """What a provider is asked: the root, config, the owner's consent, the kinds and their search words, what is the
    AI's (made tokens / judge), the day the owner began with AI, and a status line per provider for the page."""
    def __init__(self, root, config, consent, queries, made, first_ai_day, before_ai, client, home, limit, feishu, judge, kind_of):
        self.root, self.config, self.consent, self.queries, self.made = Path(root), config, set(consent or ()), queries or {}, made
        self.first_ai_day, self.before_ai, self.client, self.home, self.limit = first_ai_day, before_ai, client, Path(home or Path.home()), limit
        self.feishu, self.judge, self.kind_of = feishu, judge, kind_of
        self.status = {}

    def kind(self, title):
        """The kind a title names: the owner's own or a built-in one (kind_of), else a search word of a kind, else an
        English title's kind. "" when none."""
        title = str(title or "")
        got = self.kind_of(title) if self.kind_of else ""
        if got:
            return got
        low = title.casefold()
        for kind, words in self.queries.items():
            if any(w and str(w).casefold() in low for w in [kind, *words]):
                return kind
        return next((k for k, pattern in ENGLISH.items() if re.search(pattern, title, re.I)), "")

    def era(self, created):
        return "用 AI 之前" if self.before_ai and created and str(created)[:10] < self.before_ai else "用 AI 之后"

    def ai_made(self, title, token, created):
        if token and token in (self.made[0] if self.made else ()):
            return True
        return bool(self.judge and self.judge(title, token, created))


def documents(root, config, consent, *, queries, made, first_ai_day=None, before_ai=None, client=None, home=None,
              limit_per_source=10, feishu=None, judge=None, kind_of=None, status=None):
    """The owner's own documents from every place they keep them (see PROVIDERS), newest first per place. `feishu` is
    habits.feishu_docs (handed in: it lives a layer up); `judge(title, token, created)` says a document is the AI's;
    `kind_of(title)` the kind a title names; `status` (a dict) gets one line per provider."""
    ask = Ask(root, config, consent, queries, made, first_ai_day, before_ai, client, home, limit_per_source, feishu, judge, kind_of)
    out, seen = [], set()
    for name, provider in PROVIDERS.items():
        try:
            got = provider(ask) or []
        except Exception as exc:   # one place failing leaves the others
            ask.status[name] = f"读取失败：{str(exc)[:60]}"
            got = []
        for d in got[:max(limit_per_source, 1) * (2 if name == "feishu" else 1)]:
            key = d.get("token") or d.get("path") or d.get("url") or (name, d.get("title"))
            if key in seen:
                continue
            seen.add(key)
            out.append({"source": name, **d})
        ask.status.setdefault(name, f"{len(got)} 份" if got else "没有找到")
    if status is not None:
        status.update(ask.status)
    return out


# ---- Feishu ---------------------------------------------------------------------------------------------------------

def _feishu(ask):
    owner = getattr(ask.config, "owner_open_id", "")
    if ask.client is None or not owner or not ask.feishu or not ("feishu" in ask.consent or not ask.consent):
        ask.status["feishu"] = "未接入"
        return []
    return ask.feishu(ask.root, ask.client, owner, queries=ask.queries, made=ask.made, first_ai_day=ask.first_ai_day,
                      before_ai=ask.before_ai)


# ---- services connected in 数据接入, their pages already read into this computer ------------------------------------

def _synced(name, source, label):
    def read(ask):
        try:
            from . import db
            con = db.read(ask.root / "state/xinxiang.db")
            try:
                rows = con.execute("SELECT id, name, data FROM source_context WHERE source=?", (source,)).fetchall()   # what 数据接入 synced (memories.replace_source)
            finally:
                con.close()
        except Exception:
            rows = []
        if not rows:
            ask.status[name] = f"未接入（{label}）"
            return []
        out = []
        for rid, page, raw in rows:
            try:
                record = json.loads(raw)
            except (TypeError, ValueError):
                continue
            title, text = str(page or ""), str(record.get("text") or "")
            kind = ask.kind(title)
            if not kind or len(text) < MIN_CHARS or ask.ai_made(title, rid, record.get("created") or ""):
                continue
            at = str(record.get("created") or record.get("updated") or "")[:10]
            out.append({"type": "doc", "title": title, "url": record.get("url") or "", "path": "", "token": rid, "at": at,
                        "updated": str(record.get("updated") or "")[:10], "kind": kind, "era": ask.era(at) if at else "用 AI 之后",
                        "text": text[:TEXT_CHARS], "images": 0, "where": label})
            if len(out) >= ask.limit:
                break
        return out
    return read


# ---- Google Docs, through the Google Workspace connection in 数据接入 ---------------------------------------------------

def google_credentials(root):
    """The current account's Google Workspace connection ({access_token, refresh_token, expires, scope?}), or None."""
    from .sources import context_auth
    try:
        from . import account_gate, cloudaccount
        account = cloudaccount.account(root)
        entry = (context_auth.load_store(root).get(account_gate.owner_key(account), {}) if account else {}).get("google_workspace") or {}
    except Exception:
        return None
    creds = entry.get("credentials") if entry.get("enabled", True) else None
    return creds if isinstance(creds, dict) and creds.get("access_token") else None


def _google(ask):
    from .sources import context_auth, context_readers as readers
    creds = google_credentials(ask.root)
    if not creds:
        ask.status["google"] = "未接入（Google 文档：在「数据接入」连接 Google Workspace）"
        return []
    if creds.get("scope") and readers.DOCS_SCOPE not in creds["scope"]:
        ask.status["google"] = "要重新连接 Google Workspace：读文档需要新的只读权限"
        return []
    from .models import MatrixError
    try:
        creds = context_auth.refresh(ask.config, "google_workspace", creds)
        since = datetime.fromtimestamp(time.time() - DAYS * 86400, TZ).date().isoformat()
        found = readers.google_docs(creds, since=since, limit=ask.limit * 3, kind_of=ask.kind)
    except MatrixError as exc:
        ask.status["google"] = ("要重新连接 Google Workspace：读文档需要新的只读权限" if "拒绝访问" in str(exc) else f"读取失败：{str(exc)[:60]}")
        return []
    out = []
    for d in found:
        at = d["created"][:10]
        text = re.sub(r"\n{3,}", "\n\n", d["text"]).strip()
        if len(text) < MIN_CHARS or ask.ai_made(d["title"], d["id"], at):
            continue
        out.append({"type": "doc", "title": d["title"], "url": d["url"], "path": "", "token": d["id"], "at": at,
                    "updated": d["updated"][:10], "kind": d["kind"], "era": ask.era(at) if at else "用 AI 之后",
                    "text": text[:TEXT_CHARS], "images": len(re.findall(r"!\[[^\]]*\]\(", text)), "where": "Google 文档",
                    "author": d["author"]})
        if len(out) >= ask.limit:
            break
    return out


def _not_connected(name, label):
    def read(ask):
        ask.status[name] = f"未接入（{label}）"   # no document reader for this service here yet: a connected one plugs in PROVIDERS
        return []
    return read


# ---- files on this computer --------------------------------------------------------------------------------------------

def owner_names(config, root=None, home=None):
    """The names the owner's files may carry as author: theirs in config, their aliases, and this Mac's full name."""
    names = {str(getattr(config, "owner_name", "") or ""), *[str(a) for a in getattr(config, "owner_aliases", None) or []]}
    if sys.platform == "darwin" and home is None:
        try:
            names.add(subprocess.run(["id", "-F"], capture_output=True, text=True, timeout=3).stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    return {n for n in names if len(n.strip()) >= 2}


def _same(author, names):
    a = re.sub(r"\s+", "", str(author or "")).casefold()
    return bool(a) and any(re.sub(r"\s+", "", n).casefold() in a or a in re.sub(r"\s+", "", n).casefold() for n in names)


def _zip(path, name):
    try:
        with zipfile.ZipFile(path) as z:
            return z.read(name).decode("utf-8", errors="ignore")
    except (OSError, KeyError, zipfile.BadZipFile, RuntimeError):
        return ""


def _xml_text(xml, tag):
    xml = re.sub(r"</(?:w:p|a:p)>", "\n", xml)
    return "\n".join(re.findall(rf"<{tag}[^>]*>([^<]*)</{tag}>", xml)) if tag else re.sub(r"<[^>]+>", "", xml)


def office(path):
    """(authors, created, text) of a Word / PowerPoint / Excel file."""
    core = _zip(path, "docProps/core.xml")
    authors = [a.strip() for a in re.findall(r"<(?:dc:creator|cp:lastModifiedBy)[^>]*>([^<]*)<", core) if a.strip()]
    created = (re.search(r"<dcterms:created[^>]*>([^<]*)<", core) or [None, ""])[1]
    suffix = Path(path).suffix.lower()
    if suffix == ".docx":
        text = _xml_text(_zip(path, "word/document.xml"), "w:t")
    elif suffix == ".pptx":
        try:
            with zipfile.ZipFile(path) as z:
                slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                                key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1]).group()))
                text = "\n\n".join(_xml_text(z.read(n).decode("utf-8", errors="ignore"), "a:t") for n in slides)
        except (OSError, zipfile.BadZipFile):
            text = ""
    else:
        text = _xml_text(_zip(path, "xl/sharedStrings.xml"), "t")
    return authors, created, text


def pdf(path):
    """(authors, created, text) of a PDF, read with pypdf when it is installed (nothing otherwise)."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return [], "", ""
    try:
        reader = PdfReader(str(path))
        meta = reader.metadata or {}
        text = "\n".join((page.extract_text() or "") for page in reader.pages[:30])
        created = str(meta.get("/CreationDate") or "")
        created = f"{created[2:6]}-{created[6:8]}-{created[8:10]}" if created.startswith("D:") and len(created) >= 10 else ""
        return [str(meta.get("/Author") or "")], created, text
    except Exception:
        return [], "", ""


def iwork(path):
    """(authors, created, text) of a Pages / Keynote / Numbers file: the text of the preview it carries, if any."""
    preview = ""
    try:
        with zipfile.ZipFile(path) as z:
            if "QuickLook/Preview.pdf" in z.namelist():
                import tempfile
                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / "preview.pdf"
                    target.write_bytes(z.read("QuickLook/Preview.pdf"))
                    preview = pdf(target)[2]
    except (OSError, zipfile.BadZipFile):
        pass
    return [], "", preview


def plain(path):
    """(authors, created, text) of a Markdown / text file: an author only when its front matter names one."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")[:TEXT_CHARS * 2]
    except OSError:
        return [], "", ""
    front = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    authors = re.findall(r"(?im)^(?:author|作者)\s*:\s*(.+?)\s*$", front.group(1)) if front else []
    created = (re.search(r"(?im)^(?:date|created|日期)\s*:\s*(\d{4}-\d{2}-\d{2})", front.group(1)) or [None, ""])[1] if front else ""
    return authors, created, text[front.end():] if front else text


def spotlight_authors(path):
    """The authors macOS Spotlight knows for a file (PDF, iWork, Office), or []."""
    if sys.platform != "darwin":
        return []
    try:
        out = subprocess.run(["mdls", "-raw", "-name", "kMDItemAuthors", str(path)], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [a.strip().strip('"') for a in re.findall(r'"[^"]*"|[^\s(),"]+', out) if a.strip().strip('"') not in ("", "null")]


READERS = {**{s: office for s in OFFICE}, ".pdf": pdf, **{s: iwork for s in IWORK}, **{s: plain for s in PLAIN}}


def folders(ask):
    """Where the owner let it look: 桌面 and 文稿 (consent "folders"), and each project folder they allowed."""
    out = [ask.home / "Desktop", ask.home / "Documents"] if "folders" in ask.consent else []
    out += [Path(k.split(":", 1)[1]) for k in ask.consent if k.startswith("project:")]
    return [f for f in dict.fromkeys(out) if f.is_dir()]


def _candidates(base, cut, deadline):
    seen = 0
    for path, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in files:
            seen += 1
            if seen > SCAN_FILES or time.monotonic() > deadline:
                return
            p = Path(path) / name
            if p.suffix.lower() not in FILE_TYPES or name.startswith(("~$", ".")) or SENSITIVE.search(name):
                continue
            try:
                rel = p.relative_to(base)
                st = p.stat()
            except (OSError, ValueError):
                continue
            if st.st_mtime < cut or AI_PATHS.search(str(rel)):
                continue
            yield p, st


def _local(ask):
    bases = folders(ask)
    if not bases:
        ask.status["local"] = "未授权读本机文件"
        return []
    names = owner_names(ask.config, ask.root, None if ask.home == Path.home() else ask.home)
    cut, deadline = time.time() - DAYS * 86400, time.monotonic() + SCAN_SECONDS
    found = []
    for base in bases:
        found += [(p, st) for p, st in _candidates(base, cut, deadline) if ask.kind(p.stem)]
    out = []
    for p, st in sorted(found, key=lambda x: x[1].st_mtime, reverse=True):
        authors, created, text = READERS[p.suffix.lower()](p)
        if not any(_same(a, names) for a in authors):
            spot = [] if authors or p.suffix.lower() in PLAIN else spotlight_authors(p)
            if not any(_same(a, names) for a in spot):
                continue   # not clearly the owner's
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if len(text) < MIN_CHARS:
            continue
        born = getattr(st, "st_birthtime", st.st_mtime)
        at = str(created)[:10] or datetime.fromtimestamp(born, TZ).date().isoformat()
        out.append({"type": "file", "title": p.stem, "url": "", "path": str(p), "token": "", "at": at,
                    "updated": datetime.fromtimestamp(st.st_mtime, TZ).date().isoformat(), "kind": ask.kind(p.stem),
                    "era": ask.era(at), "text": text[:TEXT_CHARS], "images": 0, "where": "本机文件"})
        if len(out) >= ask.limit:
            break
    return out


PROVIDERS = {"feishu": _feishu, **{name: _synced(name, *v) for name, v in SYNCED.items()}, "google": _google,
             **{name: _not_connected(name, label) for name, label in NOT_CONNECTED.items()}, "local": _local}

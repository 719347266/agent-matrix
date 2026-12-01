"""Read a selected Tencent Meeting export directory. Keep full originals separate from memory excerpts."""

from contextlib import closing
from datetime import datetime
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
from xml.etree import ElementTree
from zipfile import ZipFile, BadZipFile
from .context_readers import row
from . import outside
from ..models import MatrixError
from ..timeutil import TZ
from ..state import State, exclusive_lock

KIND = "tencent_meeting"
LIMIT = 16 * 1024 * 1024
FORMATS = {".txt", ".srt", ".md", ".docx", ".pdf"}
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
LABEL = r"(?:会议转写|转写文本|文字转写|逐字稿|转写|智能纪要|会议纪要|会议字幕|字幕)"
DATE = r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(?:[ T]+\d{1,2}:\d{2}(?::\d{2})?)?"


def text_of(path):
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise MatrixError("单份会议文件超过 16 MB，请按会议拆分导出。")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        try:
            with ZipFile(io.BytesIO(raw)) as doc:
                entry = doc.getinfo("word/document.xml")
                if entry.file_size > LIMIT:
                    raise MatrixError("会议文档展开后超过 16 MB。")
                tree = ElementTree.fromstring(doc.read(entry))
                return "\n".join("".join(t.text or "" for t in p.iter(WORD + "t")) for p in tree.iter(WORD + "p"))
        except (BadZipFile, KeyError, ElementTree.ParseError):
            raise MatrixError("会议 Word 文件不完整，请重新导出。") from None
    if suffix == ".pdf":
        from pypdf import PdfReader

        try:
            doc = PdfReader(io.BytesIO(raw))
            if len(doc.pages) > 500:
                raise MatrixError("单份会议 PDF 超过 500 页，请分开导出。")
            text = "\n".join(p.extract_text() or "" for p in doc.pages)
        except MatrixError:
            raise
        except Exception:
            raise MatrixError("无法读取会议 PDF，请导出可选中文字的文件。") from None
        if not text.strip():
            raise MatrixError("会议 PDF 缺少文字层，请从腾讯会议导出逐字稿或纪要。")
        return text
    for encoding in ("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeError:
            continue
    raise MatrixError("会议文本编码无法识别，请重新导出 UTF-8 文件。")


def field(text, label):
    hit = re.search(r"(?mi)^\s*(?:[-*#]+\s*)?(?:" + label + r")\s*[*]*\s*[:：]\s*[*]*\s*([^\r\n]+)", text[:12000])
    return hit[1].strip(" *\t") if hit else ""


def original(key, topic, text, quality, **meta):
    if not text.strip():
        raise MatrixError("会议原文为空，请等待导出完成后重试。")
    return row(
        "meeting",
        key,
        topic,
        quality,
        text,
        original=text,
        quality=quality,
        metadata={"topic": topic, "attendees": [], "source_url": "", "start_time": "", "end_time": "", **meta},
    )


def local_record(path, folder):
    text = text_of(path).strip()
    if not text:
        raise MatrixError("会议导出文件为空，请等待下载完成后重试。")
    title = field(text, "会议主题|会议名称|主题")
    start = field(text, "会议开始时间|开始时间|会议时间")
    when = re.search(DATE, start)
    start = when[0] if when else ""
    end = field(text, "会议结束时间|结束时间")
    number = field(text, "会议号|会议 ID|会议ID")
    code = re.sub(r"[\s-]", "", number) if re.fullmatch(r"[\d\s-]+", number) else ""
    base = re.sub(
        r"^[【\[(（]?" + LABEL + r"[】\])） _-]+|[ _（(\[【-]+" + LABEL + r"[】\])）]?$", "", path.stem
    ).strip()
    title = title or base or path.stem
    group = str(path.parent / (base or path.stem))
    file_key = "file:" + sha256(group.encode()).hexdigest()
    normalized = re.sub(r"年|月|/|\.", "-", start).replace("日", "")
    try:
        date = datetime.strptime(normalized[:16], "%Y-%m-%d %H:%M")
        key = f"{code}:{date:%Y-%m-%d %H:%M}" if code else file_key
    except ValueError:
        key = file_key
    speakers = field(text, "参会人(?:员)?|与会人员|参会成员")
    people = [s.strip() for s in re.split(r"[,，、;；]", speakers) if s.strip()]
    quality = (
        "逐字稿"
        if path.suffix.lower() == ".srt" or re.search("逐字稿|转写|字幕", path.stem)
        else "纪要"
        if "纪要" in (path.stem + text[:80])
        else "会议原文"
    )
    if re.search(r"(?m)^#{1,5}\s*(会议逐字稿|逐字稿|文字转写|会议转写)\s*$", text):
        quality = "逐字稿"
    result = original(key, title, text, quality, start_time=start, end_time=end, attendees=people)
    result["_file_key"] = "meeting:" + file_key
    return result


def scan(folder):
    root = Path(folder)
    if (
        not root.is_absolute()
        or not root.is_dir()
        or root.is_symlink()
        or root.resolve() in (Path(root.anchor), Path.home().resolve())
    ):
        raise MatrixError("请选择存放腾讯会议导出文件的专用文件夹。")
    base = root.resolve()
    found = []
    size = 0

    def safe(p):
        return (
            not p.is_symlink()
            and not getattr(p, "is_junction", lambda: False)()
            and p.resolve().is_relative_to(base)
        )

    def failed(_):
        raise MatrixError("会议文件夹不可读取，请检查本机权限。")

    for parent, dirs, files in os.walk(root, onerror=failed):
        parent = Path(parent)
        dirs[:] = sorted(n for n in dirs if not n.startswith(".") and safe(parent / n))
        for name in sorted(files):
            p = parent / name
            if name.startswith((".", "~$")) or p.suffix.lower() not in FORMATS or not safe(p) or not p.is_file():
                continue
            size += p.stat().st_size
            if size > 128 * 1024 * 1024:
                raise MatrixError("此文件夹的会议资料超过 128 MB，请选择较小的导出文件夹。")
            found.append(local_record(p, root))
    identifiers = {}
    for rec in found:
        if rec["id"] != rec["_file_key"]:
            identifiers.setdefault(rec["_file_key"], set()).add(rec["id"])
    selected = {}
    for rec in found:
        known = identifiers.get(rec["_file_key"], set())
        if rec["id"] == rec["_file_key"] and len(known) == 1:
            rec["id"] = next(iter(known))
        old = selected.get(rec["id"])
        if old is None:
            selected[rec["id"]] = rec
            continue
        best, other = sorted(
            (rec, old), key=lambda r: (r["quality"] == "逐字稿", len(r["original"])), reverse=True
        )
        for k, v in other["metadata"].items():
            if not best["metadata"].get(k):
                best["metadata"][k] = v
        selected[rec["id"]] = best
    return list(selected.values())


def publish(root, records):
    """Never truncate the file the extractor reads. A later transcript can replace pending minutes."""
    with exclusive_lock(Path(root) / "state", wait=10), closing(State(Path(root) / "state/state.db")) as state:
        for rec in records:
            key = rec["id"]
            # A headerless SRT may have arrived before a dated export from the same folder.
            alias = rec.get("_file_key")
            if alias and outside.known_meeting(state, outside.meeting_id(KIND, alias)):
                key = alias
            mid = outside.meeting_id(KIND, key)
            meta = {**rec["metadata"], "original_kind": rec["quality"]}
            old = state.db.execute(
                "SELECT status,metadata,transcript_path FROM meeting_queue WHERE meeting_id=?", (mid,)
            ).fetchone()
            if not old:
                outside.put_meeting(root, state, KIND, key, meta, rec["original"], datetime.now(TZ))
            elif (
                old[0] in ("prepared", "quota_wait")
                and rec["quality"] == "逐字稿"
                and json.loads(old[1]).get("original_kind") == "纪要"
            ):
                data = (rec["original"].strip() + "\n").encode()
                digest = sha256(data).hexdigest()
                rel = Path(old[2]).with_name(digest + ".md")
                with (Path(root) / rel).open("wb") as f:
                    os.chmod(f.name, 0o600)
                    f.write(data)
                state.db.execute(
                    "UPDATE meeting_queue SET transcript_path=?,transcript_sha256=?,metadata=? WHERE meeting_id=? AND status IN ('prepared','quota_wait')",
                    (str(rel), digest, json.dumps({**json.loads(old[1]), **meta}, ensure_ascii=False), mid),
                )
                state.db.commit()

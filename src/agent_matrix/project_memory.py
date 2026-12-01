"""The project facts shown in memory and read before doing work. Owner edits are keyed by project ID."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import hashlib
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import db as database
from .models import MatrixError
from .timeutil import TZ

STATUS = {"current": "当前", "next": "下一版", "planned": "规划中", "review": "已提审", "done": "已完成"}
FIELDS = ("summary", "decisions", "resources")
LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")


def dossier_path(root, name):
    name = re.sub(r'[\\/:*?"<>|\n]', "", str(name or "")).strip()[:30]
    if not name:
        raise ValueError("档案名不能为空。")
    return Path(root) / "state" / "xiaobo" / "档案" / f"{name}.md"


def _resource_index(entries):
    """Group Feishu/Lark record and view links at the table level. Other destinations keep their original URLs."""
    docs = {}
    destinations = {}
    for label, url, table_name in entries:
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
            feishu = any(host == d or host.endswith("." + d) for d in ("feishu.cn", "larksuite.com", "larkoffice.com"))
        except ValueError:
            continue
        if feishu and re.fullmatch(r"/(?:base|wiki|docx?|docs)/[a-zA-Z0-9]+/?", parts.path):
            query = parse_qsl(parts.query, keep_blank_values=True)
            table = dict(query).get("table", "")
            keep = [(k, v) for k, v in query if k not in {"table","view","record","field","from","from_source","share_from"}]
            doc = parts._replace(path=parts.path.rstrip("/"), query=urlencode(keep), fragment="").geturl()
            target = urlsplit(doc)._replace(query=urlencode(keep + ([("table", table)] if table else []))).geturl()
        else:
            doc, target, table = url, url, ""
        destinations.setdefault(doc, set()).add(url)
        tables = docs.setdefault(doc, {})
        old = tables.get(table)
        if old is None or (table_name and not old[1]):
            tables[table] = (label, table_name, target)
    lines = []
    for doc, tables in docs.items():
        # A book-level link adds no destination when its tables are already listed.
        if len(tables) > 1:
            tables.pop("", None)
        for index, (label, table_name, target) in enumerate(tables.values(), 1):
            if len(destinations[doc]) == 1:
                target = next(iter(destinations[doc]))  # retain a deliberately selected record/anchor
            if not label and len(tables) > 1:
                label = "数据表"
            if table_name:
                label += " · " + table_name
            elif len(tables) > 1 and sum((other[0] or "数据表") == label and not other[1] for other in tables.values()) > 1:
                label = f"{label} · 数据表 {index}" if label != "数据表" else f"数据表 {index}"
            lines.append(f"[{label}]({target})" if label else target)
    return "\n".join(lines)


def _facts(root, db, pid, name):
    path = dossier_path(root, name)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    summary, decisions, links = "", [], {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith(("#", "类型：", "类型:")):
            continue
        if not summary and not line.startswith(("-", "*", "资料", "定过", "决定")):
            summary = re.split(r"(?<=[。！？])", line, maxsplit=1)[0]
        rule = re.match(r"^(?:[-*]\s*)?(?:定过|决定|已定|已确定|规则)[：:]\s*(.+)", line)
        if rule:
            decisions.append(rule[1])
        if re.search(r"资料|索引|评审稿|主稿", line):
            for label, url in LINK.findall(line):
                links.setdefault(url, label)
    schedules = []
    for (source,) in db.execute("SELECT DISTINCT source FROM versions WHERE project_id=? AND source LIKE '%http%'", (pid,)):
        start = 0
        for match in re.finditer(r'https?://[^\s；，。、《》（）)】<>]+', source):
            # Sources may list several adjacent 《titles》 and URLs in one line.
            caption = source[start:match.start()]
            start = match.end()
            title = re.search(r"《([^》]+)》", caption)
            table = re.search(r"(?:数据表|子表)\s*[：:]?\s*[《「“]([^》」”]+)[》」”]", caption)
            schedules.append((title[1] if title else "版本排期", match[0], table[1] if table else ""))
    entries = schedules + [(label, url, "") for url, label in links.items()]
    facts = {"summary": summary, "decisions": "\n".join(dict.fromkeys(decisions))}
    row = db.execute("SELECT fields FROM project_memory WHERE project_id=?", (pid,)).fetchone()
    overrides = json.loads(row[0]) if row else {}
    facts.update(overrides)
    if "resources" in overrides:
        entries = []
        for raw in overrides["resources"].splitlines():
            line = raw.strip()
            if line:
                link = LINK.fullmatch(line)
                entries.append((link[1], link[2], "") if link else ("", line, ""))
    facts["resources"] = _resource_index(entries)
    return facts, overrides


def card(root, db, pid, name):
    facts, _ = _facts(root, db, pid, name)
    rows = db.execute("SELECT id,coalesce(owner_name,name),status,period,note FROM versions WHERE project_id=? ORDER BY id", (pid,))
    versions = [dict(id=i, name=n, status=s, stage=STATUS.get(s,s), period=t or "", note=note or "") for i,n,s,t,note in rows]
    versions.sort(key=lambda v: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", v["name"])])
    content = dict(id=pid, name=name, **facts, versions=versions)
    content["revision"] = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    return content


def cards(root):
    with closing(database.open(root, "xinxiang")) as db:
        return [card(root, db, pid, name) for pid,name in db.execute("SELECT id,name FROM projects WHERE active=1 ORDER BY id")]


def save(root, pid, revision, fields, edits):
    if not isinstance(fields, dict) or set(fields)-set(FIELDS) or not isinstance(edits, list):
        raise MatrixError("项目资料格式无效。")
    with closing(database.open(root, "xinxiang")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        project = db.execute("SELECT name FROM projects WHERE id=? AND active=1", (pid,)).fetchone()
        if not project:
            raise MatrixError("项目已移走，请刷新。")
        current = card(root, db, pid, project[0])
        if current["revision"] != revision:
            raise MatrixError("资料已有更新。请保留要修改的文字，重新打开编辑。")
        _, overrides = _facts(root, db, pid, project[0])
        for key, value in fields.items():
            if not isinstance(value, str) or len(value) > (500 if key=="summary" else 12000):
                raise MatrixError("内容过长，请缩短后保存。")
            if key=="resources":
                for line in value.splitlines():
                    if not line.strip():
                        continue
                    url = LINK.fullmatch(line.strip())
                    target = url[2] if url else line.strip()
                    if not re.fullmatch(r'https?://[^\s<>]+',target) or not urlsplit(target).hostname:
                        raise MatrixError("资料每行填写一个网页链接，或用 [资料名称](网址)。")
            overrides[key] = value.strip()
        if fields:
            db.execute("INSERT OR REPLACE INTO project_memory VALUES (?,?)", (pid, json.dumps(overrides,ensure_ascii=False)))
        for v in edits:
            if not isinstance(v,dict) or not all(isinstance(v.get(k),str) for k in ("name","status","period","note")):
                raise MatrixError("请核对版本资料。")
            vid, name, status = v.get("id"), v["name"].strip(), v["status"]
            if not name or len(name)>40 or status not in STATUS or len(v["period"])>80 or len(v["note"])>500:
                raise MatrixError("请核对版本名称、阶段、时间和范围。")
            if db.execute("SELECT 1 FROM versions WHERE project_id=? AND id<>? AND (name=? OR owner_name=?)", (pid,vid or 0,name,name)).fetchone():
                raise MatrixError("这个项目已经有同名版本。")
            if vid is None:
                db.execute("INSERT INTO versions(project_id,name,status,period,note,source,created,owner_edited) VALUES(?,?,?,?,?,'本人',?,1)",
                           (pid,name,status,v["period"],v["note"],datetime.now(TZ).isoformat(timespec="seconds")))
            elif not db.execute("UPDATE versions SET owner_name=?,status=?,period=?,note=?,owner_edited=1 WHERE id=? AND project_id=?",
                                (name,status,v["period"],v["note"],vid,pid)).rowcount:
                raise MatrixError("该版本不属于此项目。")
        return card(root, db, pid, project[0])


def as_text(facts):
    lines = [f"{label}：{facts[key]}" for key, label in zip(FIELDS, ("项目简介", "已定的事", "资料入口")) if facts.get(key)]
    for version in facts.get("versions", []):
        if version["status"] != "done":
            lines.append(" · ".join(filter(None, (version["name"], version["stage"], version["period"], version["note"]))))
    return "\n".join(lines)

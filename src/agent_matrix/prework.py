"""Owner-scoped prework: assess, prepare artifacts, publish, then request review.

This module never runs task text as commands, submits approvals, publishes to
external audiences, or marks the underlying business task complete.
"""
import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Literal
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from pydantic import BaseModel, ConfigDict, Field
from . import activity
from .values import draft_url as _draft_url
from .agents.pre_worker import FIELDS, assess, fingerprint
from .bitable import items, js, require_owned
from .config import load
from .delivery import send_once, require_message_receipt
from .feishu import Feishu, FeishuError
from .models import MatrixError, MatrixBusy
from .prework_store import WorkQueue
from .records import read_records, ensure_fields
from .schema import field, select
from .state import State, exclusive_lock
from .timeutil import TZ


EXTRA_FIELDS = [select("预做策略", ["自动判断", "仅备草稿", "不代做"]), field("预做指令"),
                field("预做结果摘要"), field("预做凭据", description="预做输入版本；用于防止覆盖人工修改。")]
OUTPUT_FIELDS = ["AI草稿链接", "预做结果摘要", "预做凭据"]


# Each deliverable type has required sections. No hard length cap: the prompt asks for brevity (a cap blocked real work).
TEMPLATES = {
    "需求文档": ["要解决什么问题|背景", "需求"],   # a|b: either heading will do
    "周报": ["本周完成", "进行中", "下周计划", "风险"],
    "数据汇总": ["结论", "口径"],
    "方案": ["推荐", "对比", "拍板"],
    "调研报告": ["结论"],
    "会议材料": ["议程", "决策", "背景"],
    "回复草稿": ["草稿", "确认"],
    "其他": [],
}
PLACEHOLDERS = ["TODO", "待补充", "XX", "（略）", "(略)", "此处填写", "待完善"]


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    input_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    kind: Literal["internal_result", "draft"]
    template: Literal["需求文档", "调研报告", "周报", "数据汇总", "方案", "会议材料", "回复草稿", "其他"]
    # One line in the 12:00/17:00 batch: "#15 周报初稿 · <summary>".
    summary: str = Field(min_length=1, max_length=40)
    artifact_path: str
    artifact_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    # Every completion criterion ticked, each with where it is met.
    checks: list[str] = Field(min_length=1, max_length=20)
    source_refs: list[str] = Field(min_length=1, max_length=30)
    # Half-finished work is not delivered: missing material means `prework block`.
    limitations: list[str] = Field(default_factory=list, max_length=0)
    confirmation: str = Field(default="", max_length=30)
    external_actions_performed: Literal[False] = False


def key_for(record_id, version):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", record_id or "") or not re.fullmatch(r"[a-f0-9]{64}", version or ""):
        raise MatrixError("预做事项 ID 或输入版本无效。")
    return f"prework:{record_id}:{version}"


def local_path(root, path):
    candidate = Path(path)
    candidate = candidate if candidate.is_absolute() else root / candidate
    candidate = candidate.resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise MatrixError("预做文件不在当前项目内。")
    return candidate


def _status(row):
    value = row.get("状态") or []
    return value[0] if isinstance(value, list) and len(value) == 1 else value if isinstance(value, str) else ""


def _saved_url(config, state, key):
    operation = state.operation(key+":doc")
    doc = (operation or {}).get("receipt") or {}
    doc = doc.get("document", {})
    url, token = doc.get("url", ""), doc.get("document_id", "")
    parsed = urlparse(url)
    if token and parsed.scheme == "https" and parsed.hostname == urlparse(config.base_url).hostname and parsed.path == "/docx/"+token:
        return url
    return None




def _our_draft(row, version, url):
    expected = _draft_url(url)
    return bool(expected and _status(row) in {"草稿已备", "待验收"} and row.get("预做凭据") == version
                and _draft_url(row.get("AI草稿链接")) == expected)


def setup(config, client, state):
    require_owned(config, state)
    coords = ["--base-token", config.base_token, "--table-id", config.tables["事项表"]]
    actual = {f.get("name", f.get("field_name")): f for f in items(client.call("+field-list", *coords))}
    for definition in EXTRA_FIELDS:
        old = actual.get(definition["name"])
        if old and old.get("type") != definition["type"]:
            raise MatrixError("预做字段类型与预期不一致：" + definition["name"])
    missing = [definition for definition in EXTRA_FIELDS if definition["name"] not in actual]
    if missing:
        key = "prework-fields:" + sha256(js(missing).encode()).hexdigest()
        state.once(key, lambda: client.call("+field-create", *coords, "--json", js(missing), "--i-have-read-guide", write=True))
    return {"ok": True, "requested_fields": [x["name"] for x in missing]}


def _v1(state):
    return state.get("brief-v1:migration-stage") == "v1_active"


def _rows(config, client, state):
    require_owned(config, state)
    from .agents.pre_worker import V1_FIELDS
    # 进度 / 卡点 are written on publish, so they must be read back too.
    fields = [*FIELDS, *OUTPUT_FIELDS, *(V1_FIELDS + ["交付物链接", "进度", "卡点"] if _v1(state) else [])]
    ensure_fields(client, "事项表", fields)
    return read_records(client, state, "事项表", fields)


def _claims_today(state, now):
    # Recorded for the record only; the owner asked for no cap on how much AI takes on.
    return state.get("prework-new-claims:" + now.date().isoformat(), [])


def check(config, client, state, now=None):
    if not config.prework_enabled:
        return {"ok": True, "run_model": False, "reason": "prework_disabled", "ready": []}
    if state.get("brief-v1:migration-stage") == "fields_ready_awaiting_owner_mapping":
        return {"ok": True, "run_model": False, "reason": "executor_mapping_pending",
                "ready": [], "blocked_to_notify": 0,
                "note": "执行方映射尚待本人确认；迁移期间不按旧规则接新事项或催确认。"}
    now = now or datetime.now(TZ)
    source_rows = _rows(config, client, state)
    result = assess(config, source_rows, today=now.date())
    if not result["ok"]:
        raise MatrixError("无法核验预做负责人，不执行。")
    queue = WorkQueue(state)
    queue.discover(result["candidates"], now)
    eligible = {(r["record_id"], r["input_version"]) for r in result["candidates"]}
    sources = {r["record_id"]: r for r in source_rows}
    for old in queue.list():
        pair = (old["record_id"], old["input_version"])
        if old["status"] not in {"queued", "running", "prepared", "blocked"} or pair in eligible:
            continue
        fresh = sources.get(pair[0])
        url = _saved_url(config, state, key_for(*pair))
        if fresh and fingerprint(fresh) == pair[1] and _our_draft(fresh, pair[1], url):
            continue
        queue.invalidate(*pair, now)
    def unknown_delivery(row):
        batch = state.get(key_for(row["record_id"], row["input_version"])+":batch")
        operation = state.operation(batch) if batch else None
        return bool(operation and operation["status"] not in {"done", "not_sent", "cancelled"})
    unresolved = [r for r in queue.list() if unknown_delivery(r)]
    ready = [r for r in queue.ready(now) if not unknown_delivery(r)]
    ready.sort(key=lambda r: (r["candidate"].get("due_date") is None, r["candidate"].get("due_date") or "", r["record_id"]))
    unnotified = [r for r in queue.list() if r["status"] == "blocked" and not unknown_delivery(r)
                 and not state.get(key_for(r["record_id"], r["input_version"])+":notice")]
    if _v1(state):
        # v1: results/blockers not yet sent wake the run so `notify` sends them right away.
        unnotified = [r for r in queue.list() if not state.get(key_for(r["record_id"], r["input_version"])+":sent-now")
                      and (r["status"] == "blocked" or state.get(key_for(r["record_id"], r["input_version"])+":published"))
                      and r["status"] not in {"stale", "done"}]
    running = [r for r in queue.list() if r["status"] == "running" and r.get("lease_until") and r["lease_until"] > now.isoformat()]
    return {"ok": True, "run_model": bool(ready or unnotified), "reason": "actionable" if ready or unnotified else "idle",
            "in_progress_elsewhere": [{"record_id": r["record_id"], "title": r["candidate"]["title"],
                                       "until": r["lease_until"][11:16]} for r in running],
            "ready": [{"record_id": r["record_id"], "input_version": r["input_version"], "status": r["status"],
                       "title": r["candidate"]["title"], "due_date": r["candidate"].get("due_date")} for r in ready],
            "blocked_to_notify": len(unnotified), "candidate_count": result["candidate_count"],
            "awaiting_receipt_count": len(unresolved), "skipped": result["skipped"]}


def current(config, client, state, record_id, version, *, published=None):
    if not config.prework_enabled:
        raise MatrixError("预做开关已关闭。")
    row = next((r for r in _rows(config, client, state) if r["record_id"] == record_id), None)
    if not row or fingerprint(row) != version:
        raise MatrixError("原事项已删除或内容有变化，旧结果不会覆盖新内容。")
    if _our_draft(row, version, published):
        return row
    candidate = assess(config, [row])["candidates"]
    if not candidate:
        raise MatrixError("事项已完成、取消、改归属或不再允许预做。")
    return row


def prepare(config, client, state, record_id, version):
    key = key_for(record_id, version)
    current(config, client, state, record_id, version, published=_saved_url(config, state, key))
    queue = WorkQueue(state)
    now = datetime.now(TZ)
    claimed = queue.claim(record_id, version, now)
    if not claimed:
        raise MatrixError("预做事项已有处理者或尚未到重试时间。")
    if _v1(state) and not state.get("prework-ever-claimed:" + record_id):
        if not claimed["candidate"].get("rework"):
            today = _claims_today(state, now)
            if record_id not in today:
                state.set("prework-new-claims:" + now.date().isoformat(), [*today, record_id])
        state.set("prework-ever-claimed:" + record_id, now.isoformat())
    if claimed["result_path"]:
        result_file = local_path(client.root, claimed["result_path"])
        if sha256(result_file.read_bytes()).hexdigest() != claimed["result_sha256"]:
            raise MatrixError("中断前的结果文件已变化，需核对后再续接。")
        claimed = queue.prepared(record_id, version, claimed["result_path"], claimed["result_sha256"], datetime.now(TZ))
    directory = client.root / "state/prework" / (record_id + "-" + version[:16])
    directory.mkdir(parents=True, exist_ok=True); directory.chmod(0o700)
    context = directory / "context.json"
    context.write_text(js(claimed["candidate"])); context.chmod(0o600)
    previous = _previous_draft(state, record_id, version)
    return {"ok": True, "context_path": str(context), "row": claimed,
            "draft": state.get(key+":draft"), "published": state.get(key+":published"),
            "notes": read_notes(client.root, record_id), "notes_path": str(notes_path(client.root, record_id)),
            "previous_draft": previous,
            "read_first": "先读 notes（上一轮做到哪、卡在哪、本人补过什么要求），有 previous_draft 就在它的基础上改，不要从头再来。"}


# ---- one notebook per item: every session that touches it reads it first and adds to it -----------

def notes_path(root, record_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", record_id or ""):
        raise MatrixError("事项 ID 无效。")
    return Path(root) / "state/prework/notes" / f"{record_id}.md"


def read_notes(root, record_id, last=40):
    try:
        lines = notes_path(root, record_id).read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-last:])


def add_note(root, record_id, text):
    path = notes_path(root, record_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now(TZ):%m-%d %H:%M}"
    body = re.sub(r"\s+", " ", str(text)).strip()[:600]
    line = f"[{stamp}] " + body
    with path.open("a", encoding="utf-8") as stream:
        stream.write(line + "\n")
    try:  # the same line goes into the item's conversation in 小清
        from .thread import from_note
        from_note(root, record_id, body, stamp=stamp)
    except Exception as exc:
        activity.swallowed(root, "prework.add_note", exc)
    return line


def _previous_draft(state, record_id, version):
    """The latest draft made for an earlier version of the same item, to build on."""
    rows = state.db.execute("SELECT key, value FROM kv WHERE key LIKE ? AND key LIKE '%:draft'", (f"prework:{record_id}:%",)).fetchall()
    drafts = []
    for k, v in rows:
        if k == key_for(record_id, version) + ":draft":
            continue
        try:
            d = json.loads(v)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("draft_path"):
            drafts.append(d["draft_path"])
    return drafts[-1] if drafts else None


def report_progress(config, client, state, record_id, text):
    """A visible step, e.g. "2/4 已拉完今天数据": written to 进度 (shown on the panel) and to the notebook."""
    from .workflow import Gateway
    short = re.sub(r"\s+", " ", str(text)).strip()[:15]
    gateway = Gateway(client, state)
    row = next((r for r in gateway.rows() if r["record_id"] == record_id), None)
    if not row:
        raise MatrixError("事项不存在。")
    status = row.get("状态")
    status = status[0] if isinstance(status, list) and status else status
    if status in {"完成", "取消"}:
        raise MatrixError("事项已结束，不再更新进度。")
    gateway.update(row, {"进度": short}, f"prework-progress:{record_id}:{sha256((short + datetime.now(TZ).isoformat()).encode()).hexdigest()[:12]}",
                   "prework:progress")
    add_note(client.root, record_id, "进度：" + str(text))
    return {"ok": True, "progress": short}


def draft_init(config, client, state, record_id, version, decision):
    key = key_for(record_id, version)
    current(config, client, state, record_id, version)
    row = WorkQueue(state).get(record_id, version)
    if not row or row["status"] != "running":
        raise MatrixError("先领取预做事项，再开始制作。")
    saved = state.get(key+":draft")
    if saved:
        return saved
    if not isinstance(decision, dict) or not decision.get("audience") or not decision.get("reader_task"):
        raise MatrixError("文档缺少读者、阅读任务和版式决策。")
    receipt = state.once(key+":draft-init", lambda: client._exec([
        "docs", "+script", "--command", "init-draft", "--presentation-decision", js(decision), "--format", "json"]))
    cwd = Path(receipt.get("cwd", "")).resolve()
    if cwd != client.root.resolve():
        raise MatrixError("文档草稿创建到了不同工作目录，停止发布。")
    path = local_path(client.root, receipt.get("draft_path", ""))
    if path.suffix != ".xml" or not (path.parent/".presentation-decision.json").is_file():
        raise MatrixError("文档初始化缺少有效草稿路径或版式基线。")
    result = {"draft_path": str(path.relative_to(client.root)), "workspace": str(path.parent.relative_to(client.root))}
    state.set(key+":draft", result)
    return result


def _xml_text(value):
    if "<!DOCTYPE" in value.upper() or "<!ENTITY" in value.upper():
        raise MatrixError("预做文档不接受外部实体或自定义声明。")
    try:
        node = ET.fromstring("<document>" + value + "</document>")
    except ET.ParseError as exc:
        raise MatrixError("预做文档 XML 不完整，不能发布。") from exc
    return "".join("".join(node.itertext()).split())


def stage(config, client, state, result_path):
    path = local_path(client.root, result_path)
    result = Result.model_validate_json(path.read_text())
    key = key_for(result.record_id, result.input_version)
    fresh = current(config, client, state, result.record_id, result.input_version)
    if fresh.get("预做策略") in (["仅备草稿"], "仅备草稿") and result.kind != "draft":
        raise MatrixError("该事项只允许准备草稿。")
    draft = state.get(key+":draft")
    artifact = local_path(client.root, result.artifact_path)
    if not draft or artifact != local_path(client.root, draft["draft_path"]):
        raise MatrixError("结果不属于本事项初始化的草稿。")
    data = artifact.read_bytes()
    if not data or len(data) > 2_000_000 or sha256(data).hexdigest() != result.artifact_sha256:
        raise MatrixError("预做文件缺失、过大或指纹不一致。")
    text = _xml_text(data.decode())
    if not text.strip():
        raise MatrixError("结果文档为空。")
    sections = TEMPLATES[result.template]
    missing = [name for name in sections if name not in text]
    if missing:
        raise MatrixError("没做完：模板必备栏目缺少「" + "、".join(missing) + "」，补齐后再交付。")
    found = [word for word in PLACEHOLDERS if word in text]
    if found:
        raise MatrixError("没做完：文档里还有占位文字「" + "、".join(found) + "」。")
    if _v1(state) and result.template == "其他" and not (fresh.get("完成标准") or "").strip():
        raise MatrixError("事项没有完成标准，不能按「其他」交付；先在卡点里问本人做到什么程度算完。")
    check_result = client._exec(["docs", "+script", "--command", "parse", "--content", "@./"+artifact.relative_to(client.root).as_posix(), "--format", "json"])
    if check_result.get("assessment", {}).get("status") != "passed":
        raise MatrixError("文档版式或资源检查未通过，不能发布。")
    canonical = js(result.model_dump())
    old = state.get(key+":validated")
    if old is not None and old != canonical:
        raise MatrixError("该事项已有确定的预做结果，不自动改版或重复发布。")
    state.set(key+":validated", canonical)
    WorkQueue(state).prepared(result.record_id, result.input_version, str(path.relative_to(client.root)), sha256(path.read_bytes()).hexdigest(), datetime.now(TZ))
    return {"ok": True, "status": "prepared", "record_id": result.record_id, "input_version": result.input_version}


def publish(config, client, state, record_id, version):
    key = key_for(record_id, version)
    queue = WorkQueue(state); row = queue.get(record_id, version)
    if not row or row["status"] not in {"prepared", "running", "done"}:
        raise MatrixError("该事项尚无可发布的预做结果。")
    old = state.get(key+":published")
    if old:
        current(config, client, state, record_id, version, published=old["url"])
        return old
    current(config, client, state, record_id, version, published=_saved_url(config, state, key))
    pending = [x for x in state.pending() if x.startswith("prework:"+record_id+":") and state.operation(x)["status"] != "not_sent"
               and x != key+":writeback"]  # an unconfirmed write-back is reconciled below by reading it back
    if pending:
        raise MatrixError("该事项存在未确认的历史写入，先核对后再发布。")
    validated = state.get(key+":validated")
    if not validated:
        raise MatrixError("没有通过文档校验的结果。")
    result = Result.model_validate_json(validated)
    artifact = local_path(client.root, result.artifact_path)
    if sha256(artifact.read_bytes()).hexdigest() != result.artifact_sha256:
        raise MatrixError("结果文件在校验后变化，停止发布。")
    argv = ["docs", "+create", "--content", "@./"+artifact.relative_to(client.root).as_posix(),
            "--doc-format", "xml", "--parent-position", "my_library", "--as", "user"]
    def create():
        try:
            client._exec([*argv, "--dry-run"])
        except FeishuError as exc:
            exc.not_sent = True
            raise
        return client._exec(argv)
    receipt = state.once(key+":doc", create)
    doc = receipt.get("document", {})
    url, token = doc.get("url", ""), doc.get("document_id", "")
    parsed = urlparse(url)
    if not token or parsed.scheme != "https" or parsed.hostname != urlparse(config.base_url).hostname or parsed.path != "/docx/"+token:
        raise MatrixError("新文档回执的 ID 或地址未核验，不发送结果。")
    if receipt.get("warnings"):
        raise MatrixError("文档已创建但存在局部警告；保留原文档，修复后再交付，不重新创建。")
    fetched = client._exec(["docs", "+fetch", "--doc", token, "--detail", "with-ids", "--doc-format", "xml", "--as", "user"])
    remote = fetched.get("document", {})
    expected = _xml_text(artifact.read_text())
    if remote.get("document_id") not in (None, token) or expected not in _xml_text(remote.get("content", "")):
        raise MatrixError("文档正文读回不一致，暂不标记结果已备。")
    current(config, client, state, record_id, version, published=url)
    patch = {"状态": ["待验收" if _v1(state) else "草稿已备"], "AI草稿链接": url, "预做结果摘要": result.summary, "预做凭据": version}
    if _v1(state):
        patch.update({"交付物链接": url, "进度": "1/1 已交付", "卡点": None})
    def written(fresh):
        return not any((_draft_url(fresh.get(name)) != _draft_url(value)) if name in {"AI草稿链接", "交付物链接"}
                       else (fresh.get(name) or None) != value for name, value in patch.items())
    def update():
        response = client.call("+record-batch-update", "--base-token", config.base_token, "--table-id", config.tables["事项表"],
                               "--json", js({"update_records": {record_id: patch}}), write=True)
        if response.get("ignored_fields"):
            raise MatrixError("预做结果回写有字段被忽略，需核对，不自动重试。")
        if not written(current(config, client, state, record_id, version, published=url)):
            raise MatrixError("结果回写尚未读回确认，保留待核对。")
        return {"verified_by_readback": True}
    previous = state.operation(key+":writeback")
    if previous and previous["status"] == "pending":
        # Self-repair: the earlier write may have landed. Confirm it by reading back; never rewrite blindly.
        if not written(current(config, client, state, record_id, version, published=url)):
            raise MatrixError("结果回写尚未读回确认，保留待核对。")
        state.confirm(key+":writeback", {"verified_by_readback": True, "reconciled": True})
    state.once(key+":writeback", update)
    published = {"record_id": record_id, "input_version": version, "title": row["candidate"]["title"], "url": url,
                 "summary": result.summary, "confirmation": result.confirmation, "limitations": result.limitations,
                 "kind": result.kind, "status": "awaiting_owner_confirmation"}
    state.set(key+":published", published)
    return published


def _md_plain(text):
    return "".join(re.sub(r"[#*`>|_\-\[\]()!~:：]", "", text).split())


def publish_markdown(config, client, state, record_id, version, path, result, *, title):
    """The AI employee's 交付.md → a Feishu document of the owner's, read back, then written to the item.

    Same guarantees as `publish`: one document per version (state.once), the body is read back before
    the item says 待验收, and the table write is confirmed by reading it back.
    """
    from .workflow import Gateway
    key = key_for(record_id, version)
    old = state.get(key + ":published")
    if old:
        return old
    queue = WorkQueue(state)
    if not queue.get(record_id, version):
        raise MatrixError("该事项没有在 AI 员工的队列里。")
    path = Path(path).resolve()
    rel = path.relative_to(client.root.resolve()).as_posix()
    data = path.read_bytes()
    if client.feishu_free():  # no document service: the deliverable stays on this computer and opens in 小清
        from . import localdoc
        url = localdoc.save(client.root, record_id, data, config.app_port)
        return _hand_over(config, client, state, record_id, version, url, rel, data, result, title)
    current(config, client, state, record_id, version, published=_saved_url(config, state, key))
    from . import habits
    text = data.decode("utf-8", errors="ignore")
    named = habits.doc_title(text)   # the document's own title (its first line), not the task's
    parts = _parts(path, text)       # text between the prototypes it shows; [text] when it shows none
    first = path.parent / ".发布-0.md"
    first.write_text(re.sub(r"^\s*#\s+.+\n?", "", parts[0][0], count=1) if named else parts[0][0], encoding="utf-8")
    argv = ["docs", "+create", "--content", "@./" + first.relative_to(client.root.resolve()).as_posix(), "--doc-format", "markdown",
            "--title", (named or re.sub(r"^(撰写|编写|起草|整理|准备|输出)[：:]?", "", str(title)) or str(title))[:60],
            "--parent-position", "my_library", "--as", "user"]
    def create():
        try:
            client._exec([*argv, "--dry-run"])
        except FeishuError as exc:
            exc.not_sent = True
            raise
        return client._exec(argv)
    receipt = state.once(key + ":doc", create)
    doc = receipt.get("document", {})
    url, token = doc.get("url", ""), doc.get("document_id", "")
    parsed = urlparse(url)
    if not token or parsed.scheme != "https" or parsed.hostname != urlparse(config.base_url).hostname or parsed.path != "/docx/" + token:
        raise MatrixError("新文档回执的 ID 或地址未核验，不发送结果。")
    for i, (_, picture, caption) in enumerate(parts):   # each prototype / chart where the text shows it, then the text after it
        if not picture:
            continue
        if isinstance(picture, dict):   # a mermaid chart: a whiteboard in the document, drawn by Feishu
            from html import escape
            board = path.parent / f".发布-图{i}.xml"
            board.write_text(f'<whiteboard type="mermaid">{escape(picture["mermaid"], quote=False)}</whiteboard>', encoding="utf-8")
            drawn = board.relative_to(client.root.resolve()).as_posix()
            state.once(f"{key}:board{i}", lambda: client._exec(["docs", "+update", "--doc", token, "--command", "append",
                                                               "--doc-format", "xml", "--content", "@./" + drawn, "--as", "user"]))
        else:
            shown = picture.relative_to(client.root.resolve()).as_posix()
            state.once(f"{key}:image{i}", lambda: client._exec(["docs", "+media-insert", "--doc", token, "--file", "./" + shown,
                                                               "--caption", caption[:80], "--as", "user"]))
        if i + 1 < len(parts) and parts[i + 1][0].strip():
            seg = path.parent / f".发布-{i + 1}.md"
            seg.write_text(parts[i + 1][0], encoding="utf-8")
            more = seg.relative_to(client.root.resolve()).as_posix()
            state.once(f"{key}:text{i + 1}", lambda: client._exec(["docs", "+update", "--doc", token, "--command", "append",
                                                                  "--doc-format", "markdown", "--content", "@./" + more, "--as", "user"]))
    fetched = client._exec(["docs", "+fetch", "--doc", token, "--doc-format", "markdown", "--as", "user"])
    remote = _md_plain((fetched.get("document") or {}).get("content", "") or json.dumps(fetched, ensure_ascii=False))
    lines = [_md_plain(x)[:14] for x in MERMAID.sub("", data.decode("utf-8")).splitlines()   # a chart reads back as a whiteboard
             if x.strip() and not x.lstrip().startswith(("#", "|", "```", "!["))]
    probes = [x for x in lines if len(x) >= 6][:3]
    if not probes or not all(p in remote for p in probes):
        raise MatrixError("文档正文读回不一致，暂不标记待验收。")
    return _hand_over(config, client, state, record_id, version, url, rel, data, result, title)


LOCAL_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")


MERMAID = re.compile(r"```mermaid[ \t]*\n(.*?)\n?```[ \t]*", re.S)


def _parts(path, text):
    """[(text, picture, caption)]: the document cut at each local picture it shows (a prototype it drew) and at each
    mermaid chart (picture {"mermaid": code}: drawn as a Feishu whiteboard, not left as code), so each one is put where
    it stands. A picture that is not there, or a web link, stays as written."""
    out, start, picture, caption = [], 0, None, ""
    cuts = []
    for m in LOCAL_IMAGE.finditer(text):
        ref = m.group(2)
        found = (Path(path).parent / ref).resolve()
        if ref.startswith(("http://", "https://")) or not found.is_file() or Path(path).parent.resolve() not in found.parents:
            continue
        cuts.append((m.start(), m.end(), found, m.group(1) or found.stem))
    cuts += [(m.start(), m.end(), {"mermaid": m.group(1).strip()}, "") for m in MERMAID.finditer(text) if m.group(1).strip()]
    for begin, end, what, said in sorted(cuts, key=lambda c: c[0]):
        if begin < start:
            continue   # an image written inside a chart's code: part of the chart
        out.append((text[start:begin], picture, caption))
        start, picture, caption = end, what, said
    out.append((text[start:], picture, caption))
    # (text before the first picture, None, ""), then (text after picture k, picture k, its caption) — shift so each
    # entry is (text, the picture that follows it): what the publisher walks through
    return [(out[i][0], out[i + 1][1] if i + 1 < len(out) else None, out[i + 1][2] if i + 1 < len(out) else "") for i in range(len(out))]


def publish_inline(config, client, state, record_id, version, path, result, *, title):
    """A short result (a reply draft, an answer, a list) is read in the item's conversation, not filed as a document:
    the item says 待验收 the same way, only without a document link."""
    key = key_for(record_id, version)
    old = state.get(key + ":published")
    if old:
        return old
    if not WorkQueue(state).get(record_id, version):
        raise MatrixError("该事项没有在 AI 员工的队列里。")
    path = Path(path).resolve()
    return _hand_over(config, client, state, record_id, version, "", path.relative_to(client.root.resolve()).as_posix(),
                      path.read_bytes(), result, title)


def _hand_over(config, client, state, record_id, version, url, rel, data, result, title):
    """The item says 待验收 and points at the deliverable; the write is confirmed by reading it back."""
    from .workflow import Gateway
    key, queue = key_for(record_id, version), WorkQueue(state)
    row = current(config, client, state, record_id, version, published=url)
    queue.prepared(record_id, version, rel, sha256(data).hexdigest(), datetime.now(TZ))
    gateway = Gateway(client, state)
    patch = {"状态": ["待验收"], "预做结果摘要": str(result.get("summary"))[:40], "预做凭据": version, "进度": "已交付", "卡点": None,
             **({"AI草稿链接": url, "交付物链接": url} if url else {})}   # a result read in the conversation has no link
    gateway.update(row, patch, key + ":writeback-md", "worker:publish")
    release_parent(gateway, row)
    published = {"record_id": record_id, "input_version": version, "title": str(title), "url": url,
                 "summary": str(result.get("summary"))[:40], "confirmation": str(result.get("confirmation") or "")[:30],
                 "limitations": [], "kind": "internal_result", "status": "awaiting_owner_confirmation"}
    state.set(key + ":published", published)
    return published


def release_parent(gateway, row):
    """An AI 备材料 was handed in: the owner's own step that waited for it goes on now (the material is there to look at,
    no need to approve it first). Returns the parent's number, or None."""
    one = lambda v: v[0] if isinstance(v, list) and v else v
    n = row.get("编号")
    for x in row.get("父事项") or []:
        pid = x.get("id", x.get("record_id")) if isinstance(x, dict) else None
        parent = next((r for r in gateway.rows() if r.get("record_id") == pid), None) if pid else None
        if parent and one(parent.get("状态")) == "卡住" and f"#{n}" in str(parent.get("卡点") or ""):
            gateway.update(parent, {"状态": ["进行中"], "卡点": None, "进度": f"材料备好了，看 #{n}"},
                           f"release:{pid}:{row['record_id']}", "worker:publish")
            return parent.get("编号")
    return None


def notify(config, client, state, max_items=3):
    if isinstance(max_items, bool) or not isinstance(max_items, int) or not 1 <= max_items <= 8:
        raise MatrixError("合并发送条数必须是 1 到 8 的整数。")
    if _v1(state):
        return notify_now(config, client, state)
    queue = WorkQueue(state)
    notices = []
    for row in queue.list():
        key = key_for(row["record_id"], row["input_version"])
        if state.get(key+":notice") or row["status"] in {"stale", "done"}:
            continue
        published = state.get(key+":published")
        if published:
            current(config, client, state, row["record_id"], row["input_version"], published=published["url"])
            notices.append({"key": key, "row": row, "result": published})
        elif row["status"] == "blocked":
            notices.append({"key": key, "row": row, "result": None})
    if not notices:
        return {"ok": True, "sent": False, "reason": "no_new_results"}
    # Persist batch membership before sending; interrupted marking never regroups
    # an already-sent item into a different message key.
    old_batch = next((state.get(n["key"]+":batch") for n in notices if state.get(n["key"]+":batch")), None)
    if old_batch:
        batch = old_batch; members = state.get(batch+":members")
        if not members:
            raise MatrixError("合并发送缺少原批次，需核对回执。")
        notices = [n for n in notices if n["key"] in members]
    else:
        notices = notices[:max_items]
        members = [n["key"] for n in notices]
        batch = "prework-notify-"+sha256(js(members).encode()).hexdigest()[:32]
        state.set(batch+":members", members)
        for n in notices:
            state.set(n["key"]+":batch", batch)
    lines = ["【预做结果｜请你确认】"]
    for n in notices:
        row, result = n["row"], n["result"]
        if result:
            lines += ["", row["candidate"]["title"], result["summary"], result["url"], "请确认："+result["confirmation"]]
            if result["limitations"]:
                lines += ["待补充："+"；".join(result["limitations"])]
        else:
            lines += ["", row["candidate"]["title"], "暂未执行："+str(row.get("reason") or row.get("error") or "需要补充材料或确认")]
    lines += ["", "可在 Cindy 对话里回复事项名称和修改意见。结果已备不等于业务事项已验收，尚未自动打完成勾。"]
    text = "\n".join(lines)
    frozen = state.get(batch+":text")
    if frozen is not None:
        text = frozen
    if len(text.encode("utf-8")) > 18000:
        raise MatrixError("合并消息超过 18000 字节，未发送、未标记送达；请核对完整内容后再处理。")
    if frozen is None:
        state.set(batch+":text", text)
    receipt = send_once(state, batch, lambda: client.send_self(text, batch))
    for n in notices:
        if n["result"]:
            queue.done(n["row"]["record_id"], n["row"]["input_version"], receipt)
        state.set(n["key"]+":notice", receipt)
    return {"ok": True, "sent": True, "count": len(notices), "receipt": require_message_receipt(receipt)}


def notify_now(config, client, state):
    """Owner wants control: every finished result and every new blocker goes out right away.

    One short line per item; all items finished in this run share one message.
    """
    from .workflow import Gateway
    queue = WorkQueue(state)
    pending = []
    for row in queue.list():
        key = key_for(row["record_id"], row["input_version"])
        if state.get(key+":sent-now") or row["status"] in {"stale", "done"}:
            continue
        published = state.get(key+":published")
        if published:
            pending.append(("result", key, row, published))
        elif row["status"] == "blocked":
            # Same item stuck for the same reason within a day: already told, do not repeat.
            said = state.get("blocked-notified:" + row["record_id"]) or {}
            if said.get("reason") == row.get("reason") and said.get("at", "") > (datetime.now(TZ) - timedelta(hours=24)).isoformat():
                state.set(key+":sent-now", {"deduplicated": True}); state.set(key+":notice", {"deduplicated": True})
                continue
            pending.append(("blocked", key, row, None))
    if not pending:
        return {"ok": True, "sent": False, "reason": "no_new_results"}
    from . import brief_v1
    rows = {r["record_id"]: r for r in Gateway(client, state).rows()}
    today = datetime.now(TZ).date()
    done_items, stuck_items, handed_items, first = [], [], [], None
    for kind, key, row, published in pending:
        fresh = rows.get(row["record_id"], {})
        if not fresh.get("编号"):
            continue
        line = brief_v1.describe(fresh, today, {})
        if kind == "result":
            first = first or brief_v1.number(fresh["编号"])
            head, hint, color, _ = line
            if published.get("confirmation"):
                hint = (hint + " · " if hint else "") + "需你定：" + published["confirmation"][:30]
            done_items.append(brief_v1._row_item((head, hint, color, None), published["url"],
                                                 cmd=f"{brief_v1.number(fresh['编号'])} 过", cmd_label="通过"))
        elif row.get("reason") == HANDED:
            handed_items.append(brief_v1._row_item(line))
        else:
            stuck_items.append(brief_v1._row_item(line))
    blocks = []
    if done_items:
        blocks.append(brief_v1._block(f"做完了，请你看 · {len(done_items)} 件", "green", done_items))
    if handed_items:
        blocks.append(brief_v1._block(f"先做到一步，交给你接着聊 · {len(handed_items)} 件", "blue", handed_items))
    if stuck_items:
        blocks.append(brief_v1._block(f"卡住了，需要你补材料 · {len(stuck_items)} 件", "orange", stuck_items))
    if not blocks:
        return {"ok": True, "sent": False, "reason": "no_rows"}
    n = first or "编号"
    hint = f"回复：{n} 过（通过）· {n} 退 要改的地方 · 编号 + 材料（补材料）"
    title = "AI 做完了，请你验收" if done_items else "AI 卡住了，需要你补材料" if stuck_items else "AI 先做到一步，交给你接着聊"
    text = brief_v1.card(title, "", "green" if done_items else "orange", blocks, hint, state.get("brief-v1:board-url") or config.base_url,
                         summary=f"{title}：{len(done_items)} 件做完，{len(stuck_items)} 件卡住")
    batch = "prework-now-" + sha256(js([k for _, k, _, _ in pending]).encode()).hexdigest()[:32]
    frozen = state.get(batch+":card")
    if frozen is None:
        state.set(batch+":card", text)
    receipt = send_once(state, batch, lambda: client.send_card(frozen or text, batch))
    for kind, key, row, _ in pending:
        if kind == "result" and row["status"] == "prepared":
            queue.done(row["record_id"], row["input_version"], receipt)
        state.set(key+":sent-now", receipt)
        state.set(key+":notice", receipt)
        if kind == "blocked":
            state.set("blocked-notified:" + row["record_id"], {"reason": row.get("reason"), "at": datetime.now(TZ).isoformat()})
    return {"ok": True, "sent": True, "count": len(pending), "receipt": require_message_receipt(receipt)}


HANDED = "交给你接着聊"   # 进度 (and queue reason) of an item the AI took part way and handed to the owner to talk through


def mark_handed(config, client, state, record_id):
    """The AI did its part and handed the item to the owner to talk through: it waits on them, not stuck."""
    from .workflow import Gateway
    gateway = Gateway(client, state)
    row = next((r for r in gateway.rows() if r["record_id"] == record_id), None)
    if not row:
        raise MatrixError("事项不存在。")
    gateway.update(row, {"状态": ["卡住"], "卡点": HANDED, "进度": HANDED}, "prework-handoff:" + record_id + ":" + datetime.now(TZ).strftime("%Y%m%d%H%M%S"), "prework:handoff")


def mark_blocked(config, client, state, record_id, reason):
    """Show the blocker on the task itself and queue one line for the next brief."""
    from .workflow import Gateway, queue_notice
    gateway = Gateway(client, state)
    row = next((r for r in gateway.rows() if r["record_id"] == record_id), None)
    if not row:
        raise MatrixError("事项不存在。")
    blocker = re.sub(r"\s+", " ", reason).strip()[:28]
    gateway.update(row, {"状态": ["卡住"], "卡点": blocker, "进度": "卡住"}, "prework-block:" + record_id + ":" + sha256(blocker.encode()).hexdigest()[:12], "prework:block")


def main(argv=None):
    parser = argparse.ArgumentParser(description="预做评估、准备、结果交付；不对外提交")
    parser.add_argument("command", choices=["setup", "check", "status", "prepare", "draft-init", "stage", "publish", "notify", "block", "defer",
                                            "note", "progress"])
    parser.add_argument("--text", help="note / progress 的内容")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--record-id"); parser.add_argument("--version")
    parser.add_argument("--decision", help="内联版式决策 JSON；初始化前不预建文档或决策文件。"); parser.add_argument("--result", type=Path)
    parser.add_argument("--reason")
    parser.add_argument("--max-items", type=int, default=3, help="notify 单批合并条数，1–8，默认 3；已冻结批次保持原成员。")
    args = parser.parse_args(argv)
    path = args.config.resolve(); config = load(path)
    try:
        with exclusive_lock(path.parent/"state", wait=0 if args.command == "check" else 90):
            state = State(path.parent/"state/state.db")
            try:
                queue = WorkQueue(state)
                if args.command == "status":
                    result = {"ok": True, "enabled": config.prework_enabled, "lead_days": config.prework_lead_days, "rows": queue.list()}
                else:
                    client = Feishu(config, path.parent); client.verify_owner(client.auth()); require_owned(config, state)
                    if args.command == "setup": result = setup(config, client, state)
                    elif args.command == "check": result = check(config, client, state)
                    elif args.command == "prepare": result = prepare(config, client, state, args.record_id, args.version)
                    elif args.command == "draft-init":
                        if not args.decision: raise MatrixError("缺少版式决策。")
                        result = draft_init(config, client, state, args.record_id, args.version, json.loads(args.decision))
                    elif args.command == "stage":
                        if not args.result: raise MatrixError("缺少结果清单文件。")
                        result = stage(config, client, state, args.result)
                    elif args.command == "publish": result = publish(config, client, state, args.record_id, args.version)
                    elif args.command == "notify": result = notify(config, client, state, max_items=args.max_items)
                    elif args.command == "note":
                        if not args.record_id or not args.text: raise MatrixError("note 需要 --record-id 和 --text。")
                        result = {"ok": True, "note": add_note(path.parent, args.record_id, args.text)}
                    elif args.command == "progress":
                        if not args.record_id or not args.text: raise MatrixError("progress 需要 --record-id 和 --text。")
                        result = report_progress(config, client, state, args.record_id, args.text)
                    else:
                        key_for(args.record_id, args.version)
                        if not args.reason: raise MatrixError("需要明确的卡点说明。")
                        if args.command == "block":
                            queue.block(args.record_id,args.version,args.reason)
                            add_note(path.parent, args.record_id, "卡住：" + args.reason)
                            if _v1(state):
                                mark_blocked(config, client, state, args.record_id, args.reason)
                        else: queue.defer(args.record_id,args.version,datetime.now(TZ),args.reason)
                        result = {"ok": True}
                print(js(result))
                from . import activity
                if args.command == "check":
                    activity.beat(path.parent, "代做检查", f"可做 {len(result.get('ready', []))} 件")
                elif args.command in {"publish", "block"}:
                    item = queue.get(args.record_id, args.version) if args.version else None
                    title = result.get("title") or (item or {}).get("candidate", {}).get("title") or "一件事"
                    activity.log(path.parent, "prework", ("做完待你验收：" if args.command == "publish" else "卡住了：") + title,
                                 ref="prework:" + args.command + ":" + args.record_id)
                    if args.command == "publish":
                        activity.resolve(path.parent, "prework:publish:" + args.record_id)
                return 2 if args.command == "check" and not result.get("run_model") else 0
            finally: state.close()
    except MatrixBusy:
        print(js({"ok": True, "run_model": False, "reason": "busy"})); return 2
    except (MatrixError, OSError, ValueError) as exc:
        from . import activity
        activity.log(path.parent, "error", f"代做 {args.command} 出错", detail=str(exc), status="failed",
                     ref=f"prework:{args.command}:{args.record_id or ''}")
        print(js({"ok": False, "error": str(exc) if isinstance(exc, MatrixError) else "预做文件或结果格式异常，已停止。"})); return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Account-scoped grants, periodic reads and user actions for background data sources."""

from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import account_gate, membership, memories
from .config import load
from .models import MatrixError
from .sources import context_auth as auth, context_readers as readers
from .sources import domestic_crm, notes_read, tencent_exports, tencent_records
from .state import exclusive_lock


def _entries(root, owner):
    return auth.load_store(root).get(owner, {})


def view(root, cfg, owner):
    entries = _entries(root, owner)
    result = {}
    for kind, name in readers.LABELS.items():
        entry = entries.get(kind, {})
        cid, secret = auth.app_keys(cfg, kind)
        regions = (
            [dc for dc in readers.ZOHO_DOMAINS if all(auth.app_keys(cfg, kind, dc))] if kind == "zoho" else []
        )
        result[kind] = {
            **(
                {"enterprise": bool((cfg.context_oauth_apps or {}).get(kind, {}).get("app_id"))}
                if kind == tencent_exports.KIND
                else {}
            ),
            "name": name,
            "connected": bool(entry),
            "enabled": bool(entry.get("enabled")),
            "oauth": bool(regions)
            if kind == "zoho"
            else bool(cid and (kind not in {"hubspot", "xiaoshouyi"} or secret)),
            "regions": regions,
            "count": entry.get("count"),
            "last": entry.get("last", 0),
            "error": entry.get("error", ""),
        }
    return result


def _lock(root, name="registry", wait=3):
    return exclusive_lock(Path(root) / "state/context-locks" / name, wait=wait)


def _allowed(root, owner, cfg, kind, adding=False):
    if account_gate.require(root)["user"] != owner:
        raise MatrixError("账号已切换，请重新打开数据接入。")
    if adding:
        ok, _, why = membership.check_connect(root, cfg, kind)
        if not ok:
            raise MatrixError(why)
        if membership.source_kind(kind) in membership.selection(root, cfg)["locked"]:
            raise MatrixError("此来源已因额度暂停，可在会员页选择保留的来源。")
    elif membership.source_kind(kind) not in membership.selection(root, cfg)["allowed"]:
        raise MatrixError("此来源已暂停，可在会员页调整保留的来源。")


def _change(root, owner, kind, update, *, revision=None):
    with _lock(root):
        if account_gate.require(root)["user"] != owner:
            raise MatrixError("账号已切换。")
        store = auth.load_store(root)
        entries = store.setdefault(owner, {})
        old = entries.get(kind, {})
        if revision is not None and old.get("revision", "") != revision:
            raise MatrixError("此来源的设置已更新，请刷新。")
        new = update(old)
        if new is None:
            entries.pop(kind, None)
        else:
            entries[kind] = new
        auth.write_private(auth.store_path(root), store)


def _read(kind, creds):
    if kind == tencent_exports.KIND:
        return tencent_exports.scan(creds["folder"]) if "folder" in creds else tencent_records.read(creds)
    if kind in domestic_crm.FIELDS:
        return domestic_crm.read(kind, creds)
    if kind in notes_read.KINDS:
        return notes_read.read(kind, creds)
    return readers.read(kind, creds)


def _publish(root, owner, kind, records):
    if kind == tencent_exports.KIND:
        tencent_exports.publish(root, records)
        records = [{k: v for k, v in rec.items() if k not in {"original", "_file_key"}} for rec in records]
    memories.replace_source(root, owner, kind, records)


def _connect(root, owner, cfg, kind, creds, revision):
    _allowed(root, owner, cfg, kind, adding=True)
    records = _read(kind, creds)

    def save(old):
        _allowed(root, owner, cfg, kind, adding=True)
        _publish(root, owner, kind, records)
        return {
            "credentials": creds,
            "enabled": True,
            "revision": secrets.token_hex(12),
            "count": len(records),
            "last": time.time(),
            "next": time.time() + 900,
        }

    _change(root, owner, kind, save, revision=revision)
    return len(records)


def sync(root, cfg, owner, kind, *, force=False):
    with _lock(root, kind, wait=0):
        entry = _entries(root, owner).get(kind, {})
        if not entry.get("enabled"):
            raise MatrixError("此来源已暂停。")
        if not force and entry.get("next", 0) > time.time():
            return
        _allowed(root, owner, cfg, kind)
        rev = entry["revision"]
        try:
            creds = auth.refresh(cfg, kind, entry["credentials"])
            if creds != entry["credentials"]:
                _change(root, owner, kind, lambda old: dict(old, credentials=creds), revision=rev)
            records = _read(kind, creds)

            def publish(old):
                _allowed(root, owner, cfg, kind)
                _publish(root, owner, kind, records)
                return dict(
                    old, count=len(records), last=time.time(), next=time.time() + 900, failures=0, error=""
                )

            _change(root, owner, kind, publish, revision=rev)
        except Exception as exc:
            message = str(exc) if isinstance(exc, MatrixError) else "读取失败，请检查来源权限和资料格式后重试。"

            def failed(old):
                failures = min(6, old.get("failures", 0) + 1)
                return dict(old, error=message, failures=failures, next=time.time() + 60 * 2**failures)

            _change(root, owner, kind, failed, revision=rev)
            raise MatrixError(message) from None
        return len(records)


def tick(root, cfg):
    enabled = auth.enabled(root)
    if not enabled:
        return
    owner = account_gate.require(root)["user"]
    allowed = membership.selection(root, cfg)["allowed"]
    for kind in enabled:
        if membership.source_kind(kind) in allowed:
            try:
                sync(root, cfg, owner, kind)
            except MatrixError:
                continue
    if any(k in allowed for k in ("google_workspace", "microsoft_workspace")):
        calendar_briefs(root, allowed)


def calendar_briefs(root, allowed, now=None):
    """Local reminders from the calendar and known background. No meeting decisions are inferred."""
    from datetime import datetime, timedelta
    from . import inbox
    from .timeutil import TZ

    now = now or datetime.now(TZ)
    for event in memories.source_events(root):
        if event["source"] not in allowed or "date" in event["start_time"]:
            continue
        start = datetime.fromisoformat(event["start_time"]["datetime"]).astimezone(TZ)
        end = datetime.fromisoformat(event["end_time"]["datetime"]).astimezone(TZ)
        if now < start <= now + timedelta(minutes=45):
            phase = "会前准备"
        elif end <= now < end + timedelta(minutes=45):
            phase = "会后跟进"
        else:
            continue
        title = event["summary"]
        people = [n for n in event["attendees"] if n]
        lines = [phase + " · " + title, readers.LABELS[event["source"]] + f" · {start:%m-%d %H:%M}–{end:%H:%M}"]
        if people:
            lines.append("参会人：" + "、".join(people[:8]))
        if phase == "会前准备":
            lines.extend(memories.source_lines(root, title, people))
        else:
            lines.append("如有需要跟进的约定，请核对会议纪要。")
        key = f"context:{event['event_id']}:{start.isoformat()}:{phase}"
        inbox.add(root, key, "\n".join(lines))


def _manual(kind, body):
    if kind == tencent_exports.KIND:
        return tencent_records.credentials(body)
    if kind in domestic_crm.FIELDS:
        return domestic_crm.credentials(kind, body)
    if kind in notes_read.KINDS:
        return notes_read.credentials(kind, body)
    if kind == "obsidian":
        return {"folder": str(body.get("folder") or "").strip()}
    token = str(body.get("token") or "").strip()
    if kind not in {"notion_pages", "hubspot"} or not token:
        raise MatrixError("请填写此来源的只读访问令牌。")
    if kind == "hubspot":
        return {"access_token": token}
    pages = {}
    for choice in body.get("pages") or []:
        pid = str(choice.get("id") or "").replace("-", "")
        if not re.fullmatch("[a-fA-F0-9]{32}", pid) or choice.get("kind") not in {"person", "project"}:
            raise MatrixError("请填写所选 Notion 页面的 ID 并选择资料类型。")
        pages[pid.lower()] = {"id": pid.lower(), "kind": choice["kind"]}
    if not 1 <= len(pages) <= 100:
        raise MatrixError("请选择 1 至 100 个页面。")
    return {"access_token": token, "pages": list(pages.values())}


def choose_folder():
    if sys.platform == "darwin":
        command = ["osascript", "-e", 'POSIX path of (choose folder with prompt "选择读取资料的文件夹")']
    elif sys.platform == "win32":
        command = [
            "powershell.exe",
            "-NoProfile",
            "-STA",
            "-Command",
            "Add-Type -AssemblyName System.Windows.Forms; $d=New-Object Windows.Forms.FolderBrowserDialog;"
            "if($d.ShowDialog() -eq 'OK') {[Console]::OutputEncoding=[Text.Encoding]::UTF8;Write-Output $d.SelectedPath}",
        ]
    else:
        raise MatrixError("请填写本机笔记库的完整路径。")
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=180, check=False)
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        raise MatrixError("无法打开文件夹选择器，可填写完整路径。") from None


def action(root, body, port):
    root = Path(root)
    owner = account_gate.require(root)["user"]
    cfg = load(root / "config.yaml")
    op, kind = body.get("op"), body.get("kind")
    if op == "browse":
        tab = body.get("tab")
        if tab not in {"people", "matters"}:
            raise MatrixError("请选择资料类型。")
        return {"ok": True, **memories.source_page(root, owner, tab, max(0, int(body.get("offset") or 0)))}
    if kind not in readers.LABELS:
        raise MatrixError("不支持此来源。")
    if op in {"connect", "resume", "authorize", "folder", "notebooks"}:
        ok, code, why = membership.check_connect(root, cfg, kind)
        if not ok:
            return {"ok": False, "code": code, "reply": why, "upgrade": not membership.windows()}
    if op == "authorize":
        revision = _entries(root, owner).get(kind, {}).get("revision", "")
        url = auth.start(root, owner, cfg, kind, body.get("dc", "us"), port, revision)
        webbrowser.open(url)
        return {"ok": True, "url": url}
    if op == "folder" and kind in {"obsidian", tencent_exports.KIND}:
        return {"ok": True, "folder": choose_folder()}
    if op == "notebooks" and kind == "siyuan":
        return {"ok": True, "notebooks": notes_read.notebooks(str(body.get("token") or ""))}
    if op == "connect":
        creds = _manual(kind, body)
        revision = _entries(root, owner).get(kind, {}).get("revision", "")
        return {"ok": True, "count": _connect(root, owner, cfg, kind, creds, revision)}
    if op == "sync":
        return {"ok": True, "count": sync(root, cfg, owner, kind, force=True)}
    if op not in {"pause", "resume", "forget"}:
        raise MatrixError("未知来源操作。")

    def change(old):
        if not old:
            raise MatrixError("尚未连接此来源。")
        if op == "forget":
            memories.replace_source(root, owner, kind, [])
            return None
        if op == "resume":
            _allowed(root, owner, cfg, kind, adding=True)
        return dict(old, enabled=op == "resume", next=0, revision=secrets.token_hex(12))

    _change(root, owner, kind, change)
    return {"ok": True}


def callback(root, path):
    cfg = load(Path(root) / "config.yaml")
    owner = account_gate.require(root)["user"]
    query = parse_qs(urlsplit(path).query)
    kind, creds, revision = auth.finish(root, owner, cfg, query.get("state", [""])[0], query.get("code", [""])[0])
    count = _connect(root, owner, cfg, kind, creds, revision)
    return f"{readers.LABELS[kind]} 已连接，读到 {count} 条资料。可返回超级清单。"

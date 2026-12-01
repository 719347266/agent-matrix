"""远程 MCP 的只读工具：外部 AI（ChatGPT、Claude、豆包等）经超级清单服务器转发来查本人的事项、联系人和会议。

只读，不写任何东西；只给本人的数据，不带提示词、本机文件路径和内部实现。工具名和参数与 cloud/superlist_cloud/mcp_server.py
的工具清单一一对应。每次结果都控制在服务器允许的大小以内。
"""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re

from . import contacts, itemstore, keydates, organization, projects, reminders, snapshot, thread
from .timeutil import TZ

RESULT_BYTES = 75000   # 服务器单帧上限 90000，留出 JSON 外壳的余量
OPEN = ["待确认", "未开始", "进行中", "卡住", "待验收"]
CLOSED = {"完成", "取消"}
CATEGORY = {"project": "项目工作", "daily": "日常工作", "client": "客户", "personal": "个人生活"}
LOCAL = re.compile(r"^(file:|/|~|[A-Za-z]:\\)")


class ToolError(Exception):
    """说给 AI 听的错误：参数不对、找不到。"""


# ---- 读事项 -------------------------------------------------------------------------------------------------

def _one(value):
    if isinstance(value, list):
        values = [_one(v) for v in value if v not in (None, "")]
        return values[0] if len(values) == 1 else (values or None)
    if isinstance(value, dict):
        return value.get("name") or value.get("text") or value.get("title") or value.get("link") or None
    return value


def _text(value, limit=600):
    value = _one(value)
    if value is None:
        return None
    if isinstance(value, list):
        value = "、".join(str(v) for v in value)
    value = re.sub(r"\s+", " ", str(value)).strip()
    if not value:
        return None
    return value if len(value) <= limit else value[:limit] + "…"


def _link(value):
    value = _text(value, 400)
    return None if not value or LOCAL.match(value) or not value.startswith(("http://", "https://")) else value


def _number(value):
    try:
        return int(float(str(_one(value))))
    except (TypeError, ValueError):
        return None


def _day(value):
    value = _text(value, 40)
    return value[:10] if value else None


def _rows(root):
    """本机事项全量（存本机时含负责人、客户等字段）；未导入时用最近一次读到的表。"""
    if snapshot._local_store(root) and itemstore.imported(root):
        return itemstore.rows(root)
    return snapshot._snapshot(root).get("rows") or []


def _items(root):
    rows = [r for r in _rows(root) if _number(r.get("编号"))]
    live = projects.all(root)
    names = {p["id"]: p["name"] for p in live}
    try:
        placed = projects.place(root, rows)
    except Exception:
        placed = {}
    records = organization.stored(root)
    chosen = projects.chosen(root)
    out = []
    for r in rows:
        rid = r.get("record_id")
        record = records.get(rid) or {}
        home = organization.resolve(r, record, chosen=chosen, projects=live, suggested=placed.get(rid))
        people = record.get("participants") if record.get("participants") is not None else organization.legacy_people(r)
        out.append({
            "rid": rid,
            "number": _number(r.get("编号")),
            "title": _text(r.get("标题"), 200) or "",
            "status": _text(r.get("状态"), 20) or "",
            "executor": _text(r.get("执行方"), 10),
            "category": CATEGORY.get(home.get("kind"), "日常工作"),
            "kind": home.get("kind") or "daily",
            "project": names.get(home.get("project_id")),
            "client": home.get("client"),
            "people": people or {},
            "due": _day(r.get("截止日")),
            "updated": (_text(r.get("更新时间"), 40) or "")[:16].replace("T", " ") or None,
            "source": _text(r.get("来源"), 20),
            "row": r,
        })
    return out


def _names(item):
    p = item.get("people") or {}
    return [x for x in [p.get("initiator"), p.get("executor"), p.get("feedback"), *(p.get("related") or []), item.get("client")] if x]


def _brief(item):
    out = {k: item[k] for k in ("number", "title", "status", "executor", "category", "project", "client", "due", "updated", "source")
           if item.get(k) not in (None, "")}
    people = _names(item)
    if people:
        out["people"] = people[:8]
    return out


def _matches(item, word):
    word = word.lower()
    row = item["row"]
    hay = " ".join(str(x or "") for x in (item["title"], _text(row.get("下一步动作")), _text(row.get("原话引用")),
                                          _text(row.get("进度")), item.get("project"), item.get("client"), *_names(item)))
    return word in hay.lower()


def _about(item, name):
    if name in _names(item):
        return True
    row = item["row"]
    words = f"{item['title']} {_text(row.get('下一步动作')) or ''} {_text(row.get('原话引用')) or ''}"
    return len(name) >= 2 and name in words


# ---- 工具 -------------------------------------------------------------------------------------------------

def _int(args, key, default, low, high):
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise ToolError(f"{key} 需要是整数")
    return max(low, min(high, value))


def _str(args, key, limit=100):
    value = args.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ToolError(f"{key} 需要是文字")
    return " ".join(value.split())[:limit]


def search_items(root, args):
    keyword, project, person = _str(args, "keyword"), _str(args, "project", 80), _str(args, "person", 80)
    statuses = args.get("status") or []
    if not isinstance(statuses, list) or not all(isinstance(s, str) for s in statuses):
        raise ToolError("status 需要是状态列表")
    category = _str(args, "category", 20)
    if category and category not in CATEGORY:
        raise ToolError("category 只能是 project、daily、client、personal")
    limit = _int(args, "limit", 20, 1, 50)
    include_closed = bool(args.get("include_closed"))
    found = []
    for item in _items(root):
        if statuses:
            if item["status"] not in statuses:
                continue
        elif not include_closed and item["status"] in CLOSED:
            continue
        if category and item["kind"] != category:
            continue
        if project and project.lower() not in (item.get("project") or "").lower():
            continue
        if person and not _about(item, person):
            continue
        if keyword and not _matches(item, keyword):
            continue
        found.append(item)
    found.sort(key=lambda i: i.get("updated") or "", reverse=True)
    return {"total": len(found), "items": [_brief(i) for i in found[:limit]],
            "note": None if len(found) <= limit else f"只列出最近更新的 {limit} 件，可加关键词或条件缩小范围"}


def _conversation(root, rid, limit):
    """这件事的对话：执行记录（不含逐步进度）加本人和小清在这件事上的聊天，按时间排。"""
    said = []
    history = (thread.history(root, [rid]).get(rid) or {})
    who = {"me": "本人", "ai": "执行 AI", "system": "系统", "jira": "Jira"}
    for m in history.get("messages") or []:
        if m.get("kind") == "step" or not str(m.get("text") or "").strip():
            continue
        prefix = "等本人答复：" if m.get("kind") == "ask" else ""
        said.append({"at": (m.get("iso_at") or "")[:16].replace("T", " "), "from": who.get(m.get("from"), m.get("from")),
                     "text": prefix + _text(m.get("text"), 800)})
    for m in _item_chat(root, rid):
        text = _text(m.get("text"), 800)
        if text:
            said.append({"at": str(m.get("at") or "")[:16].replace("T", " "), "from": "本人" if m.get("from") == "me" else "小清",
                         "text": text})
    said.sort(key=lambda m: m["at"])
    deliveries = [{"version": d.get("v"), "at": d.get("at"), "summary": _text(d.get("summary"), 800)}
                  for d in history.get("deliverables") or [] if d.get("summary")]
    return said[-limit:] if limit else [], deliveries[-5:]


def _item_chat(root, rid):
    """本人和小清在这件事详情页的聊天（只读文件，不创建对话）。"""
    base = Path(root) / "state" / "xiaobo"
    try:
        index = json.loads((base / "对话列表.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cid = next((c.get("id") for c in index.get("list") or [] if c.get("item") == rid), None)
    if not cid or not re.fullmatch(r"[0-9a-f]{12}", str(cid)):
        return []
    try:
        lines = (base / "对话" / f"{cid}.jsonl").read_text(encoding="utf-8").splitlines()[-80:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("from") in {"me", "xiaobo"} and message.get("kind") not in {"reminder"}:
            out.append(message)
    return out


def get_item(root, args):
    number = args.get("number")
    if isinstance(number, bool) or not isinstance(number, int):
        raise ToolError("number 需要是事项编号（整数）")
    item = next((i for i in _items(root) if i["number"] == number), None)
    if not item:
        raise ToolError(f"没有编号 {number} 的事项")
    row = item["row"]
    detail = _brief(item)
    for key, field, limit in (("progress", "进度", 300), ("blocker", "卡点", 300), ("done_when", "完成标准", 600),
                              ("next_step", "下一步动作", 400), ("quote", "原话引用", 800), ("notes", "补充材料", 1500),
                              ("result_summary", "预做结果摘要", 1500), ("rejected_because", "退回意见", 600)):
        value = _text(row.get(field), limit)
        if value:
            detail[key] = value
    source_link = _link(row.get("来源链接"))
    if source_link:
        detail["source_link"] = source_link
    created = _text(row.get("创建时间"), 40)
    if created:
        detail["created"] = created[:16].replace("T", " ")
    finished = _text(row.get("完成时间"), 40)
    if finished:
        detail["finished"] = finished[:16].replace("T", " ")
    messages, deliveries = _conversation(root, item["rid"], _int(args, "messages", 15, 0, 40))
    if deliveries:
        detail["deliveries"] = deliveries
    detail["conversation"] = messages
    return detail


def list_projects(root, args):
    counts = {}
    for item in _items(root):
        if item["status"] not in CLOSED and item.get("project"):
            counts[item["project"]] = counts.get(item["project"], 0) + 1
    return {"projects": [{"name": p["name"], "open_items": counts.get(p["name"], 0)} for p in projects.all(root)]}


def _people(root):
    try:
        return contacts.directory(root, contacts.self_names(root))
    except Exception:
        return []


def search_contacts(root, args):
    keyword, kind = _str(args, "keyword", 80), _str(args, "kind", 10)
    limit = _int(args, "limit", 20, 1, 50)
    out = []
    for p in _people(root):
        if kind and p.get("kind") != kind:
            continue
        note = contacts.note(root, p["name"])
        hay = " ".join([p["name"], *(p.get("aliases") or []), note])
        if keyword and keyword.lower() not in hay.lower():
            continue
        entry = {"name": p["name"], "kind": p.get("kind"), "last_contact": _text(p.get("last"), 20)}
        if p.get("aliases"):
            entry["aliases"] = p["aliases"][:5]
        if note:
            entry["note"] = _text(note, 300)
        out.append(entry)
    return {"total": len(out), "contacts": out[:limit]}


def get_contact(root, args):
    name = _str(args, "name", 80)
    if not name:
        raise ToolError("需要联系人名字")
    known = {p["name"]: p for p in _people(root)}
    person = known.get(name) or next((p for p in known.values() if name in (p.get("aliases") or [])), None)
    if not person:
        close = [n for n in known if name in n or n in name][:5]
        raise ToolError(f"没有找到「{name}」" + (f"，是不是：{'、'.join(close)}" if close else ""))
    name = person["name"]
    out = {"name": name, "kind": person.get("kind"), "last_contact": _text(person.get("last"), 20)}
    if person.get("aliases"):
        out["aliases"] = person["aliases"][:5]
    understood = contacts.strip_live(contacts.understanding(root, name))
    if understood:
        out["background"] = understood[:4000]
    note = contacts.note(root, name)
    if note:
        out["owner_note"] = _text(note, 1500)
    today = datetime.now(TZ).date()
    dates = []
    for e in keydates.of(root, name):
        day = keydates.next_day(e, today)
        dates.append({"what": e.get("what"), "date": e.get("date"), "next": day.isoformat() if day else None})
    if dates:
        out["key_dates"] = dates[:10]
    items = [i for i in _items(root) if i["status"] not in CLOSED and _about(i, name)]
    items.sort(key=lambda i: i.get("updated") or "", reverse=True)
    out["open_items"] = [_brief(i) for i in items[:15]]
    meetings = [m for m in contacts.meetings(root) if name in (m.get("people") or [])]
    out["recent_meetings"] = [{"topic": m["topic"], "at": m["at"]} for m in meetings[:8]]
    return out


def _review(root, mid):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", str(mid)):
        return {}
    try:
        return json.loads((Path(root) / "state/meeting-transcripts" / str(mid) / "review.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def recent_meetings(root, args):
    days, limit, keyword = _int(args, "days", 14, 1, 90), _int(args, "limit", 10, 1, 20), _str(args, "keyword", 80)
    since = (datetime.now(TZ) - timedelta(days=days)).strftime("%Y-%m-%d")
    out = []
    for m in contacts.meetings(root):
        if (m.get("at") or "") and m["at"][:10] < since:
            continue
        if keyword and keyword.lower() not in (m["topic"] + " " + " ".join(m.get("people") or [])).lower():
            continue
        review = _review(root, m["id"])
        entry = {"topic": m["topic"], "at": m["at"], "people": (m.get("people") or [])[:15]}
        link = _link(m.get("url"))
        if link:
            entry["link"] = link
        decisions = [_text(d.get("text"), 300) for d in review.get("decisions") or [] if isinstance(d, dict)]
        if decisions:
            entry["decisions"] = decisions[:10]
        actions = []
        for a in review.get("actions") or []:
            if not isinstance(a, dict) or a.get("same_as") is not None:
                continue
            action = {"title": _text(a.get("title"), 120)}
            if a.get("owner_name"):
                action["owner"] = _text(a.get("owner_name"), 40)
            if a.get("due_date"):
                action["due"] = _text(a.get("due_date"), 20)
            actions.append(action)
        if actions:
            entry["actions"] = actions[:15]
        questions = [_text(q.get("text"), 200) for q in review.get("open_questions") or [] if isinstance(q, dict)]
        if questions:
            entry["open_questions"] = questions[:8]
        out.append(entry)
        if len(out) >= limit:
            break
    return {"meetings": out}


def upcoming(root, args):
    days = _int(args, "days", 7, 1, 30)
    today = datetime.now(TZ).date()
    last = today + timedelta(days=days)
    overdue, soon, waiting_me = [], [], []
    for item in _items(root):
        if item["status"] in CLOSED:
            continue
        due = item.get("due")
        try:
            day = date.fromisoformat(due) if due else None
        except ValueError:
            day = None
        if day and day < today:
            overdue.append(item)
        elif day and day <= last:
            soon.append(item)
        elif item["status"] in {"待确认", "待验收"}:
            waiting_me.append(item)
    overdue.sort(key=lambda i: i["due"])
    soon.sort(key=lambda i: i["due"])
    waits = []
    try:
        for r in reminders.listing(root):
            entry = {"waiting_for": _text(r.get("wait_for"), 200), "then": _text(r.get("then_do"), 200)}
            if r.get("person"):
                entry["person"] = _text(r.get("person"), 40)
            if r.get("due"):
                entry["due"] = _text(r.get("due"), 20)
            if r.get("n"):
                entry["item_number"] = r.get("n")
            waits.append(entry)
    except Exception:
        pass
    return {"today": today.isoformat(),
            "overdue": [_brief(i) for i in overdue[:20]],
            "due_soon": [_brief(i) for i in soon[:30]],
            "waiting_for_owner": [_brief(i) for i in waiting_me[:15]],
            "waiting_for_others": waits[:20]}


TOOLS = {"search_items": search_items, "get_item": get_item, "list_projects": list_projects,
         "search_contacts": search_contacts, "get_contact": get_contact, "recent_meetings": recent_meetings,
         "upcoming": upcoming}


def _fit(data):
    """把结果压到服务器允许的大小：先缩短长列表，再整体截断。"""
    def size(value):
        return len(json.dumps(value, ensure_ascii=False).encode())
    if size(data) <= RESULT_BYTES:
        return data
    data = dict(data)
    for _ in range(8):
        longest = max((k for k, v in data.items() if isinstance(v, list) and v), key=lambda k: size(data[k]), default=None)
        if not longest:
            break
        data[longest] = data[longest][: max(1, len(data[longest]) // 2)]
        data["note"] = "结果较多，已截短；可加条件缩小范围"
        if size(data) <= RESULT_BYTES:
            return data
    text = json.dumps(data, ensure_ascii=False)
    while len(text.encode()) > RESULT_BYTES - 200:
        text = text[: int(len(text) * 0.8)]
    return {"truncated": True, "partial": text}


def run(root, name, args):
    """执行一个只读工具。返回 (成功, 内容或说给 AI 的错误)。"""
    fn = TOOLS.get(name)
    if not fn:
        return False, "这台电脑上的超级清单版本较旧，还不支持这个查询，请更新超级清单。"
    if not isinstance(args, dict):
        return False, "参数格式不正确"
    try:
        return True, _fit(fn(Path(root), args))
    except ToolError as exc:
        return False, str(exc)
    except Exception:
        return False, "电脑端读取数据时出错了，请稍后再试。"

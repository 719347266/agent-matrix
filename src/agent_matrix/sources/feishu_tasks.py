"""Feishu tasks assigned to the owner → the task table. Pure code, no model.

- New open task assigned to the owner → one row (executor 我, source 飞书任务, link back).
- First run imports only tasks created in the last 14 days; later every new one comes in.
- Owner ticks it done in Feishu → the row becomes 完成 (that is the owner's own action).
- Nothing is ever written back to Feishu tasks.
"""
from datetime import datetime, timedelta

from .. import activity
from ..brief_migration import number, single
from ..models import MatrixError, intake

FIRST_IMPORT_DAYS = 14


def judged_by_ai(root):
    """Does the AI judge new items (开工 is not 我来分配)? Then a task taken in goes to it first."""
    from ..specs import style
    try:
        return style(root)["start"] != "none"
    except Exception as exc:
        activity.swallowed(root, "sources.feishu_tasks.judged_by_ai", exc)
        return False


def _list(client, *, complete, since):
    data = client._exec(["task", "+get-my-tasks", "--complete=" + ("true" if complete else "false"),
                         "--created_at", since.strftime("%Y-%m-%d"), "--page-all", "--as", "user", "--format", "json"])
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        raise MatrixError(f"飞书任务列表结构异常（{type(data).__name__}），本轮不同步。")
    for key in ("items", "tasks", "data"):   # the CLI's versions name the list differently
        if isinstance(data.get(key), list):
            return data[key]
        if isinstance(data.get(key), dict):
            return _items(data[key])
    if not any(isinstance(v, list) for v in data.values()):
        return []   # nothing at all: no tasks (an empty answer leaves the list out)
    raise MatrixError(f"飞书任务列表结构异常（{'、'.join(sorted(data))[:80]}），本轮不同步。")


def _items(inner):
    for key in ("items", "tasks"):
        if isinstance(inner.get(key), list):
            return inner[key]
    return []


def _assigned_to(task, owner):
    return bool(owner) and any(m.get("id") == owner and m.get("role") == "assignee" for m in task.get("members") or [])


def _due(task, tz):
    due = task.get("due") or {}
    stamp = due.get("timestamp") if isinstance(due, dict) else None
    if not stamp:
        return None
    return datetime.fromtimestamp(int(stamp) / 1000, tz).strftime("%Y-%m-%d 00:00")


def waiting(root, rows):
    """Items from assigned tasks (Feishu, Jira) still waiting for the owner's yes: [(number, record_id)]."""
    from ..thread import judgments
    judged = judgments(root)
    out = []
    for r in rows:
        rid = r.get("record_id")
        if (single(r.get("来源")) in ("飞书任务", "Jira") and single(r.get("状态")) == "待确认" and rid
                and (judged.get(rid) or {}).get("decision") == "ask" and not r.get("排除本人提醒")):
            try:
                out.append((number(r.get("编号")), rid))
            except (MatrixError, TypeError, ValueError):
                continue
    return out


def fields_for(task, config, tz):
    title = " ".join(str(task.get("summary") or "").split())[:60]
    fields = {"标题": title, "执行方": ["我"], "状态": ["未开始"], "进度": "0/1 未开始",
              "负责人": [{"id": config.owner_open_id}], "来源": ["飞书任务"], "类型": ["临时"],
              "关联任务链接": task.get("url")}
    description = task.get("description")
    if isinstance(description, str) and description.strip():
        fields["补充材料"] = "飞书任务说明：" + description.strip()
    due = _due(task, tz)
    if due:
        fields["截止日"] = due
    return fields


def sync(config, client, state, now, *, notify=True):
    from ..workflow import Gateway, ensure_options
    from ..itemstore import feishu_free
    if not state.get("v1:source-options") and not feishu_free(config):  # items kept here already carry every option
        ensure_options(client, state, "来源", ["飞书任务", "聊天"])
        state.set("v1:source-options", True)
    started = state.get("feishu-tasks:started")
    if not started:
        started = now.isoformat()
        state.set("feishu-tasks:started", started)
        first = True
    else:
        first = False
    since = now - timedelta(days=FIRST_IMPORT_DAYS)
    owner = config.owner_open_id
    open_tasks = [t for t in _list(client, complete=False, since=since)
                  if _assigned_to(t, owner) and str(t.get("summary") or "").strip()]
    done_tasks = {t["guid"]: t for t in _list(client, complete=True, since=since - timedelta(days=16))}
    gateway = Gateway(client, state)
    rows = {str(r.get("去重键") or ""): r for r in gateway.rows()}
    created, completed = [], []
    from ..merge import find_same, merge_into, task_guid
    all_rows = gateway.rows()
    linked = {task_guid(r.get("关联任务链接")) for r in all_rows if task_guid(r.get("关联任务链接"))}
    merged = []
    for task in open_tasks:
        key = "feishu-task:" + task["guid"]
        if key in rows:
            from .. import requesters
            requesters.remember(client.root, rows[key]["record_id"], requesters.task(task, owner))
            continue
        if task["guid"] in linked:
            continue
        target, _, _ = find_same(all_rows, task.get("summary"), task_link=task.get("url"))
        fields = fields_for(task, config, now.tzinfo)
        if target is not None:
            merge_into(gateway, target, title=task.get("summary"), source="飞书任务", task_link=task.get("url"),
                       background=fields.get("补充材料", ""), key="feishu-task-merge:" + task["guid"], now=now)
            merged.append(target.get("编号"))
            continue
        waits = intake(config, "tasks") == "accepted"
        # 等我点头: a task someone assigned waits for the owner's yes before it counts.
        # 分给我就接: it is the owner's at once; when the AI judges new items (开工 is not 我来分配) it comes in
        # unassigned, so the AI decides who does it and starts the way 开工 says.
        if waits or judged_by_ai(client.root):
            fields.update({"状态": ["待确认"], "进度": "0/1 待确认"})
        receipt = gateway.create(fields, key, "feishu-task")
        created.append(receipt["record_id_list"][0])
        from .. import requesters
        fact = requesters.task(task, owner)
        requesters.remember(client.root, created[-1], fact)
        if waits:
            from ..thread import judge
            judge(client.root, created[-1], "ask", "飞书任务已分配给你")
    # Completion follows the Feishu task, whether the item was created from it or merged with it.
    by_link = {}
    for r in all_rows:
        g = task_guid(r.get("关联任务链接")) or (str(r.get("去重键") or "").split(":", 1)[1] if str(r.get("去重键") or "").startswith("feishu-task:") else None)
        if g:
            by_link[g] = r
    for guid, row in by_link.items():
        task = done_tasks.get(guid)
        if task and single(row.get("状态")) not in {"完成", "取消"} and single(row.get("执行方")) == "我":
            gateway.update(row, {"状态": ["完成"], "进度": "完成", "完成时间": task.get("completed_at") or now.isoformat()},
                           f"feishu-task-done:{row['record_id']}", "feishu-task")
            completed.append(row["record_id"])
            try:
                from ..thread import closed
                closed(client.root, row["record_id"], "你", "在飞书任务里勾了完成")
            except Exception as exc:
                activity.swallowed(client.root, "sources.feishu_tasks.sync", exc)
    if merged:
        from .. import activity
        activity.log(client.root, "detect", "飞书任务：" + "、".join(f"#{n}" for n in merged) + " 是已有的事，已关联，不重复建")
    message_id = None
    if created and notify:
        numbers = {r["record_id"]: number(r["编号"]) for r in gateway.rows() if r["record_id"] in created}
        titles = {r["record_id"]: str(r.get("标题"))[:14] for r in gateway.rows() if r["record_id"] in created}
        listed = " / ".join(f"#{numbers[x]} {titles[x]}" for x in created[:4]) + (f" 等 {len(created)} 件" if len(created) > 4 else "")
        head = "飞书任务 · 首次导入近两周的 " if first else "飞书任务 · 新增 "
        text = f"{head}{len(created)} 件：{listed}\n不是你的回「编号 给某人」，不做回「编号 不做」"
        from ..delivery import send_once
        from hashlib import sha256
        key = "feishu-tasks-new:" + sha256(",".join(sorted(created)).encode()).hexdigest()[:24]
        message_id = send_once(state, key, lambda: client.send_self(text, key.replace(":", "-"))).get("message_id")
    if created or completed:
        from .. import activity
        activity.log(client.root, "detect", "飞书任务：" + "，".join(x for x in [f"新增 {len(created)} 件" if created else "",
                                                                            f"你勾完成 {len(completed)} 件" if completed else ""] if x))
    state.set("feishu-tasks:last-sync", now.isoformat())
    return {"created": len(created), "completed": len(completed), "message_id": message_id}

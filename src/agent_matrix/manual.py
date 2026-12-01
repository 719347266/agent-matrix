"""An item the owner adds by hand in 小清: no meeting, chat or task tool behind it.

Works the same whether items are kept in the Feishu table, in Notion or only on this computer.
"""
from datetime import datetime
import re
from uuid import uuid4

from .config import load
from .feishu import Feishu
from .itemstore import enabled
from .models import MatrixError
from .snapshot import save_snapshot
from .state import State, exclusive_lock
from .timeutil import TZ, parse_date
from .workflow import Gateway


def add(root, title, who="我", due="", note="", *, request_id=None):
    """Create the item and return its number. who: "我" (the owner does it) or "AI" (the AI starts on it)."""
    title = " ".join(str(title or "").split())[:60]
    note = str(note or "").strip()[:1000]
    if not title:
        raise MatrixError("写一下这件事是什么。")
    if who not in ("我", "AI"):
        raise MatrixError("谁来做：选「我」或「AI」。")
    now = datetime.now(TZ)
    fields = {"标题": title, "类型": ["临时"], "执行方": [who], "状态": ["未开始"], "进度": "0/1 未开始", "下一步动作": note or title}
    due = str(due or "").strip()
    if due:
        day = parse_date(due, now.date())
        if not day:
            raise MatrixError("日期没看懂。可以写：明天、周五、11-25。")
        fields["截止日"] = fields["首次截止日"] = day.strftime("%Y-%m-%d 00:00")
    config = load(root / "config.yaml")
    if config.owner_open_id:
        fields["负责人"] = [{"id": config.owner_open_id}]
    client = Feishu(config, root)
    if request_id is not None and (not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,80}", request_id)):
        raise MatrixError("新建请求编号无效，请重新打开新建窗口。")
    key = "manual:" + (request_id or uuid4().hex)
    inputs = {"title": title, "who": who, "due": due, "note": note}
    local = enabled(config)
    with exclusive_lock(root / "state", wait=2 if local else 30):
        state = State(root / "state/state.db")
        try:
            if not local:  # items live in the Feishu table itself: it must be reachable
                client.verify_owner(client.auth())
            gateway = Gateway(client, state, on_rows=None if local else lambda rows: save_snapshot(root, rows))
            if request_id is not None:
                previous = state.get(key + ":inputs")
                if previous is not None and previous != inputs:
                    raise MatrixError("该次创建请求的内容已经变化，请重新打开新建窗口。")
                if previous is None:
                    state.set(key + ":inputs", inputs)
            operation = state.operation(key)
            if operation and operation["status"] == "done":
                receipt = operation["receipt"]
            else:
                frozen = state.get(key + ":intent") or {}
                receipt = gateway.create(frozen.get("fields", fields), key, "manual")
            record_id = receipt["record_id_list"][0]
            row = receipt["readback"]
        finally:
            state.close()
    if who == "AI" and not (operation and operation["status"] == "done"):
        from .workenv import kick
        try:
            kick(root, config, force=True)
        except OSError as exc:
            from . import activity
            activity.swallowed(root, "manual.wake", exc)
            return {"n": int(row["编号"]), "record_id": record_id, "wake_pending": True}
    return {"n": int(str(row.get("编号") or 0) or 0), "record_id": record_id}

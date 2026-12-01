"""Grounded proposals remain outside the item store until the owner accepts them."""
from contextlib import closing
from hashlib import sha256
import json
import re

from . import db as database
from .models import MatrixError


def offer(state, source_key, fields, source, *, request=None):
    identifier = sha256(source_key.encode()).hexdigest()
    payload = json.dumps({**fields, "_request": request} if request else fields, ensure_ascii=False)
    state.db.execute("INSERT OR IGNORE INTO intake_suggestions(id,source_key,fields,source) VALUES(?,?,?,?)",
                     (identifier, source_key, payload, source))
    state.db.commit()
    return identifier


def decision(state, source_key):
    ident = sha256(source_key.encode()).hexdigest()
    row = state.db.execute("SELECT status FROM intake_suggestions WHERE id=?", (ident,)).fetchone()
    return row[0] if row else None


def pending(root):
    with closing(database.open(root, "state")) as db:
        result = []
        for ident, payload, source in db.execute("SELECT id,fields,source FROM intake_suggestions WHERE status='pending' ORDER BY rowid DESC"):
            fields = json.loads(payload)
            result.append({"id": ident, "title": fields["标题"], "quote": fields.get("原话引用"), "source": source})
        return result


def decide(root, ident, action):
    from .bitable import require_owned
    from .itemstore import enabled
    from .config import load
    from .feishu import Feishu
    from .state import State, exclusive_lock
    from .workflow import Gateway
    from .snapshot import save_snapshot
    if not isinstance(ident, str) or not re.fullmatch("[a-f0-9]{64}", ident) or action not in ("accept", "dismiss"):
        raise MatrixError("请选择有效的建议")
    with exclusive_lock(root / "state", wait=2), closing(State(root / "state/state.db")) as state:
        row = state.db.execute("SELECT source_key,fields,status FROM intake_suggestions WHERE id=?", (ident,)).fetchone()
        if not row:
            raise MatrixError("找不到这条建议，请刷新")
        key, payload, status = row
        if status == action:
            return
        if status != "pending":
            raise MatrixError("这条建议已经处理，请刷新")
        if action == "accept":
            config = load(root / "config.yaml")
            client = Feishu(config, root)
            client.verify_owner(client.auth())
            require_owned(config, state)
            gateway = Gateway(client, state, on_rows=None if enabled(config) else lambda rows: save_snapshot(root, rows))
            fields = json.loads(payload)
            request = fields.pop("_request", None)
            operation = state.operation(key) or {}
            if operation.get("status") != "done":
                if config.owner_open_id:
                    fields["负责人"] = [{"id": config.owner_open_id}]
                fields.update({"执行方": ["我"], "排除本人提醒": False, "状态": ["未开始"], "进度": "0/1 未开始"})
                receipt = gateway.create(fields, key, "owner-confirmed")
            else:
                receipt = operation["receipt"]
            if request:
                from . import requesters
                requesters.remember(root, receipt["record_id_list"][0], request)
        elif state.operation(key):
            raise MatrixError("这条建议已有收进记录，请先核对事项")
        state.db.execute("UPDATE intake_suggestions SET status=? WHERE id=?", (action, ident))
        state.db.commit()

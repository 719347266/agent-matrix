import hashlib
import json
from datetime import UTC
from fastapi import HTTPException
from sqlalchemy import select


def fail(status, code, message, **extra):
    raise HTTPException(status, {"code": code, "message": message, **extra})


def iso(value):
    return value.replace(tzinfo=UTC).isoformat() if value else None


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def digest(value):
    return hashlib.sha256(
        value.encode() if isinstance(value, str) else value
    ).hexdigest()


def owned(db, model, object_id, user_id):
    obj = db.scalar(
        select(model).where(model.id == object_id, model.user_id == user_id)
    )
    if obj is None:
        fail(404, "NOT_FOUND", "没有找到这条数据，请刷新后重试")
    return obj

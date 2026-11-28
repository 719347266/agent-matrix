import hmac
import secrets
from datetime import timedelta
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from .db import get_db
from .models import Command, Device, Record, now
from .security import bound, writable
from .schemas import CommandCreate, CommandReport
from .quota import mobile_permission, device_writable, feature_permission
from .common import fail, owned, iso, digest

router = APIRouter(prefix="/v1/commands", tags=["电脑指令"])


def command_view(cmd):
    return {
        "id": cmd.id,
        "request_id": cmd.request_id,
        "target_device_id": cmd.target_device_id,
        "action": cmd.action,
        "payload": cmd.payload,
        "status": cmd.status,
        "progress": cmd.progress,
        "result": cmd.result,
        "created_at": iso(cmd.created_at),
        "expires_at": iso(cmd.expires_at),
        "lease_until": iso(cmd.lease_until),
    }


def expire(cmd):
    if cmd.status in {"queued", "running"} and cmd.expires_at <= now():
        cmd.status, cmd.lease_hash = "expired", None


@router.post("")
def enqueue(body: CommandCreate, auth=Depends(writable), db=Depends(get_db)):
    feature_permission(auth.plan, "commands")
    mobile_permission(auth.device, auth.plan, "command")
    if auth.device.kind != "mobile":
        fail(403, "MOBILE_REQUIRED", "请在手机上发起这类电脑指令")
    target = owned(db, Device, body.target_device_id, auth.user.id)
    if target.kind != "desktop" or target.revoked_at:
        fail(409, "DESKTOP_UNAVAILABLE", "目标电脑未登记或已下线，请选择有效的电脑")
    device_writable(db, auth.user, target, auth.plan)
    existing = db.scalar(
        select(Command).where(
            Command.user_id == auth.user.id, Command.request_id == body.request_id
        )
    )
    if existing:
        if (
            existing.target_device_id != body.target_device_id
            or existing.action != body.action
            or existing.payload != body.payload.model_dump()
        ):
            fail(409, "REQUEST_REUSED", "指令编号已用于另一条指令，请生成新的编号")
        expire(existing)
        return command_view(existing)
    if body.payload.item_id and not db.get(
        Record, (auth.user.id, body.payload.item_id)
    ):
        fail(404, "NOT_FOUND", "关联事项不存在，请先同步事项")
    count = db.scalar(
        select(func.count()).select_from(Command).where(Command.user_id == auth.user.id)
    )
    if count >= 10000:
        fail(
            429,
            "QUEUE_LIMIT",
            "指令记录数量过多，请稍后再试或联系管理员清理已结束的记录",
        )
    cmd = Command(
        user_id=auth.user.id,
        origin_device_id=auth.device.id,
        target_device_id=target.id,
        request_id=body.request_id,
        action=body.action,
        payload=body.payload.model_dump(),
        expires_at=now() + timedelta(seconds=body.expires_in_seconds),
    )
    db.add(cmd)
    db.flush()
    return command_view(cmd)


@router.post("/claim")
def claim(auth=Depends(writable), db=Depends(get_db)):
    if auth.device.kind != "desktop":
        fail(403, "DESKTOP_REQUIRED", "只有目标电脑可以领取指令")
    commands = list(
        db.scalars(
            select(Command)
            .where(
                Command.user_id == auth.user.id,
                Command.target_device_id == auth.device.id,
                Command.status.in_(["queued", "running"]),
            )
            .order_by(Command.created_at)
        )
    )
    for cmd in commands:
        expire(cmd)
        if cmd.status == "expired" or (
            cmd.status == "running" and cmd.lease_until and cmd.lease_until > now()
        ):
            continue
        secret = secrets.token_urlsafe(32)
        cmd.lease_hash, cmd.lease_until = (
            digest(secret),
            min(now() + timedelta(minutes=5), cmd.expires_at),
        )
        cmd.status = "running"
        return {"command": command_view(cmd), "lease_token": secret}
    return {"command": None}


@router.get("")
def list_commands(
    after_id: str = Query(default="", max_length=36),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(bound),
    db=Depends(get_db),
):
    commands = list(
        db.scalars(
            select(Command)
            .where(Command.user_id == auth.user.id, Command.id > after_id)
            .order_by(Command.id)
            .limit(limit + 1)
        )
    )
    for cmd in commands:
        expire(cmd)
    return {
        "commands": [command_view(c) for c in commands[:limit]],
        "has_more": len(commands) > limit,
        "next_after_id": commands[min(limit, len(commands)) - 1].id
        if commands
        else after_id,
    }


@router.get("/{command_id}")
def read_command(command_id: str, auth=Depends(bound), db=Depends(get_db)):
    cmd = owned(db, Command, command_id, auth.user.id)
    expire(cmd)
    return command_view(cmd)


@router.post("/{command_id}/report")
def report(
    command_id: str, body: CommandReport, auth=Depends(writable), db=Depends(get_db)
):
    cmd = owned(db, Command, command_id, auth.user.id)
    if cmd.target_device_id != auth.device.id or auth.device.kind != "desktop":
        fail(403, "WRONG_DEVICE", "只有领取这条指令的目标电脑可以回报执行结果")
    expire(cmd)
    if (
        cmd.status != "running"
        or not cmd.lease_hash
        or not hmac.compare_digest(cmd.lease_hash, digest(body.lease_token))
        or cmd.lease_until <= now()
    ):
        # 让已过期状态持久化，避免失败请求回滚。
        db.commit()
        fail(
            409,
            "LEASE_INVALID",
            "指令已取消、过期或被重新领取，请停止执行并刷新指令状态",
        )
    cmd.status, cmd.progress, cmd.result = (
        body.status,
        max(cmd.progress, body.progress),
        body.result,
    )
    cmd.lease_until = min(now() + timedelta(minutes=5), cmd.expires_at)
    if cmd.status == "succeeded":
        cmd.progress = 100
    return command_view(cmd)


@router.post("/{command_id}/cancel")
def cancel(command_id: str, auth=Depends(writable), db=Depends(get_db)):
    cmd = owned(db, Command, command_id, auth.user.id)
    expire(cmd)
    if cmd.status in {"queued", "running"}:
        cmd.status, cmd.lease_hash = "cancelled", None
    return command_view(cmd)

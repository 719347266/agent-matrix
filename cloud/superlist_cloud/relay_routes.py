"""配对时只登记指纹；中转只处理有界的二进制信封。"""

import asyncio
import base64
import binascii
import hmac
import logging
import secrets
import time
from datetime import timedelta
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import Field, UUID4, ValidationError
from sqlalchemy import delete, func, select
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect
from .common import digest, fail, iso
from .db import get_db
from .models import Device, RelayEnvelope, RelayPair, RelayReceipt, now
from .quota import feature_permission, mobile_permission
from .schemas import Fingerprint, Strict
from .security import token_auth, writable, rate_limit

router = APIRouter(prefix="/v1/relay", tags=["设备加密中转"])
log = logging.getLogger("superlist.relay")
MAX_BYTES = 65536
WINDOW = 300
# 预留维护进程清理时间。到期时所有收取路径立即排除。
QUEUE_TTL = timedelta(hours=23, minutes=58)


class Offer(Strict):
    desktop_fp: Fingerprint


class Accept(Offer):
    offer_token: str = Field(min_length=32, max_length=128)
    mobile_fp: Fingerprint


class Confirm(Strict):
    mobile_fp: Fingerprint


class Envelope(Strict):
    pair_id: UUID4
    message_id: UUID4
    sent_at: int = Field(strict=True, ge=1)
    ciphertext: str = Field(min_length=40, max_length=4 * ((MAX_BYTES + 2) // 3))


def allowed(auth):
    feature_permission(auth.plan, "relay")
    mobile_permission(auth.device, auth.plan, "relay")


def pair_for(db, auth, pair_id, *, accepting=False):
    pair = db.get(RelayPair, str(pair_id))
    desktop = db.get(Device, pair.desktop_id) if pair else None
    if (
        not desktop
        or desktop.user_id != auth.user.id
        or desktop.revoked_at
        or (not accepting and auth.device.id not in {pair.desktop_id, pair.mobile_id})
    ):
        fail(404, "PAIR_UNKNOWN", "没有找到这台设备的配对，请重新扫码配对")
    return pair


def pending(pair):
    if not pair.expires_at or pair.expires_at <= now():
        fail(409, "PAIR_EXPIRED", "本次配对已结束，请重新生成配对二维码")


@router.post("/pairs")
def offer(body: Offer, auth=Depends(writable), db=Depends(get_db)):
    allowed(auth)
    if auth.device.kind != "desktop":
        fail(403, "DESKTOP_REQUIRED", "请在已登录的电脑生成配对二维码")
    token = secrets.token_urlsafe(32)
    pair = RelayPair(
        desktop_id=auth.device.id,
        desktop_fp=body.desktop_fp,
        offer_hash=digest(token),
        expires_at=now() + timedelta(minutes=3),
    )
    db.add(pair)
    db.flush()
    return {
        "pair_id": pair.id,
        "offer_token": token,
        "expires_at": iso(pair.expires_at),
    }


@router.post("/pairs/{pair_id}/accept")
def accept(pair_id: UUID, body: Accept, auth=Depends(writable), db=Depends(get_db)):
    allowed(auth)
    if auth.device.kind != "mobile":
        fail(403, "MOBILE_REQUIRED", "请用同一账号的手机扫描电脑二维码")
    pair = pair_for(db, auth, pair_id, accepting=True)
    pending(pair)
    if (
        not hmac.compare_digest(pair.offer_hash or "", digest(body.offer_token))
        or pair.desktop_fp != body.desktop_fp
    ):
        fail(403, "PAIR_PROOF_INVALID", "扫码凭证或电脑公钥指纹不匹配，请重新扫码")
    pair.mobile_id, pair.mobile_fp, pair.offer_hash = (
        auth.device.id,
        body.mobile_fp,
        None,
    )
    return {
        "pair_id": pair.id,
        "desktop_id": pair.desktop_id,
        "mobile_id": pair.mobile_id,
    }


@router.post("/pairs/{pair_id}/confirm")
def confirm(pair_id: UUID, body: Confirm, auth=Depends(writable), db=Depends(get_db)):
    allowed(auth)
    pair = pair_for(db, auth, pair_id)
    pending(pair)
    if (
        auth.device.id != pair.desktop_id
        or not pair.mobile_id
        or pair.mobile_fp != body.mobile_fp
    ):
        fail(
            403,
            "PAIR_PROOF_INVALID",
            "请在原电脑扫描手机出示的回执二维码，核对公钥指纹",
        )
    # 同一对设备重新扫码换钥时，旧配对和积压密文一并失效。
    db.execute(
        delete(RelayPair).where(
            RelayPair.desktop_id == pair.desktop_id,
            RelayPair.mobile_id == pair.mobile_id,
            RelayPair.id != pair.id,
            RelayPair.expires_at.is_(None),
        )
    )
    pair.expires_at = None
    return {
        "pair_id": pair.id,
        "desktop_id": pair.desktop_id,
        "mobile_id": pair.mobile_id,
    }


@router.delete("/pairs/{pair_id}")
def forget(pair_id: UUID, auth=Depends(writable), db=Depends(get_db)):
    db.delete(pair_for(db, auth, pair_id))
    return {"message": "已解除配对并清除待取密文"}


def enqueue(db, auth, body):
    allowed(auth)
    pair = pair_for(db, auth, body.pair_id)
    if pair.expires_at is not None:
        fail(409, "PAIR_PENDING", "请先在电脑完成扫码确认")
    if abs(int(time.time()) - body.sent_at) > WINDOW:
        fail(409, "RELAY_TIME", "消息时间超出允许范围，请校准设备时间后重新加密发送")
    try:
        blob = base64.b64decode(body.ciphertext, validate=True)
    except (binascii.Error, ValueError):
        blob = b""
    if not 29 <= len(blob) <= MAX_BYTES:
        fail(422, "RELAY_FORMAT", "请提交符合协议大小和编码要求的加密信封")
    key = dict(
        pair_id=pair.id, sender_id=auth.device.id, message_id=str(body.message_id)
    )
    if db.get(RelayReceipt, key):
        fail(409, "RELAY_REPLAY", "这个消息编号已接收，请勿重复提交")
    recipient = pair.mobile_id if auth.device.id == pair.desktop_id else pair.desktop_id
    current = now()
    # 用户行锁串行化收发、解除配对及踢设备，跨进程仍能守住队列上限。
    if (
        db.scalar(
            select(func.count())
            .select_from(RelayEnvelope)
            .where(
                RelayEnvelope.recipient_id == recipient,
                RelayEnvelope.expires_at > current,
            )
        )
        >= 128
    ):
        fail(429, "RELAY_FULL", "对方的待收队列已满，请稍后重试")
    rate_limit(db, "relay-send:" + auth.device.id, 720)
    expires = current + QUEUE_TTL
    db.add(
        RelayEnvelope(
            **key,
            recipient_id=recipient,
            ciphertext=blob,
            sent_at=body.sent_at,
            expires_at=expires,
        )
    )
    db.add(RelayReceipt(**key, expires_at=expires + timedelta(minutes=1)))
    db.commit()
    log.info("密文入队 bytes=%d time=%s", len(blob), iso(current))
    return {"message_id": key["message_id"], "expires_at": iso(expires)}


def take(db, auth):
    allowed(auth)
    rows = list(
        db.scalars(
            select(RelayEnvelope)
            .where(
                RelayEnvelope.recipient_id == auth.device.id,
                RelayEnvelope.expires_at > now(),
            )
            .order_by(RelayEnvelope.sent_at, RelayEnvelope.message_id)
            .limit(8)
        )
    )
    messages = []
    for row in rows:
        messages.append(
            {
                "pair_id": row.pair_id,
                "sender_id": row.sender_id,
                "recipient_id": row.recipient_id,
                "message_id": row.message_id,
                "sent_at": row.sent_at,
                "ciphertext": base64.b64encode(row.ciphertext).decode("ascii"),
            }
        )
        db.delete(row)
    # 提交后再写网络：取走即删，断线丢帧由端侧业务操作编号恢复。
    db.commit()
    return messages


@router.post("/send")
def send(body: Envelope, auth=Depends(writable), db=Depends(get_db)):
    return enqueue(db, auth, body)


@router.post("/take")
def receive(auth=Depends(writable), db=Depends(get_db)):
    return {"messages": take(db, auth)}


def socket_step(state, token, body=None, *, check_only=False):
    with state.sessions.begin() as db:
        auth = token_auth(db, state, token)
        if not auth.device:
            fail(403, "DEVICE_REQUIRED", "请先登记设备")
        writable(auth, db)
        allowed(auth)
        if check_only:
            return
        if body is not None:
            return {"accepted": enqueue(db, auth, body)}
        return {"messages": take(db, auth)}


@router.websocket("/ws")
async def socket(ws: WebSocket):
    auth_header = ws.headers.get("authorization", "").split()
    token = (
        auth_header[1]
        if len(auth_header) == 2 and auth_header[0].lower() == "bearer"
        else ""
    )
    try:
        if ws.query_params:
            await ws.close(code=1008, reason="请用请求头提交凭证")
            return
        await run_in_threadpool(socket_step, ws.app.state, token, check_only=True)
        await ws.accept()
        while True:
            result = await run_in_threadpool(socket_step, ws.app.state, token)
            if result["messages"]:
                await ws.send_json(result)
            try:
                frame = await asyncio.wait_for(ws.receive_text(), timeout=1)
            except TimeoutError:
                continue
            if not isinstance(frame, str):
                await ws.close(code=1007, reason="请发送文本格式的加密信封")
                return
            if len(frame) > 90000:
                await ws.close(code=1009, reason="加密信封过大")
                return
            message = Envelope.model_validate_json(frame)
            result = await run_in_threadpool(socket_step, ws.app.state, token, message)
            await ws.send_json(result)
    except HTTPException as error:
        if error.status_code in {401, 403}:
            await ws.close(code=1008, reason=error.detail["message"][:36])
        else:
            await ws.send_json({"error": error.detail})
            await ws.close(code=1008, reason="请检查中转请求后重连")
    except (ValidationError, KeyError):
        await ws.close(code=1007, reason="加密信封格式错误")
    except WebSocketDisconnect:
        pass

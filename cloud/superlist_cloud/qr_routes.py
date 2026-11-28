"""电脑发起、手机扫描、电脑确认、手机单次领取，双方凭证不能互换。"""

import secrets
import hmac
from datetime import timedelta
from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import select
from .db import get_db
from .models import QRLogin, Session, Device, User, now
from .schemas import Strict
from .security import writable, bound, rate_limit
from .quota import active_devices, membership
from .login_service import enabled, new_login
from .common import digest, fail, iso

router = APIRouter(tags=["电脑扫码登录手机"])


class QRScan(Strict):
    qr_token: str = Field(min_length=32, max_length=128)
    device_name: str = Field(min_length=1, max_length=80)


class QRConfirm(Strict):
    confirmation_code: str = Field(pattern=r"^\d{6}$")


class QRRedeem(Strict):
    scan_token: str = Field(min_length=32, max_length=128)


def status(row):
    return {
        "id": row.id,
        "status": row.status,
        "device_name": row.device_name,
        "confirmation_code": row.confirmation_code,
        "expires_at": iso(row.expires_at),
    }


def valid(row, db):
    if not row or row.expires_at <= now() or row.status in {"cancelled", "consumed"}:
        fail(409, "QR_EXPIRED", "扫码请求已过期、取消或使用，请让电脑重新生成二维码")
    session = db.get(Session, row.desktop_session_id)
    device = (
        db.get(Device, session.device_id) if session and session.device_id else None
    )
    user = db.get(User, row.user_id)
    if (
        not user
        or user.deletion_at
        or not session
        or session.revoked_at
        or session.expires_at <= now()
        or not device
        or device.revoked_at
    ):
        fail(
            401,
            "DESKTOP_SESSION_EXPIRED",
            "电脑登录已退出或失效，请在电脑重新登录并生成二维码",
        )


def owner(db, auth, qr_id):
    row = db.scalar(
        select(QRLogin)
        .where(QRLogin.id == qr_id, QRLogin.user_id == auth.user.id)
        .with_for_update()
    )
    if not row:
        fail(404, "NOT_FOUND", "没有找到本次扫码请求，请刷新电脑页面")
    if row.desktop_session_id != auth.session.id or auth.device.kind != "desktop":
        fail(403, "QR_WRONG_DESKTOP", "请在最初生成二维码的电脑登录会话中确认")
    return row


@router.post("/v1/auth/qr/create")
def create(request: Request, auth=Depends(writable), db=Depends(get_db)):
    settings = request.app.state.settings
    enabled(settings, "qr")
    if auth.device.kind != "desktop":
        fail(403, "DESKTOP_REQUIRED", "请在已登录电脑上生成手机登录二维码")
    rate_limit(db, "qr-create:" + auth.user.id, 30)
    secret = secrets.token_urlsafe(48)
    row = QRLogin(
        user_id=auth.user.id,
        desktop_session_id=auth.session.id,
        qr_hash=digest(secret),
        expires_at=now() + timedelta(seconds=settings.qr_seconds),
    )
    db.add(row)
    db.flush()
    # 二维码只包含不透明的令牌，不能直接兑换登录。App 必须核对其登录环境，不导航任意 URL。
    return {
        **status(row),
        "qr_payload": {
            "type": "superlist-mobile-login",
            "version": 1,
            "region": settings.region,
            "server": settings.public_url,
            "qr_token": secret,
        },
    }


@router.post("/v1/auth/qr/scan")
def scan(body: QRScan, request: Request, db=Depends(get_db)):
    enabled(request.app.state.settings, "qr")
    ip = request.client.host if request.client else "unknown"
    rate_limit(
        db, "qr-scan:" + digest(ip), request.app.state.settings.auth_ip_hour_limit
    )
    row = db.scalar(select(QRLogin).where(QRLogin.qr_hash == digest(body.qr_token)))
    if not row:
        fail(409, "QR_EXPIRED", "二维码不存在或已过期，请重新扫描电脑上的二维码")
    # 与电脑认证操作遵循一致锁顺序：用户 -> 二维码，防确认与扫码死锁。
    db.scalar(select(User).where(User.id == row.user_id).with_for_update())
    db.refresh(row, with_for_update=True)
    valid(row, db)
    if row.status != "pending":
        fail(
            409,
            "QR_ALREADY_SCANNED",
            "这个二维码已经被扫描，请核对电脑上的设备信息，或取消后重新生成",
        )
    token = secrets.token_urlsafe(48)
    row.scan_hash, row.device_name = digest(token), body.device_name
    row.confirmation_code, row.status = f"{secrets.randbelow(1000000):06d}", "scanned"
    return {
        "scan_token": token,
        "confirmation_code": row.confirmation_code,
        "expires_at": iso(row.expires_at),
        "message": "请核对手机与电脑显示的确认码，并在电脑上确认登录；不是本人操作请取消",
    }


@router.get("/v1/auth/qr/{qr_id}")
def get_status(qr_id: str, request: Request, auth=Depends(bound), db=Depends(get_db)):
    enabled(request.app.state.settings, "qr")
    row = owner(db, auth, qr_id)
    result = status(row)
    if row.expires_at <= now() and row.status != "consumed":
        result["status"] = "expired"
    return result


@router.post("/v1/auth/qr/{qr_id}/confirm")
def confirm(
    qr_id: str,
    body: QRConfirm,
    request: Request,
    auth=Depends(writable),
    db=Depends(get_db),
):
    enabled(request.app.state.settings, "qr")
    row = owner(db, auth, qr_id)
    valid(row, db)
    if row.status != "scanned" or not hmac.compare_digest(
        row.confirmation_code or "", body.confirmation_code
    ):
        fail(
            409,
            "QR_CONFIRMATION_MISMATCH",
            "扫码状态或确认码不匹配，请核对手机上的确认码，非本人操作请取消",
        )
    row.status = "confirmed"
    return status(row)


@router.post("/v1/auth/qr/{qr_id}/cancel")
def cancel(qr_id: str, request: Request, auth=Depends(bound), db=Depends(get_db)):
    enabled(request.app.state.settings, "qr")
    row = owner(db, auth, qr_id)
    if row.status == "consumed":
        fail(409, "QR_ALREADY_USED", "手机已领取登录，请到设备列表移除手机以撤销登录")
    row.status = "cancelled"
    return status(row)


@router.post("/v1/auth/qr/redeem")
def redeem(body: QRRedeem, request: Request, db=Depends(get_db)):
    settings = request.app.state.settings
    enabled(settings, "qr")
    row = db.scalar(select(QRLogin).where(QRLogin.scan_hash == digest(body.scan_token)))
    if not row:
        fail(401, "QR_SCAN_INVALID", "手机扫码凭证无效，请重新扫描电脑二维码")
    user = db.scalar(select(User).where(User.id == row.user_id).with_for_update())
    db.refresh(row, with_for_update=True)
    valid(row, db)
    if row.status != "confirmed":
        fail(409, "QR_WAITING_CONFIRMATION", "请先在电脑上确认此次手机登录")
    _, plan = membership(db, user, request.app.state.plans)
    limit = plan["mobile_devices"]
    if limit is not None and len(active_devices(db, user.id, "mobile")) >= limit:
        fail(409, "DEVICE_LIMIT", "手机数量达到额度，请先移除不用的手机，再重新扫码")
    device_token = secrets.token_urlsafe(48)
    device = Device(
        user_id=user.id,
        kind="mobile",
        name=row.device_name,
        binding_hash=digest(device_token),
        binding_expires_at=now() + timedelta(days=1),
    )
    db.add(device)
    db.flush()
    row.status = "consumed"
    return {**new_login(db, user, settings, device.id), "device_token": device_token}

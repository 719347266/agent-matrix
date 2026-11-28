from datetime import timedelta
import secrets
import hmac
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update, delete
from .db import get_db
from .models import Device, Session, PushToken, RelayPair, now
from .schemas import DeviceCreate, DeviceRename, DeviceBind
from .security import authenticate, bound
from .quota import active_devices, usage
from .common import fail, owned, iso, digest

router = APIRouter(prefix="/v1/devices", tags=["设备"])


def device_view(device, read_only=False):
    return {
        "id": device.id,
        "kind": device.kind,
        "name": device.name,
        "last_seen": iso(device.last_seen),
        "online": device.revoked_at is None
        and device.last_seen >= now() - timedelta(seconds=120),
        "revoked_at": iso(device.revoked_at),
        "read_only": read_only,
    }


@router.post("")
def register(
    body: DeviceCreate, request: Request, auth=Depends(authenticate), db=Depends(get_db)
):
    if auth.user.deletion_at:
        fail(403, "ACCOUNT_CLOSING", "请先撤销账号注销，再登记新设备")
    if auth.device:
        if auth.device.kind != body.kind:
            fail(409, "DEVICE_BOUND", "本次登录已绑定另一类设备，请重新登录后登记")
        return {"device": device_view(auth.device), **usage(db, auth.user, auth.plan)}
    limit = auth.plan[f"{body.kind}_devices"]
    if limit is not None and len(active_devices(db, auth.user.id, body.kind)) >= limit:
        fail(
            409,
            "DEVICE_LIMIT",
            "设备数量已达会员上限，请先移除不用的设备或调整会员档位",
        )
    device_token = secrets.token_urlsafe(48)
    device = Device(
        user_id=auth.user.id,
        kind=body.kind,
        name=body.name,
        binding_hash=digest(device_token),
        binding_expires_at=now()
        + timedelta(days=request.app.state.settings.device_proof_days),
    )
    db.add(device)
    db.flush()
    auth.session.device_id = device.id
    return {
        "device": device_view(device),
        "device_token": device_token,
        **usage(db, auth.user, auth.plan),
    }


@router.post("/{device_id}/bind")
def rebind(
    device_id: str,
    body: DeviceBind,
    request: Request,
    auth=Depends(authenticate),
    db=Depends(get_db),
):
    device = owned(db, Device, device_id, auth.user.id)
    if (
        device.revoked_at
        or not device.binding_expires_at
        or device.binding_expires_at <= now()
        or not hmac.compare_digest(device.binding_hash, digest(body.device_token))
    ):
        fail(
            403,
            "DEVICE_PROOF_INVALID",
            "设备恢复凭证无效或设备已被移除，请重新登记这台设备",
        )
    if auth.device and auth.device.id != device.id:
        fail(409, "DEVICE_BOUND", "本次登录已绑定其他设备，请重新登录后恢复原设备")
    auth.session.device_id = device.id
    device.last_seen = now()
    token = secrets.token_urlsafe(48)
    device.binding_hash = digest(token)
    device.binding_expires_at = now() + timedelta(
        days=request.app.state.settings.device_proof_days
    )
    return {
        "device_token": token,
        "device": device_view(device),
        **usage(db, auth.user, auth.plan),
    }


@router.post("/proof")
def rotate_proof(request: Request, auth=Depends(bound)):
    if auth.user.deletion_at:
        fail(403, "ACCOUNT_CLOSING", "请先撤销注销，再更新设备恢复凭证")
    token = secrets.token_urlsafe(48)
    auth.device.binding_hash = digest(token)
    auth.device.binding_expires_at = now() + timedelta(
        days=request.app.state.settings.device_proof_days
    )
    return {"device_token": token, "expires_at": iso(auth.device.binding_expires_at)}


@router.get("")
def devices(auth=Depends(authenticate), db=Depends(get_db)):
    writable_ids = {
        d.id
        for kind in ("desktop", "mobile")
        for d in active_devices(db, auth.user.id, kind)[: auth.plan[f"{kind}_devices"]]
    }
    return {
        "devices": [
            device_view(d, d.id not in writable_ids)
            for d in db.scalars(
                select(Device)
                .where(Device.user_id == auth.user.id)
                .order_by(Device.created_at)
            )
        ],
        **usage(db, auth.user, auth.plan),
    }


@router.patch("/{device_id}")
def rename(
    device_id: str, body: DeviceRename, auth=Depends(authenticate), db=Depends(get_db)
):
    device = owned(db, Device, device_id, auth.user.id)
    device.name = body.name
    return device_view(device)


@router.delete("/{device_id}")
def revoke(device_id: str, auth=Depends(authenticate), db=Depends(get_db)):
    device = owned(db, Device, device_id, auth.user.id)
    device.revoked_at = now()
    db.execute(
        update(Session)
        .where(Session.user_id == auth.user.id, Session.device_id == device.id)
        .values(revoked_at=now())
    )
    db.execute(
        delete(PushToken).where(
            PushToken.device_id == device.id, PushToken.user_id == auth.user.id
        )
    )
    db.execute(
        delete(RelayPair).where(
            (RelayPair.desktop_id == device.id) | (RelayPair.mobile_id == device.id)
        )
    )
    return {"message": "设备已下线，登录凭证及加密配对已撤销"}


@router.post("/heartbeat")
def heartbeat(auth=Depends(bound)):
    return device_view(auth.device)

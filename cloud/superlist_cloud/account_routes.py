from datetime import timedelta
from fastapi import APIRouter, Depends, Request
from .security import authenticate
from .db import get_db
from .apple_auth import revoke_for_deletion
from .models import now
from .schemas import Cancellation
from .common import iso

router = APIRouter(prefix="/v1/account", tags=["账号与注销"])


@router.get("")
def profile(auth=Depends(authenticate)):
    return {
        "id": auth.user.id,
        "identity": auth.user.identity,
        "channel": auth.user.channel,
        "created_at": iso(auth.user.created_at),
        "deletion_at": iso(auth.user.deletion_at),
    }


@router.post("/deletion")
def request_deletion(body: Cancellation, request: Request, auth=Depends(authenticate), db=Depends(get_db)):
    revocation = None
    if auth.user.deletion_at is None:
        revocation = revoke_for_deletion(request, db, auth.user.id)
        auth.user.deletion_at = now() + timedelta(
            days=request.app.state.settings.cancellation_days
        )
    return {
        "deletion_at": iso(auth.user.deletion_at),
        "apple_revocation": revocation,
        "manual_revoke_url": "https://account.apple.com/" if revocation == "manual" else None,
        "message": "注销已申请。冷静期内可撤销；到期后删除账号、登录身份、设备、权益和中转残留" + ("。Apple 授权未能自动撤销，请在 Apple 账户的『登录与安全 → 通过 Apple 登录』中停止使用本 App；这不影响账号注销" if revocation == "manual" else ""),
    }


@router.delete("/deletion")
def cancel_deletion(auth=Depends(authenticate)):
    auth.user.deletion_at = None
    return {"message": "已撤销注销，账号可继续使用"}

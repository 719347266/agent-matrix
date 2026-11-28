from datetime import timedelta
from fastapi import APIRouter, Depends, Request
from .security import authenticate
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
def request_deletion(body: Cancellation, request: Request, auth=Depends(authenticate)):
    if auth.user.deletion_at is None:
        auth.user.deletion_at = now() + timedelta(
            days=request.app.state.settings.cancellation_days
        )
    return {
        "deletion_at": iso(auth.user.deletion_at),
        "message": "注销已申请。冷静期内可撤销；到期后删除账号、登录身份、设备、权益和中转残留",
    }


@router.delete("/deletion")
def cancel_deletion(auth=Depends(authenticate)):
    auth.user.deletion_at = None
    return {"message": "已撤销注销，账号可继续使用"}

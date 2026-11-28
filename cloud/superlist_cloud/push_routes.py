from fastapi import APIRouter, Depends, Request
from .models import PushToken
from .db import get_db
from .security import writable, bound
from .quota import mobile_permission, feature_permission
from .schemas import PushRegistration
from .common import fail

router = APIRouter(prefix="/v1/push", tags=["手机推送"])


@router.put("/token")
def register(body: PushRegistration, auth=Depends(writable), db=Depends(get_db)):
    feature_permission(auth.plan, "push")
    if auth.device.kind != "mobile":
        fail(403, "MOBILE_REQUIRED", "请在手机上登记推送令牌")
    mobile_permission(auth.device, auth.plan, "push")
    registration = db.get(PushToken, auth.device.id)
    if not registration:
        registration = PushToken(device_id=auth.device.id, user_id=auth.user.id)
        db.add(registration)
    registration.provider, registration.token = body.provider, body.token
    return {"message": "手机推送令牌已登记", "provider": body.provider}


@router.delete("/token")
def unregister(auth=Depends(bound), db=Depends(get_db)):
    registration = db.get(PushToken, auth.device.id)
    if registration and registration.user_id == auth.user.id:
        db.delete(registration)
    return {"message": "这台手机的推送令牌已移除"}


@router.post("/test")
def send_test(request: Request, auth=Depends(writable), db=Depends(get_db)):
    feature_permission(auth.plan, "push")
    mobile_permission(auth.device, auth.plan, "push")
    registration = db.get(PushToken, auth.device.id)
    if not registration or registration.user_id != auth.user.id:
        fail(404, "PUSH_NOT_REGISTERED", "请先在这台手机上登记推送令牌")
    try:
        request.app.state.push_sender.send(
            registration.provider, registration.token, "test", {}
        )
    except Exception:
        fail(503, "PUSH_UNAVAILABLE", "推送服务暂不可用，请联系管理员配置推送服务")
    return {
        "message": "测试推送已交给发送适配器",
        "delivery_mode": request.app.state.settings.environment,
    }

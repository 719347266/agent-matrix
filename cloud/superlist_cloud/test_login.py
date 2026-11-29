"""只在本机测试环境生效的管理员测试账号。

打开方式：CLOUD_DEV_TEST_LOGIN=true，且运行环境不是 production（正式环境打开这个开关会拒绝启动，见 config）。
打开后，邮箱登录接口额外认一个测试账号：邮箱框填 Miles，验证码填 8888，不发邮件直接登录。账号只存在这份开发库里，
身份记在 tenant=dev-test 下（和真实邮箱身份分开），会员为长期高级档，另给一笔测试点数，方便走完整流程。

没打开时这个路由根本不注册：Miles / 8888 和任何不合格的输入一样，得到「邮箱格式不对」「验证码不正确」。
"""

from fastapi import APIRouter, Body, Depends, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from . import auth_routes
from .common import fail
from .db import get_db
from .identity_providers import VerifiedIdentity
from .login_service import new_login, resolve_identity
from .models import Subscription
from .schemas import CodeRequest, Login

NAME, CODE, TENANT = "Miles", "8888", "dev-test"
TEST_CREDITS = 100_000

router = APIRouter(tags=["本机测试账号"], include_in_schema=False)


def active(settings):
    return bool(settings.dev_test_login) and settings.environment != "production"


def _is_test(body):
    return isinstance(body, dict) and str(body.get("destination") or "").strip().lower() == NAME.lower()


def _parse(model, body):
    try:
        return model(**(body if isinstance(body, dict) else {}))
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from None
    except TypeError:
        raise RequestValidationError([{"loc": ("body",), "msg": "invalid", "type": "value_error"}]) from None


@router.post("/v1/auth/email/code")
def send_code(request: Request, body: dict = Body(...), db=Depends(get_db)):
    if _is_test(body):
        auth_routes.email_open(request)
        return {"message": "测试账号不发验证码，直接填写测试验证码", "expires_in": request.app.state.settings.otp_seconds}
    return auth_routes.send_code(_parse(CodeRequest, body), request, db)


@router.post("/v1/auth/email/login")
def login(request: Request, body: dict = Body(...), db=Depends(get_db)):
    if not _is_test(body):
        return auth_routes.login(_parse(Login, body), request, db)
    auth_routes.email_open(request)
    if str(body.get("code") or "").strip() != CODE:
        fail(400, "CODE_INCORRECT", "验证码不正确，请检查后重试", remaining_attempts=4)
    settings, plans = request.app.state.settings, request.app.state.plans
    user, _ = resolve_identity(db, VerifiedIdentity("email", TENANT, NAME, None), settings)
    subscription = db.get(Subscription, user.id)
    if subscription and (subscription.plan != "premium" or subscription.trial or subscription.expires_at is not None):
        from .billing import change_subscription
        change_subscription(subscription, plans, "premium", "admin", "monthly", permanent=True, immediate=True)
    from .billing import grant_credits
    grant_credits(db, user, settings, plans, request_id="dev-test-login", credits=TEST_CREDITS, channel="admin", permanent=True)
    return new_login(db, user, settings)

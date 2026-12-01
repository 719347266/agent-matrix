import hmac
import secrets
from datetime import timedelta
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update, or_
from .db import get_db
from .request_guard import verified_account
from .models import OTP, User, Session, now
from .schemas import CodeRequest, Login, Refresh
from .security import authenticate, code_hash, rate_limit, lock_bucket, issue_tokens
from .common import fail, digest
from .login_service import enabled, resolve_identity, new_login
from .identity_providers import VerifiedIdentity
from .adapters import mask
import logging

router = APIRouter(prefix="/v1/auth", tags=["账号登录"])
from . import dedicated
router.add_api_route("/password/login", dedicated.login, methods=["POST"])
log = logging.getLogger("superlist.auth")


def email_open(request):
    """邮箱登录开着、而且配了发信服务；只开开关没配发信时如实说暂未开通。"""
    enabled(request.app.state.settings, "email")
    if not getattr(request.app.state.code_sender, "ready", True):
        fail(503, "LOGIN_NOT_CONFIGURED", "邮箱登录暂未开通，请选择其它登录方式")


def issue_email_code(db, request, destination):
    """生成并发出一个邮箱验证码。登录页和远程 MCP 授权页共用同一套限频和有效期。"""
    settings = request.app.state.settings
    email_open(request)
    rate_limit(
        db,
        "identity:" + digest(destination),
        settings.otp_hour_limit or settings.auth_account_hour_limit,
        settings.otp_interval,
    )
    if destination == dedicated.LOGIN_NAME:
        # 开发者账号的地址不收信：对外和普通发送一样，只是不生成、不发出验证码，也不说明原因。
        db.commit()
        return
    code = f"{secrets.randbelow(1000000):06d}"
    db.execute(
        update(OTP).where(OTP.identity == destination).values(consumed=True)
    )
    db.add(
        OTP(
            identity=destination,
            code_hash=code_hash(settings, destination, code),
            expires_at=now() + timedelta(seconds=settings.otp_seconds),
        )
    )
    # 先提交限频和验证码；发送失败也消耗发送额度，避免下游被无限调用。
    db.commit()
    try:
        request.app.state.code_sender.send(destination, code)
    except Exception as exc:   # 日志里没有验证码，邮箱打码
        log.warning("验证码发送失败 to=%s error=%s", mask(destination), type(exc).__name__)
        fail(503, "DELIVERY_UNAVAILABLE", "验证码发送失败，请稍后再试")


@router.post("/email/code")
def send_code(body: CodeRequest, request: Request, db=Depends(get_db)):
    settings = request.app.state.settings
    issue_email_code(db, request, body.destination)
    return {
        "message": "验证码已发送，请在有效期内输入",
        "expires_in": settings.otp_seconds,
    }


def consume_email_code(body: Login, request: Request, db):
    settings = request.app.state.settings
    email_open(request)
    lock_bucket(db, "identity:" + digest(body.destination))
    otp = db.scalar(
        select(OTP)
        .where(OTP.identity == body.destination)
        .order_by(OTP.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if (
        not otp
        or otp.consumed
        or otp.expires_at <= now()
        or otp.attempts >= settings.otp_attempts
    ):
        db.commit()
        fail(400, "CODE_EXPIRED", "验证码已失效或尝试次数已用完，请重新获取验证码")
    otp.attempts += 1
    if not hmac.compare_digest(
        otp.code_hash, code_hash(settings, body.destination, body.code)
    ):
        db.commit()
        fail(
            400,
            "CODE_INCORRECT",
            "验证码不正确，请检查后重试",
            remaining_attempts=max(0, settings.otp_attempts - otp.attempts),
        )
    otp.consumed = True
    return VerifiedIdentity("email", "email", body.destination, body.destination)


@router.post("/email/login")
def login(body: Login, request: Request, db=Depends(get_db)):
    verified = consume_email_code(body, request, db)
    user, _ = resolve_identity(db, verified, request.app.state.settings)
    verified_account(db, request, user.id)
    return new_login(db, user, request.app.state.settings)


@router.post("/email/bind")
def bind_email(
    body: Login, request: Request, auth=Depends(authenticate), db=Depends(get_db)
):
    user_id, session_id = auth.user.id, auth.session.id
    db.commit()  # 邮箱验证先锁验证码；不持用户锁等待，避免与并发登录形成逆序锁。
    verified = consume_email_code(body, request, db)
    db.commit()  # 先消耗一次性邮箱证明并释放认证锁，随后按身份 -> 用户的统一顺序锁定。
    user, identity = resolve_identity(db, verified, request.app.state.settings, user_id)
    db.expire_all()
    session = db.get(Session, session_id)
    if not session or session.revoked_at or session.expires_at <= now():
        fail(401, "BINDING_SESSION_EXPIRED", "绑定前的登录已失效，请重新登录后再绑定")
    from .login_service import identity_view

    return {"message": "邮箱登录已绑定到当前账号", "identity": identity_view(identity)}


@router.post("/refresh")
def refresh(body: Refresh, request: Request, db=Depends(get_db)):
    hashed = digest(body.refresh_token)
    session = db.scalar(
        select(Session).where(
            or_(Session.refresh_hash == hashed, Session.previous_hash == hashed)
        )
    )
    if not session:
        fail(401, "REFRESH_INVALID", "刷新凭证已失效，请重新登录")
    user = db.scalar(select(User).where(User.id == session.user_id).with_for_update())
    db.refresh(session)
    if session.previous_hash == hashed:
        session.revoked_at = now()
        db.commit()
        fail(
            401,
            "REFRESH_REPLAY",
            "检测到旧刷新凭证重复使用，本次登录已撤销，请重新登录",
        )
    if (
        not session.refresh_expires_at
        or session.refresh_expires_at <= now()
        or session.refresh_hash != hashed
        or session.revoked_at
        or session.expires_at <= now()
        or not user
    ):
        fail(401, "REFRESH_INVALID", "刷新凭证已失效，请重新登录")
    if user.deletion_at and user.deletion_at <= now():
        fail(403, "ACCOUNT_CLOSED", "账号已进入注销清理阶段，请联系管理员")
    return issue_tokens(db, session, request.app.state.settings)


@router.post("/logout")
def logout(auth=Depends(authenticate)):
    auth.session.revoked_at = now()
    return {"message": "已退出本次登录"}


@router.post("/logout-all")
def logout_all(auth=Depends(authenticate), db=Depends(get_db)):
    db.execute(
        update(Session).where(Session.user_id == auth.user.id).values(revoked_at=now())
    )
    return {"message": "所有登录凭证已撤销"}

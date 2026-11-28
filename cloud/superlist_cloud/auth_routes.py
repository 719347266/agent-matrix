import hmac
import secrets
from datetime import timedelta
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update, or_
from .db import get_db
from .models import OTP, User, Session, Subscription, now
from .schemas import CodeRequest, Login, Refresh
from .security import authenticate, code_hash, rate_limit, lock_bucket, issue_tokens
from .common import fail, digest, iso

router = APIRouter(prefix="/v1/auth", tags=["账号登录"])


@router.post("/code")
def send_code(body: CodeRequest, request: Request, db=Depends(get_db)):
    settings = request.app.state.settings
    ip = request.client.host if request.client else "unknown"
    rate_limit(db, "send-ip:" + digest(ip), settings.otp_ip_hour_limit)
    rate_limit(
        db,
        "identity:" + digest(body.destination),
        settings.otp_hour_limit,
        settings.otp_interval,
    )
    code = f"{secrets.randbelow(1000000):06d}"
    db.execute(
        update(OTP).where(OTP.identity == body.destination).values(consumed=True)
    )
    db.add(
        OTP(
            identity=body.destination,
            code_hash=code_hash(settings, body.destination, code),
            expires_at=now() + timedelta(seconds=settings.otp_seconds),
        )
    )
    # 先提交限频和验证码；发送失败也消耗发送额度，避免下游被无限调用。
    db.commit()
    try:
        request.app.state.code_sender.send(body.channel, body.destination, code)
    except Exception:
        fail(
            503,
            "DELIVERY_UNAVAILABLE",
            "验证码暂时无法发送，请稍后重试或联系管理员配置发送服务",
        )
    return {
        "message": "验证码已发送，请在有效期内输入",
        "expires_in": settings.otp_seconds,
    }


@router.post("/login")
def login(body: Login, request: Request, db=Depends(get_db)):
    settings = request.app.state.settings
    ip = request.client.host if request.client else "unknown"
    rate_limit(
        db,
        "verify-ip:" + digest(ip),
        settings.otp_ip_hour_limit * settings.otp_attempts,
    )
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
    user = db.scalar(
        select(User).where(User.identity == body.destination).with_for_update()
    )
    if not user:
        user = User(identity=body.destination, channel=body.channel)
        db.add(user)
        db.flush()
        db.add(
            Subscription(
                user_id=user.id,
                plan="premium" if settings.trial_days else "free",
                trial=bool(settings.trial_days),
                channel="trial" if settings.trial_days else "default",
                period_ends_at=now() + timedelta(days=settings.trial_days)
                if settings.trial_days
                else None,
                expires_at=now() + timedelta(days=settings.trial_days)
                if settings.trial_days
                else None,
            )
        )
    if user.deletion_at and user.deletion_at <= now():
        db.commit()
        fail(403, "ACCOUNT_CLOSED", "账号已进入注销清理阶段，请联系管理员")
    session = Session(
        user_id=user.id,
        refresh_hash="",
        expires_at=now() + timedelta(days=settings.refresh_days),
    )
    db.add(session)
    tokens = issue_tokens(db, session, settings)
    return {**tokens, "user_id": user.id, "deletion_at": iso(user.deletion_at)}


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
        session.refresh_hash != hashed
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


@router.post("/oauth/{provider}")
def oauth_placeholder(provider: str):
    if provider not in {"apple", "google"}:
        fail(
            404, "PROVIDER_UNKNOWN", "未找到这个登录方式，请使用邮箱或手机号验证码登录"
        )
    fail(
        501,
        "OAUTH_NOT_CONFIGURED",
        "这个登录方式尚未开放，请使用邮箱或手机号验证码登录",
    )

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta, UTC
import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import select
from .db import get_db
from .models import User, Session, Device, RateBucket, now
from .common import fail, digest
from .quota import membership, device_writable

bearer = HTTPBearer(auto_error=False)


def code_hash(settings, destination, code):
    return hmac.new(
        settings.jwt_secret.encode(),
        (destination + ":" + code).encode(),
        hashlib.sha256,
    ).hexdigest()


def lock_bucket(db, key):
    # 数据库级限频；多进程、多副本共享，不依赖内存计数器。
    values = {
        "key": key,
        "started_at": now(),
        "last_at": now() - timedelta(days=1),
        "count": 0,
    }
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    db.execute(
        insert(RateBucket)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["key"])
    )
    return db.scalar(select(RateBucket).where(RateBucket.key == key).with_for_update())


def rate_limit(db, key, limit, interval=0):
    bucket = lock_bucket(db, key)
    current = now()
    if current - bucket.started_at >= timedelta(hours=1):
        bucket.started_at, bucket.count = current, 0
    if bucket.count >= limit or (current - bucket.last_at).total_seconds() < interval:
        fail(
            429,
            "RATE_LIMIT",
            "操作太频繁，请稍后再试；每小时请求次数有限",
        )
    bucket.count += 1
    bucket.last_at = current


def issue_tokens(db, session, settings):
    secret = secrets.token_urlsafe(48)
    session.previous_hash = session.refresh_hash or None
    session.refresh_hash = digest(secret)
    issued = now()
    expiry = issued + timedelta(days=settings.refresh_days)
    if session.absolute_expires_at:
        expiry = min(expiry, session.absolute_expires_at)
    session.refresh_expires_at = session.expires_at = expiry
    db.flush()
    access_expiry = min(issued + timedelta(minutes=settings.access_minutes), expiry)
    expires_in = int((access_expiry - issued).total_seconds())
    issued = issued.replace(tzinfo=UTC)
    token = jwt.encode(
        {
            "jti": digest("access:" + session.refresh_hash),
            "sub": session.user_id,
            "sid": session.id,
            "type": "access",
            "iat": issued,
            "exp": access_expiry.replace(tzinfo=UTC),
            "iss": f"superlist:{settings.region}",
            "aud": "superlist-api",
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    return {
        "access_token": token,
        "refresh_token": secret,
        "token_type": "bearer",
        "expires_in": expires_in,
        "device_id": session.device_id,
    }


@dataclass
class Auth:
    user: User
    session: Session
    device: Device | None
    plan_name: str
    plan: dict


def authenticate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db=Depends(get_db),
):
    if not credentials:
        fail(401, "LOGIN_REQUIRED", "请先登录超级清单")
    return token_auth(db, request.app.state, credentials.credentials)


def token_auth(db, state, token):
    settings = state.settings
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            issuer=f"superlist:{settings.region}",
            audience="superlist-api",
            options={"require": ["sub", "sid", "exp", "iat", "type", "jti"]},
        )
        if payload["type"] != "access":
            raise ValueError()
    except (jwt.PyJWTError, ValueError):
        fail(401, "TOKEN_INVALID", "登录凭证已失效，请刷新登录凭证或重新登录")
    # 所有账号内写操作统一先锁用户，串行化设备撤销、收发和额度申请。
    user = db.scalar(select(User).where(User.id == payload["sub"]).with_for_update())
    session = db.get(Session, payload["sid"])
    if (
        not user
        or not session
        or session.user_id != user.id
        or not hmac.compare_digest(
            payload["jti"], digest("access:" + session.refresh_hash)
        )
        or session.revoked_at
        or session.expires_at <= now()
    ):
        fail(401, "SESSION_REVOKED", "登录已退出或被撤销，请重新登录")
    if user.deletion_at and user.deletion_at <= now():
        fail(
            403,
            "ACCOUNT_CLOSED",
            "账号注销冷静期已结束，正在清理数据；如有疑问请联系管理员",
        )
    device = db.get(Device, session.device_id) if session.device_id else None
    if session.device_id and (
        not device or device.user_id != user.id or device.revoked_at
    ):
        fail(401, "DEVICE_REVOKED", "这台设备已下线，请重新登录并登记设备")
    if device:
        device.last_seen = now()
    key, plan = membership(db, user, state.plans)
    return Auth(user, session, device, key, plan)


def bound(auth=Depends(authenticate)):
    if not auth.device:
        fail(403, "DEVICE_REQUIRED", "请先登记当前电脑或手机，再使用设备功能")
    return auth


def writable(auth=Depends(bound), db=Depends(get_db)):
    if auth.user.deletion_at:
        fail(
            403,
            "ACCOUNT_CLOSING",
            "账号正在注销冷静期，暂时只能查看账号状态；撤销注销后可继续修改",
        )
    device_writable(db, auth.user, auth.device, auth.plan)
    return auth

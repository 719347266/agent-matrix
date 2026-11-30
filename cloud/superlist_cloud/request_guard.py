"""登录与配对共用数据库计数；已验证的设备、账号均跨 IP 计数。"""

import json
import re
from datetime import timedelta

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from .common import digest, fail
from .models import AuthFlow, LoginIdentity, QRLogin, Session, now
from .schemas import CodeRequest
from .security import lock_bucket, token_auth

PROTECTED = re.compile(
    r"^/v1/(?:auth/(?:[a-z]+/(?:start|complete|cancel|notifications)|oauth/[a-z]+/callback|email/(?:code|bind|login)|password/login|"
    r"qr/(?:create|scan|redeem|[^/]+/(?:confirm|cancel)|[^/]+)|refresh|methods)|"
    r"account/identities/[a-z]+/start|devices/[^/]+/bind|relay/pairs(?:/[^/]+(?:/(?:accept|confirm))?)?)$"
)
FAILURES = {"QR_EXPIRED", "QR_CONFIRMATION_MISMATCH", "PAIR_EXPIRED", "PAIR_UNKNOWN"}


def consume(db, key, ceiling, window, message):
    row = lock_bucket(db, key)
    current = now()
    if current - row.started_at >= window:
        row.started_at, row.count = current, 0
    if row.count >= ceiling:
        fail(429, "AUTH_THROTTLED", message)
    row.last_at = current
    row.count += 1


def account_limit(db, settings, user_id):
    consume(
        db,
        "login-account:" + user_id,
        settings.auth_account_hour_limit,
        timedelta(hours=1),
        "此账号的登录请求较多，请在一小时窗口结束后重试",
    )


def verified_account(db, request, user_id):
    # 匿名 OAuth 到平台验明身份后才知道账号；若入口已识别（如绑定），不重复计算。
    if request.scope.get("limited_account") != user_id:
        account_limit(db, request.app.state.settings, user_id)
        request.scope["limited_account"] = user_id


def identity_account(db, provider, tenant, subject):
    return db.scalar(
        select(LoginIdentity.user_id).where(
            LoginIdentity.provider == provider,
            LoginIdentity.tenant == tenant,
            LoginIdentity.subject == subject,
        )
    )


def identify(db, request, path, data):
    """返回可归属的账号、设备；忽略客户端声称的 user_id/device_id。"""
    if path in {"/v1/auth/email/code", "/v1/auth/email/login"}:
        try:
            email = CodeRequest(destination=data.get("destination")).destination
        except ValidationError:
            return None, None
        user_id = identity_account(db, "email", "email", email)
        return user_id, None
    if path == "/v1/auth/refresh":
        token = data.get("refresh_token")
        if isinstance(token, str) and token.isascii() and len(token) <= 256:
            hashed = digest(token)
            user_id = db.scalar(
                select(Session.user_id).where(
                    or_(Session.refresh_hash == hashed, Session.previous_hash == hashed)
                )
            )
            return user_id, None
        return None, None
    if path in {"/v1/auth/qr/scan", "/v1/auth/qr/redeem"}:
        scanning = path.endswith("/scan")
        token = data.get("qr_token" if scanning else "scan_token")
        if isinstance(token, str) and token.isascii() and len(token) <= 256:
            column = QRLogin.qr_hash if scanning else QRLogin.scan_hash
            row = db.execute(
                select(QRLogin.user_id, Session.device_id)
                .join(Session, Session.id == QRLogin.desktop_session_id)
                .where(column == digest(token))
            ).first()
            if row:
                return row
        return None, None
    if path.endswith(("/callback", "/complete")):
        state = (
            request.query_params.get("state")
            if path.endswith("/callback")
            else data.get("state")
        )
        if isinstance(state, str) and state.isascii() and len(state) <= 64:
            flow = db.get(AuthFlow, state)
            if flow:
                if flow.binding_user_id:
                    return flow.binding_user_id, None
                if flow.identity:
                    return identity_account(
                        db,
                        flow.provider,
                        flow.identity["tenant"],
                        flow.identity["subject"],
                    ), None
        return None, None
    if path == "/v1/auth/methods" or (
        path.startswith("/v1/auth/") and path.endswith("/start")
    ):
        return None, None
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        try:
            auth = token_auth(db, request.app.state, token)
            return auth.user.id, auth.session.device_id
        except HTTPException:
            pass
    return None, None


def preflight(request, path, data):
    settings = request.app.state.settings
    address = digest(request.client.host if request.client else "unknown")
    relay_pair = path.startswith("/v1/relay/pairs")
    pairing = relay_pair or path.startswith("/v1/auth/qr/")
    with request.app.state.sessions.begin() as db:
        try:
            user_id, device_id = identify(db, request, path, data)
            subject = (
                "device:" + device_id if pairing and device_id else "ip:" + address
            )
            key = "ban:" + subject
            bucket = lock_bucket(db, key)
            if bucket.count >= settings.failure_limit:
                if now() - bucket.last_at < timedelta(minutes=settings.ban_minutes):
                    fail(
                        429,
                        "AUTH_THROTTLED",
                        f"连续验证失败，已临时封禁，请在 {settings.ban_minutes} 分钟后重试",
                    )
                bucket.count = 0
            if not relay_pair or not device_id:
                consume(
                    db,
                    "login-ip:" + address,
                    settings.auth_ip_minute_limit,
                    timedelta(minutes=1),
                    "此 IP 的登录请求较多，请在一分钟窗口结束后重试",
                )
            if user_id and not relay_pair:
                verified_account(db, request, user_id)
            if pairing and device_id:
                consume(
                    db,
                    "pair-device:" + device_id,
                    settings.pair_device_minute_limit,
                    timedelta(minutes=1),
                    "此设备的扫码配对请求较多，请在一分钟窗口结束后重试",
                )
            return key, None
        except HTTPException as exc:
            return None, exc.detail


def outcome(sessions, settings, key, success):
    with sessions.begin() as db:
        row = lock_bucket(db, key)
        if row.count >= settings.failure_limit and now() - row.last_at < timedelta(
            minutes=settings.ban_minutes
        ):
            return
        row.count = 0 if success else row.count + 1
        row.last_at = now()


class AuthGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope["path"].rstrip("/") if scope["type"] == "http" else ""
        if not PROTECTED.fullmatch(path):
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        # 外层已检查分块和非分块请求大小。只在限频入口解析一次账号标识。
        body = scope.pop("auth_guard_body", b"")
        try:
            data = json.loads(body) if body else {}
        except (ValueError, RecursionError):
            data = {}
        key, error = await run_in_threadpool(
            preflight, request, path, data if isinstance(data, dict) else {}
        )
        if error:
            return await JSONResponse({"error": error}, status_code=429)(
                scope, receive, send
            )

        status = None

        async def observe(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, observe)
        failed = status in (400, 401, 403, 422) or scope.get("failure_code") in FAILURES
        # 授权启动、验证码发送、扫码状态轮询都没有验证一个秘密，不应清零失败次数。
        proved = path.endswith(
            (
                "/complete",
                "/callback",
                "/login",
                "/refresh",
                "/bind",
                "/confirm",
                "/redeem",
                "/accept",
                "/scan",
            )
        )
        if failed or (proved and status is not None and 200 <= status < 300):
            await run_in_threadpool(
                outcome,
                request.app.state.sessions,
                request.app.state.settings,
                key,
                not failed,
            )

"""跨进程登录与配对限频；失败与封禁状态独立于业务事务。"""

import re
from datetime import timedelta
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from .common import digest
from .models import now
from .security import lock_bucket

# 先归一化动作，不能通过更换用户输入的路径参数创建新限频桶。
PROTECTED = re.compile(
    r"^/v1/(?:auth/(?:[a-z]+/(?:start|complete)|oauth/[a-z]+/callback|email/(?:code|bind|login)|"
    r"qr/(?:create|scan|redeem|[^/]+/(?:confirm|cancel)|[^/]+)|refresh)|"
    r"account/identities/[a-z]+/start|devices/[^/]+/bind|relay/pairs(?:/[^/]+(?:/(?:accept|confirm))?)?)/?$"
)


def guard(sessions, settings, key, *, result=None):
    with sessions.begin() as db:
        current = now()
        bucket = lock_bucket(db, "ban:" + key)
        if current - bucket.last_at >= timedelta(minutes=settings.ban_minutes):
            bucket.count = 0
        if bucket.count >= settings.failure_limit:
            return "连续验证失败，已临时封禁。请稍后重新登录或配对"
        if result is None:
            attempts = lock_bucket(db, "attempt:" + key)
            if current - attempts.started_at >= timedelta(hours=1):
                attempts.started_at, attempts.count = current, 0
            if attempts.count >= settings.auth_ip_hour_limit:
                return "操作频繁，请在一小时后重试"
            attempts.count += 1
            attempts.last_at = current
        elif result == "failure":
            bucket.count += 1
            bucket.last_at = current
        elif result == "success":
            bucket.count = 0
            bucket.last_at = current


class AuthGuard:
    def __init__(self, app, sessions, settings):
        self.app, self.sessions, self.settings = app, sessions, settings

    async def __call__(self, scope, receive, send):
        path = scope["path"].rstrip("/") if scope["type"] == "http" else ""
        if not PROTECTED.fullmatch(path):
            return await self.app(scope, receive, send)
        action = path.split("/")[-1]
        if "/auth/qr/" in path and action not in {
            "create",
            "scan",
            "confirm",
            "redeem",
            "cancel",
        }:
            action = "qr-status"
        if path.startswith("/v1/relay/pairs"):
            action = "pair-" + (
                action if action in {"accept", "confirm"} else scope["method"]
            )
        address = (scope.get("client") or ("unknown",))[0]
        key = digest(address + "|" + action)
        blocked = await run_in_threadpool(guard, self.sessions, self.settings, key)
        if blocked:
            response = JSONResponse(
                {"error": {"code": "AUTH_THROTTLED", "message": blocked}},
                status_code=429,
            )
            return await response(scope, receive, send)

        status = None

        async def observe(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, observe)
        if status in (400, 401, 403, 422) or scope.get("failure_code") in {
            "QR_EXPIRED",
            "QR_CONFIRMATION_MISMATCH",
            "PAIR_EXPIRED",
            "PAIR_UNKNOWN",
        }:
            await run_in_threadpool(
                guard, self.sessions, self.settings, key, result="failure"
            )
        elif status is not None and 200 <= status < 300:
            await run_in_threadpool(
                guard, self.sessions, self.settings, key, result="success"
            )

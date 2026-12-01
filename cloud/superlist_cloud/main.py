import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from .config import Settings
from .db import make_engine, session_factory
from .quota import load_plans
from .entitlements import signing_key
from .request_guard import AuthGuard, PROTECTED
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from .adapters import (
    DevelopmentCodeSender,
    DisabledCodeSender,
    SmtpCodeSender,
    smtp_ready,
    DevelopmentPushSender,
    DisabledPushSender,
)
from . import (
    auth_routes,
    device_routes,
    entitlements,
    relay_routes,
    push_routes,
    account_routes,
    credit_routes,
    allowance_routes,
    federated_routes,
    qr_routes,
    apple_notifications,
    mcp_oauth,
    mcp_hub,
    mcp_server,
)

log = logging.getLogger("superlist")


class RedactAccessQuery(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            if isinstance(args[2], str):
                args[2] = args[2].split("?", 1)[0]
                if args[2].startswith("/v1/relay/"):
                    return False
            record.args = tuple(args)
        return True


def create_app(
    settings=None,
    *,
    code_sender=None,
    push_sender=None,
    identity_providers=None,
):
    settings = settings or Settings()
    if not any(
        isinstance(f, RedactAccessQuery)
        for f in logging.getLogger("uvicorn.access").filters
    ):
        logging.getLogger("uvicorn.access").addFilter(RedactAccessQuery())
    # 远程 MCP 的调用记录（客户端、工具、耗时、大小，不含内容）要真的写进服务日志：uvicorn 默认不输出应用的 INFO。
    mcp_log = logging.getLogger("superlist.mcp")
    mcp_log.setLevel(logging.INFO)
    if not mcp_log.handlers and not logging.getLogger().handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        mcp_log.addHandler(handler)
    # 外部平台有些接口只能把短期 app token 放查询参数，禁止 HTTP 库记录 URL。
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app):
        yield
        engine.dispose()

    app = FastAPI(
        title="超级清单云端服务",
        version="0.3.0",
        lifespan=lifespan,
        description="账号、权益及端到端加密设备中转。业务数据保存在用户电脑。",
    )
    app.state.settings, app.state.engine = settings, engine
    app.state.sessions = session_factory(engine)
    app.state.plans = load_plans(settings.plans_file)
    app.state.signing_key = signing_key(settings)
    development = settings.environment in {"development", "test"}
    # 配了 SMTP 就真发；开发 / 测试没配时只写日志；正式环境没配就是「暂未开通」，绝不落到开发发信器
    app.state.code_sender = code_sender or (
        SmtpCodeSender(settings)
        if smtp_ready(settings)
        else DevelopmentCodeSender()
        if development
        else DisabledCodeSender()
    )
    app.state.push_sender = push_sender or (
        DevelopmentPushSender() if development else DisabledPushSender()
    )
    from .identity_providers import EnterpriseOAuth, OIDCVerifier
    from .apple_auth import AppleOAuth
    from .carrier import AliyunCarrier, JVerificationCarrier

    app.state.identity_providers = {
        **{
            name: EnterpriseOAuth(settings, name)
            for name in ("dingtalk", "feishu", "wecom")
        },
        "google": OIDCVerifier(settings, "google"),
        "apple": AppleOAuth(settings),
        "carrier": AliyunCarrier(settings)
        if settings.carrier_provider == "aliyun"
        else JVerificationCarrier(settings),
        **(identity_providers or {}),
    }
    from . import test_login
    if test_login.active(settings):   # 本机测试账号：先于正式的邮箱登录路由，其余输入原样交给它
        app.include_router(test_login.router)
    for module in (
        auth_routes,
        device_routes,
        entitlements,
        relay_routes,
        push_routes,
        account_routes,
        credit_routes,
        allowance_routes,
        federated_routes,
        qr_routes,
        apple_notifications,
        mcp_oauth,
        mcp_hub,
        mcp_server,
    ):
        app.include_router(module.router)

    app.add_middleware(AuthGuard)

    @app.middleware("http")
    async def headers(request, call_next):
        # 含分块传输在内的正文限制。
        length = request.headers.get("content-length")
        if request.method in {"POST", "PUT", "PATCH"}:
            if length and (not length.isdecimal() or int(length) > 4_000_000):
                return JSONResponse(
                    {
                        "error": {
                            "code": "BODY_TOO_LARGE",
                            "message": "请求内容过大，请分批提交",
                        }
                    },
                    status_code=413,
                )
            # 即使没有 Content-Length（分块传输）也不能绕过限制。
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 4_000_000:
                    return JSONResponse(
                        {
                            "error": {
                                "code": "BODY_TOO_LARGE",
                                "message": "请求内容过大，请分批提交",
                            }
                        },
                        status_code=413,
                    )
            request._body = bytes(body)
            if PROTECTED.fullmatch(request.url.path.rstrip("/")):
                request.scope["auth_guard_body"] = request._body
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        return secure(request, response)

    def secure(request, response):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()"
        )
        if request.url.path not in {"/docs", "/redoc"} and "content-security-policy" not in response.headers:
            # 远程 MCP 授权页自带更细的策略（内联样式、表单提交到客户端回调）。
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; frame-ancestors 'none'"
            )
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if settings.environment == "production":
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, error):
        detail = (
            error.detail
            if isinstance(error.detail, dict)
            else {
                "code": "HTTP_ERROR",
                "message": {
                    404: "接口不存在，请检查地址",
                    405: "请求方式不正确，请检查接口说明",
                }.get(error.status_code, "请求失败，请检查参数后重试"),
            }
        )
        request.scope["failure_code"] = detail.get("code")
        return JSONResponse(
            {"error": jsonable_encoder(detail)}, status_code=error.status_code
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return JSONResponse(
            {
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "提交内容格式不正确，请按接口要求提交字段，额度标识须为本机生成的 HMAC",
                    "fields": [".".join(map(str, e["loc"])) for e in error.errors()],
                }
            },
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unexpected_error(request, error):
        # 不记录请求正文、SQL 参数、令牌或联系方式。
        log.error("服务请求失败 type=%s", type(error).__name__)
        return secure(
            request,
            JSONResponse(
                {
                    "error": {
                        "code": "SERVICE_ERROR",
                        "message": "服务暂时无法完成请求，请稍后重试；若持续失败请联系管理员",
                    }
                },
                status_code=500,
            ),
        )

    @app.get("/health", tags=["运维"])
    def health():
        with engine.connect() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ok", "region": settings.region}

    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxies)
    return app

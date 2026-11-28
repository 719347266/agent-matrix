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
from .storage import LocalStorage, S3Storage
from .adapters import (
    DevelopmentCodeSender,
    DisabledCodeSender,
    DevelopmentPushSender,
    DisabledPushSender,
)
from . import (
    auth_routes,
    device_routes,
    entitlements,
    sync_routes,
    attachment_routes,
    command_routes,
    push_routes,
    account_routes,
    credit_routes,
    allowance_routes,
    federated_routes,
    qr_routes,
)

log = logging.getLogger("superlist")


class RedactAccessQuery(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            if isinstance(args[2], str):
                args[2] = args[2].split("?", 1)[0]
            record.args = tuple(args)
        return True


def create_app(
    settings=None,
    *,
    code_sender=None,
    push_sender=None,
    storage=None,
    identity_providers=None,
):
    settings = settings or Settings()
    if not any(
        isinstance(f, RedactAccessQuery)
        for f in logging.getLogger("uvicorn.access").filters
    ):
        logging.getLogger("uvicorn.access").addFilter(RedactAccessQuery())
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
        version="0.2.0",
        lifespan=lifespan,
        description="云端是清单正本；来源凭据不接收、不同步。",
    )
    app.state.settings, app.state.engine = settings, engine
    app.state.sessions = session_factory(engine)
    app.state.plans = load_plans(settings.plans_file)
    app.state.signing_key = signing_key(settings)
    development = settings.environment in {"development", "test"}
    app.state.code_sender = code_sender or (
        DevelopmentCodeSender() if development else DisabledCodeSender()
    )
    app.state.push_sender = push_sender or (
        DevelopmentPushSender() if development else DisabledPushSender()
    )
    app.state.storage = storage or (
        S3Storage(settings)
        if settings.storage_backend == "s3"
        else LocalStorage(settings.storage_path)
    )
    from .identity_providers import EnterpriseOAuth, OIDCVerifier
    from .carrier import AliyunCarrier, JVerificationCarrier

    app.state.identity_providers = {
        **{
            name: EnterpriseOAuth(settings, name)
            for name in ("dingtalk", "feishu", "wecom")
        },
        **{name: OIDCVerifier(settings, name) for name in ("google", "apple")},
        "carrier": AliyunCarrier(settings)
        if settings.carrier_provider == "aliyun"
        else JVerificationCarrier(settings),
        **(identity_providers or {}),
    }
    for module in (
        auth_routes,
        device_routes,
        entitlements,
        sync_routes,
        attachment_routes,
        command_routes,
        push_routes,
        account_routes,
        credit_routes,
        allowance_routes,
        federated_routes,
        qr_routes,
    ):
        app.include_router(module.router)

    @app.middleware("http")
    async def headers(request, call_next):
        # JSON 请求在反向代理还应设同样限制；附件走流式且独立校验。
        length = request.headers.get("content-length")
        if request.method in {"POST", "PUT", "PATCH"} and not request.url.path.endswith(
            "/upload"
        ):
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
        response = await call_next(request)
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
        return JSONResponse(
            {"error": jsonable_encoder(detail)}, status_code=error.status_code
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return JSONResponse(
            {
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "提交内容格式不正确，请检查标记字段；清单内容不能包含来源配置或登录凭据",
                    "fields": [".".join(map(str, e["loc"])) for e in error.errors()],
                }
            },
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unexpected_error(request, error):
        # 不记录请求正文、SQL 参数、令牌或联系方式。
        log.error("服务请求失败 type=%s", type(error).__name__)
        return JSONResponse(
            {
                "error": {
                    "code": "SERVICE_ERROR",
                    "message": "服务暂时无法完成请求，请稍后重试；若持续失败请联系管理员",
                }
            },
            status_code=500,
        )

    @app.get("/health", tags=["运维"])
    def health():
        with engine.connect() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ok", "region": settings.region}

    return app

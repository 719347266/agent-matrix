import hmac
import secrets
from datetime import timedelta
import jwt
import httpx
from fastapi import APIRouter, Depends, Request, Query
from fastapi.responses import HTMLResponse
from pydantic import Field
from sqlalchemy import select
from .db import get_db
from .request_guard import verified_account, identity_account
from .models import AuthFlow, TokenReplay, Session, User, LoginIdentity, now
from .schemas import Strict
from .security import authenticate, lock_bucket
from .identity_providers import VerifiedIdentity
from .login_service import enabled, methods, resolve_identity, new_login, identity_view
from .common import digest, fail, iso

router = APIRouter(tags=["平台登录与绑定"])
PROVIDERS = {"dingtalk", "feishu", "wecom", "google", "apple", "carrier"}
ENTERPRISE = {"dingtalk", "feishu", "wecom"}


def browser_flow(service, provider):
    """企业平台固定走网页回调；其它平台仅当适配器声明支持网页授权（例如电脑浏览器登录）时才走。"""
    return provider in ENTERPRISE or bool(getattr(service, "browser_flow", False))


class FlowComplete(Strict):
    state: str = Field(min_length=32, max_length=64)
    flow_token: str = Field(min_length=32, max_length=128)
    code: str | None = Field(default=None, min_length=1, max_length=4096)
    id_token: str | None = Field(default=None, min_length=1, max_length=16384)
    carrier_token: str | None = Field(default=None, min_length=1, max_length=8192)


def adapter(request, provider):
    enabled(request.app.state.settings, provider)
    if provider not in PROVIDERS:
        fail(404, "PROVIDER_UNKNOWN", "不支持这个平台登录，请查看可用登录方式")
    result = request.app.state.identity_providers[provider]
    result.ready()
    return result


def start_flow(provider, request, db, auth=None):
    service = adapter(request, provider)
    settings = request.app.state.settings
    if auth and auth.user.deletion_at:
        fail(403, "ACCOUNT_CLOSING", "请先撤销账号注销，再绑定登录身份")
    state, proof, nonce = (
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(48),
        secrets.token_urlsafe(32),
    )
    flow = AuthFlow(
        id=state,
        provider=provider,
        proof_hash=digest(proof),
        nonce=nonce,
        binding_user_id=auth.user.id if auth else None,
        binding_session_id=auth.session.id if auth else None,
        expires_at=now() + timedelta(seconds=settings.auth_flow_seconds),
    )
    db.add(flow)
    result = {
        "state": state,
        "flow_token": proof,
        "nonce": nonce,
        "expires_at": iso(flow.expires_at),
        "purpose": "bind" if auth else "login",
    }
    if browser_flow(service, provider):
        result["authorization_url"] = service.authorization_url(state, nonce)
    if provider in {"google", "apple"}:
        result["client_ids"] = getattr(settings, provider + "_client_ids")
    elif provider == "carrier":
        result["carrier_provider"] = settings.carrier_provider
    return result


def get_flow(db, state, provider):
    flow = db.scalar(
        select(AuthFlow)
        .where(AuthFlow.id == state, AuthFlow.provider == provider)
        .with_for_update()
    )
    if not flow or flow.consumed or flow.expires_at <= now():
        fail(400, "LOGIN_FLOW_EXPIRED", "登录请求已过期或已使用，请重新发起授权")
    return flow


def verified_result(request, db, flow, credential, via_callback=False):
    service = adapter(request, flow.provider)
    fingerprint = digest(flow.provider + ":" + credential)
    lock_bucket(db, "auth-replay:" + fingerprint)
    if db.get(TokenReplay, fingerprint):
        fail(401, "PROVIDER_TOKEN_REPLAY", "这个平台凭证已使用，请重新获取授权后再试")
    try:
        if flow.provider in {"google", "apple"} and not via_callback:
            verified = service.verify(id_token=credential, nonce=flow.nonce)
        elif flow.provider == "carrier":
            verified = service.verify(carrier_token=credential)
        else:
            verified = service.verify(code=credential, nonce=flow.nonce)
        if verified.provider != flow.provider:
            raise ValueError("provider mismatch")
        flow.identity = verified.data()
    except (httpx.RequestError, httpx.HTTPStatusError, jwt.PyJWKClientConnectionError):
        fail(
            503,
            "PROVIDER_UNAVAILABLE",
            "登录平台暂时无法连接，请稍后重试或选择其它登录方式",
        )
    except (jwt.PyJWTError, ValueError, KeyError, TypeError):
        fail(
            401,
            "PROVIDER_TOKEN_INVALID",
            "平台凭证未通过校验，请重新授权；若持续失败请联系管理员核对应用配置",
        )
    db.add(TokenReplay(digest=fingerprint, expires_at=now() + timedelta(days=1)))
    db.flush()


@router.get("/v1/auth/methods")
def login_methods(request: Request):
    settings = request.app.state.settings
    entries = []
    for name in methods(settings):
        ready = True
        try:
            if name in PROVIDERS:
                request.app.state.identity_providers[name].ready()
            elif name == "email":
                ready = getattr(request.app.state.code_sender, "ready", True)
        except Exception:
            ready = False
        entry = {"provider": name, "configured": ready}
        if name == "email" and ready:
            from .test_login import active
            if active(settings):
                entry["test_login"] = True   # 本机测试环境：电脑版据此放行测试账号的输入
        entries.append(entry)
    return {
        "profile": settings.login_profile,
        "region": settings.region,
        "methods": entries,
    }


@router.post("/v1/auth/{provider}/start")
def start(provider: str, request: Request, db=Depends(get_db)):
    return start_flow(provider, request, db)


@router.post("/v1/account/identities/{provider}/start")
def start_binding(
    provider: str, request: Request, auth=Depends(authenticate), db=Depends(get_db)
):
    return start_flow(provider, request, db, auth)


@router.get("/v1/auth/oauth/{provider}/callback")
def callback(
    provider: str,
    request: Request,
    state: str = Query(min_length=32, max_length=64),
    code: str = Query(min_length=1, max_length=4096),
    db=Depends(get_db),
):
    service = request.app.state.identity_providers.get(provider)
    if provider not in PROVIDERS or provider == "carrier" or not browser_flow(service, provider):
        fail(404, "CALLBACK_UNKNOWN", "此平台不使用网页授权回调，请在应用中完成登录")
    flow = get_flow(db, state, provider)
    if flow.identity:
        fail(409, "CALLBACK_USED", "此授权回调已处理，请回到超级清单完成登录")
    verified_result(request, db, flow, code, via_callback=True)
    if not flow.binding_user_id:
        identity = flow.identity
        user_id = identity_account(
            db, provider, identity["tenant"], identity["subject"]
        )
        if user_id:
            verified_account(db, request, user_id)
    # 回调页面不带登录令牌，不重定向到任意客户端 URL；发起端持 flow_token 才能领取。
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><meta name=referrer content=no-referrer><title>授权完成</title><p>授权已完成，请回到超级清单继续。</p>",
        headers={
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
        },
    )


@router.post("/v1/auth/{provider}/complete")
def complete(provider: str, body: FlowComplete, request: Request, db=Depends(get_db)):
    adapter(request, provider)
    flow = get_flow(db, body.state, provider)
    if not hmac.compare_digest(flow.proof_hash, digest(body.flow_token)):
        fail(
            401,
            "FLOW_PROOF_INVALID",
            "登录请求与发起设备不匹配，请从这台设备重新发起登录",
        )
    supplied = {
        "code": body.code,
        "id_token": body.id_token,
        "carrier_token": body.carrier_token,
    }
    expected = (
        "id_token"
        if provider in {"apple", "google"}
        else "carrier_token"
        if provider == "carrier"
        else "code"
    )
    if any(value for key, value in supplied.items() if key != expected):
        fail(
            422,
            "CREDENTIAL_TYPE_INVALID",
            "提交的平台凭证类型不正确，请使用对应登录方式",
        )
    if not flow.identity:
        if not supplied[expected]:
            fail(
                409,
                "AUTHORIZATION_PENDING",
                "授权尚未完成，请先在平台确认授权，再回到应用继续",
            )
        verified_result(request, db, flow, supplied[expected])
    # 绑定要求最初发起的会话仍有效；不能凭旧绑定链接向被踢下线的账号添加身份。
    if flow.binding_user_id:
        user = db.get(User, flow.binding_user_id)
        session = db.get(Session, flow.binding_session_id)
        if not user or not session or session.revoked_at or session.expires_at <= now():
            fail(
                401, "BINDING_SESSION_EXPIRED", "绑定前的登录已失效，请重新登录后再绑定"
            )
    user, identity = resolve_identity(
        db,
        VerifiedIdentity(**flow.identity),
        request.app.state.settings,
        flow.binding_user_id,
    )
    if flow.binding_user_id:
        db.refresh(session)
        if session.revoked_at or session.expires_at <= now():
            fail(
                401, "BINDING_SESSION_EXPIRED", "绑定前的登录已失效，请重新登录后再绑定"
            )
    verified_account(db, request, user.id)
    flow.consumed, flow.identity = True, None
    if flow.binding_user_id:
        return {
            "message": "登录方式已绑定到当前账号",
            "identity": identity_view(identity),
        }
    return new_login(db, user, request.app.state.settings)


@router.get("/v1/account/identities")
def identities(auth=Depends(authenticate), db=Depends(get_db)):
    return {
        "identities": [
            identity_view(row)
            for row in db.scalars(
                select(LoginIdentity).where(LoginIdentity.user_id == auth.user.id)
            )
        ]
    }

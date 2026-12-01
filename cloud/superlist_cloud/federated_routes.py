import hmac
import secrets
from datetime import timedelta
import jwt
import httpx
from fastapi import APIRouter, Depends, Request, Query, Body, HTTPException
from urllib.parse import parse_qs
from typing import Literal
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


class FlowStart(Strict):
    mode: Literal["browser", "native"] = "browser"
    client_id: str | None = Field(default=None,min_length=1,max_length=254)


class FlowProof(Strict):
    state: str = Field(min_length=32,max_length=64)
    flow_token: str = Field(min_length=32,max_length=128)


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


def start_flow(provider, request, db, auth=None, options=None):
    service = adapter(request, provider)
    settings = request.app.state.settings
    pinned = bool(getattr(service, "pinned_flows", False))
    options = options or FlowStart()
    client_id = service.flow_client(options.mode, options.client_id) if pinned else None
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
        client_id=client_id,
        mode=options.mode if pinned else None,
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
    if browser_flow(service, provider) and (not pinned or options.mode == "browser"):
        result["authorization_url"] = service.authorization_url(state, nonce)
    if pinned:
        result.update(client_id=client_id, mode=options.mode, nonce_mode="raw")
    elif provider in {"google", "apple"}:
        result["client_ids"] = getattr(settings, provider + "_client_ids")
    elif provider == "carrier":
        result["carrier_provider"] = settings.carrier_provider
    return result


def get_flow(db, state, provider):
    flow = db.scalar(
        select(AuthFlow)
        .where(AuthFlow.id == state, AuthFlow.provider == provider)
        .with_for_update()
        # The session retains objects after commit. Re-read the locked row on redemption.
        .execution_options(populate_existing=True)
    )
    if not flow or flow.consumed or flow.expires_at <= now():
        fail(400, "LOGIN_FLOW_EXPIRED", "登录请求已过期或已使用，请重新发起授权")
    return flow


def verified_result(request, db, flow, credential, via_callback=False, id_token=None):
    service = adapter(request, flow.provider)
    fingerprint = digest(flow.provider + ":" + credential)
    lock_bucket(db, "auth-replay:" + fingerprint)
    if db.get(TokenReplay, fingerprint):
        fail(401, "PROVIDER_TOKEN_REPLAY", "这个平台凭证已使用，请重新获取授权后再试")
    try:
        if getattr(service, "pinned_flows", False):
            verified, grant = service.exchange(credential, flow.nonce, flow.client_id, flow.mode, id_token=id_token)
            flow.apple_grant = grant
        elif flow.provider in {"google", "apple"} and not via_callback:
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
def login_methods(request: Request, db=Depends(get_db)):
    from .models import DedicatedLogin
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
        service = request.app.state.identity_providers.get(name)
        if name == "apple":
            native = bool(ready and getattr(service,"pinned_flows",False) and settings.apple_client_ids)
            web = bool(ready and browser_flow(service,name))
            if web and getattr(service,"pinned_flows",False):
                try:
                    service.flow_client("browser")
                except HTTPException:
                    web = False
            entry.update(native=native,browser=web,client_ids=settings.apple_client_ids if native else [])
            entry["configured"] = native or web
        if name == "email" and ready:
            from .test_login import active
            if active(settings):
                entry["test_login"] = True   # 本机测试环境：电脑版据此放行测试账号的输入
        entries.append(entry)
    if db.scalar(select(DedicatedLogin.slot).where(DedicatedLogin.verifier.is_not(None))):
        entries.append({"provider": "password", "configured": True})
    return {
        "profile": settings.login_profile,
        "region": settings.region,
        "methods": entries,
    }


@router.post("/v1/auth/{provider}/start")
def start(provider: str, request: Request, options: FlowStart | None = Body(default=None), db=Depends(get_db)):
    return start_flow(provider, request, db, options=options)


@router.post("/v1/account/identities/{provider}/start")
def start_binding(
    provider: str, request: Request, options: FlowStart | None = Body(default=None), auth=Depends(authenticate), db=Depends(get_db)
):
    return start_flow(provider, request, db, auth, options)


def callback_result(provider, request, db, state, code=None, error=None):
    service = request.app.state.identity_providers.get(provider)
    if provider not in PROVIDERS or provider == "carrier" or not browser_flow(service, provider):
        fail(404,"CALLBACK_UNKNOWN","此平台不使用网页授权回调")
    flow = get_flow(db,state,provider)
    if getattr(service,"pinned_flows",False) and flow.mode != "browser":
        fail(400,"CALLBACK_MODE_INVALID","这次授权需要在原生应用中完成")
    if flow.identity or flow.error:
        fail(409,"CALLBACK_USED","此授权回调已处理，请回到超级清单")
    if error:
        flow.error = "APPLE_CANCELLED" if error == "user_cancelled_authorize" else "AUTHORIZATION_DENIED"
    elif code:
        try:
            verified_result(request,db,flow,code,via_callback=True)
        except HTTPException as exc:
            # Record a safe error for the initiating device; never echo Apple's response.
            flow.error = "AUTHORIZATION_FAILED"
            flow.identity, flow.apple_grant = None, None
            db.commit()
            raise exc
    else:
        fail(422,"CALLBACK_INVALID","授权回调缺少结果，请重新授权")
    if flow.identity and not flow.binding_user_id:
        identity=flow.identity
        user_id=identity_account(db,provider,identity["tenant"],identity["subject"])
        if user_id:
            verified_account(db,request,user_id)
    from .mcp_oauth import apple_return
    back = apple_return(request, db, state)   # 远程 MCP 授权页发起的 Apple 登录：回到授权页继续
    if back is not None:
        return back
    message="授权已取消或未完成，请回到超级清单重试。" if flow.error else "授权已完成，请回到超级清单继续。"
    return HTMLResponse("<!doctype html><meta charset=utf-8><meta name=referrer content=no-referrer><title>Apple 授权</title><p>"+message+"</p>",headers={"Referrer-Policy":"no-referrer","Content-Security-Policy":"default-src 'none'; frame-ancestors 'none'"})


@router.get("/v1/auth/oauth/{provider}/callback")
def callback(provider: str, request: Request, state: str = Query(min_length=32,max_length=64), code: str | None = Query(default=None,min_length=1,max_length=4096), error: str | None = Query(default=None,max_length=200), db=Depends(get_db)):
    if provider == "apple" and getattr(request.app.state.identity_providers.get(provider),"pinned_flows",False):
        fail(405,"APPLE_FORM_POST_REQUIRED","Apple 网页授权须通过安全表单回调")
    return callback_result(provider,request,db,state,code,error)


@router.post("/v1/auth/oauth/apple/callback")
async def apple_callback(request: Request, db=Depends(get_db)):
    if request.headers.get("content-type","").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        fail(415,"CALLBACK_FORMAT_INVALID","Apple 回调格式不正确")
    raw = await request.body()
    if len(raw)>32768:
        fail(413,"CALLBACK_TOO_LARGE","Apple 回调内容过大")
    try:
        data=parse_qs(raw.decode("utf-8"),max_num_fields=10,keep_blank_values=True)
        if any(len(v)!=1 for v in data.values()):
            raise ValueError("duplicate")
        state=data.get("state",[""])[0]; code=data.get("code",[None])[0]; error=data.get("error",[None])[0]
        if not 32<=len(state)<=64 or (code is not None and not 1<=len(code)<=4096) or (error is not None and len(error)>200) or (code and error):
            raise ValueError("length or conflicting result")
    except (ValueError,UnicodeError):
        fail(422,"CALLBACK_INVALID","Apple 授权回调参数不正确")
    # 'user' (first-login name/email) and any posted id_token are untrusted; identity comes from code exchange.
    return callback_result("apple",request,db,state,code,error)


@router.post("/v1/auth/{provider}/cancel")
def cancel(provider: str, body: FlowProof, request: Request, db=Depends(get_db)):
    flow=get_flow(db,body.state,provider)
    if not hmac.compare_digest(flow.proof_hash,digest(body.flow_token)):
        fail(401,"FLOW_PROOF_INVALID","登录请求与发起设备不匹配")
    if flow.apple_grant:
        request.app.state.identity_providers[provider].revoke(flow.apple_grant)
        flow.apple_grant=None
    flow.error="AUTHORIZATION_CANCELLED"
    flow.identity=None
    return {"message":"本次授权已取消"}


@router.post("/v1/auth/{provider}/complete")
def complete(provider: str, body: FlowComplete, request: Request, db=Depends(get_db)):
    service = adapter(request, provider)
    flow = get_flow(db, body.state, provider)
    if not hmac.compare_digest(flow.proof_hash, digest(body.flow_token)):
        fail(
            401,
            "FLOW_PROOF_INVALID",
            "登录请求与发起设备不匹配，请从这台设备重新发起登录",
        )
    if flow.error:
        fail(400, flow.error, "授权已取消或未完成，请重新登录")
    pinned=bool(getattr(service,"pinned_flows",False))
    if pinned:
        if body.carrier_token or (flow.mode=="browser" and (body.id_token or body.code)):
            fail(422,"CREDENTIAL_TYPE_INVALID","请使用这次登录指定的授权方式")
        if not flow.identity:
            if flow.mode=="browser":
                fail(409,"AUTHORIZATION_PENDING","请先在浏览器完成 Apple 授权")
            if not body.id_token or not body.code:
                fail(422,"APPLE_CREDENTIAL_REQUIRED","请提交 Apple 返回的身份令牌和授权码")
            verified_result(request,db,flow,body.code,id_token=body.id_token)
            # Preserve encrypted revocation material if account binding later conflicts.
            # Re-lock after committing; parallel redemption still consumes exactly once.
            db.commit()
            flow = get_flow(db,body.state,provider)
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
    if not pinned and any(value for key, value in supplied.items() if key != expected):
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
    from .apple_auth import save_grant
    save_grant(db,user.id,flow)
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

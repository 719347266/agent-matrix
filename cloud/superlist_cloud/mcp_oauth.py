"""远程 MCP 的授权服务器：OAuth 2.1 + PKCE，支持动态注册，用超级清单账号登录（邮箱验证码，配置了网页 Apple 登录时也可用 Apple）。

只读、每个 AI 客户端一份授权，本人可在电脑端逐个撤销；关闭「允许 AI 访问」时全部失效。
服务器只保存客户端登记、授权记录和令牌摘要，不保存任何事项内容。授权页只认已有账号，不会在这里注册新账号。
"""

import base64
import hashlib
import hmac
import html
import ipaddress
import logging
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlparse, urlsplit, urlunsplit, parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import select, update

from .common import digest, fail, iso
from .db import get_db
from .models import (
    McpAccess,
    McpClient,
    McpCode,
    McpGrant,
    McpRequest,
    McpToken,
    User,
    now,
)
from .request_guard import consume, identity_account
from .schemas import CodeRequest, Login
from .security import rate_limit

router = APIRouter(tags=["远程 MCP 授权"])
log = logging.getLogger("superlist.mcp")

SCOPE = "superlist:read"
REQUEST_MINUTES = 10
CODE_MINUTES = 5
VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version, Mcp-Session-Id, Last-Event-ID",
    "Access-Control-Expose-Headers": "WWW-Authenticate, Mcp-Session-Id, MCP-Protocol-Version",
    "Access-Control-Max-Age": "600",
}


# ---- 地址 ---------------------------------------------------------------------------------------------------

def base(settings):
    url = settings.mcp_public_url.rstrip("/")
    if not url:
        fail(404, "MCP_DISABLED", "此部署没有开放远程 MCP")
    return url


def resource(settings):
    return base(settings) + "/mcp"


def resource_metadata_url(settings):
    return base(settings) + "/.well-known/oauth-protected-resource/mcp"


def client_ip(request):
    return digest(request.client.host if request.client else "unknown")


# ---- 元数据（RFC 9728 / RFC 8414） ----------------------------------------------------------------------------

def protected_resource(request: Request):
    settings = request.app.state.settings
    return JSONResponse(
        {
            "resource": resource(settings),
            "authorization_servers": [base(settings)],
            "scopes_supported": [SCOPE],
            "bearer_methods_supported": ["header"],
            "resource_name": "超级清单 Hyper List",
        },
        headers=CORS,
    )


def server_metadata(request: Request):
    url = base(request.app.state.settings)
    return JSONResponse(
        {
            "issuer": url,
            "authorization_endpoint": url + "/oauth/authorize",
            "token_endpoint": url + "/oauth/token",
            "registration_endpoint": url + "/oauth/register",
            "revocation_endpoint": url + "/oauth/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
            "revocation_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
            "scopes_supported": [SCOPE],
            "authorization_response_iss_parameter_supported": True,
            "service_documentation": "https://hyperlist.top/",
        },
        headers=CORS,
    )


for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
    router.add_api_route(path, protected_resource, methods=["GET"], include_in_schema=False)
for path in (
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-authorization-server/mcp",
    "/.well-known/openid-configuration",
):
    router.add_api_route(path, server_metadata, methods=["GET"], include_in_schema=False)


def preflight(request: Request):
    base(request.app.state.settings)
    return Response(status_code=204, headers=CORS)


for path in (
    "/mcp", "/oauth/token", "/oauth/register", "/oauth/revoke",
    "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/oauth-authorization-server", "/.well-known/oauth-authorization-server/mcp",
    "/.well-known/openid-configuration",
):
    router.add_api_route(path, preflight, methods=["OPTIONS"], include_in_schema=False)


# ---- 动态注册客户端（RFC 7591） ----------------------------------------------------------------------------

def oauth_error(error, description, status=400, headers=None):
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status,
        headers={**CORS, "Cache-Control": "no-store", **(headers or {})},
    )


def loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def redirect_allowed(uri):
    if not isinstance(uri, str) or not 8 <= len(uri) <= 2000 or any(ch.isspace() for ch in uri):
        return False
    parts = urlparse(uri)
    if parts.fragment or parts.username or parts.password:
        return False
    scheme = parts.scheme.lower()
    if scheme == "https":
        return bool(parts.hostname)
    if scheme == "http":
        return bool(parts.hostname) and loopback(parts.hostname)
    # 桌面 AI 应用的私有回调（例如 cursor://、vscode://）；拒绝能执行内容的协议。
    return bool(re.fullmatch(r"[a-z][a-z0-9+.-]{2,40}", scheme)) and scheme not in {
        "javascript", "data", "file", "vbscript", "blob", "about", "ftp", "ws", "wss",
    }


@router.post("/oauth/register", include_in_schema=False)
async def register(request: Request):
    settings = request.app.state.settings
    base(settings)
    try:
        data = await request.json()
    except ValueError:
        return oauth_error("invalid_client_metadata", "请用 JSON 提交客户端信息")
    if not isinstance(data, dict):
        return oauth_error("invalid_client_metadata", "请用 JSON 对象提交客户端信息")
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not 1 <= len(uris) <= 10 or not all(redirect_allowed(u) for u in uris):
        return oauth_error("invalid_redirect_uri", "回调地址须为 HTTPS、本机地址或应用私有协议，最多 10 个")
    method = data.get("token_endpoint_auth_method") or "client_secret_basic"
    if method not in {"none", "client_secret_post", "client_secret_basic"}:
        return oauth_error("invalid_client_metadata", "不支持这种客户端认证方式")
    grants = data.get("grant_types") or ["authorization_code", "refresh_token"]
    if not isinstance(grants, list) or not set(grants) <= {"authorization_code", "refresh_token"} or "authorization_code" not in grants:
        return oauth_error("invalid_client_metadata", "只支持授权码和刷新令牌")
    responses = data.get("response_types") or ["code"]
    if responses != ["code"]:
        return oauth_error("invalid_client_metadata", "只支持授权码方式")
    name = data.get("client_name")
    name = " ".join(str(name).split())[:80] if isinstance(name, str) and name.strip() else ""
    if not name:
        name = urlparse(uris[0]).hostname or urlparse(uris[0]).scheme
    client_id = "hlc_" + secrets.token_urlsafe(24)
    secret = None if method == "none" else "hls_" + secrets.token_urlsafe(32)

    def save():
        with request.app.state.sessions.begin() as db:
            rate_limit(db, "mcp-register:" + client_ip(request), settings.mcp_register_hour_limit)
            db.add(McpClient(
                id=client_id,
                secret_hash=digest(secret) if secret else None,
                name=name,
                redirect_uris=uris,
                auth_method=method,
            ))
            return iso(now())

    from starlette.concurrency import run_in_threadpool
    try:
        issued = await run_in_threadpool(save)
    except HTTPException as exc:
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=CORS)
    body = {
        "client_id": client_id,
        "client_id_issued_at": int(now().timestamp()),
        "client_name": name,
        "redirect_uris": uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": method,
        "scope": SCOPE,
    }
    if secret:
        body.update(client_secret=secret, client_secret_expires_at=0)
    log.info("MCP 客户端登记 client=%s at=%s", name, issued)
    return JSONResponse(body, status_code=201, headers={**CORS, "Cache-Control": "no-store"})


def same_redirect(registered, given):
    """完全一致；本机回调按 RFC 8252 允许端口不同。"""
    if given in registered:
        return True
    try:
        g = urlsplit(given)
    except ValueError:
        return False
    if g.scheme != "http" or not g.hostname or not loopback(g.hostname):
        return False
    for uri in registered:
        r = urlsplit(uri)
        if r.scheme == "http" and r.hostname == g.hostname and r.path == g.path and r.query == g.query:
            return True
    return False


# ---- 授权页 -------------------------------------------------------------------------------------------------

STYLE = """
:root{color-scheme:light dark;--bg:#f6f8fb;--card:#fff;--ink:#0f1726;--muted:#536073;--rule:#e1e6ee;--brand:#1468f0}
@media(prefers-color-scheme:dark){:root{--bg:#0c111a;--card:#131a26;--ink:#edf1f7;--muted:#a3adbc;--rule:#243041;--brand:#1f6fe5}}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);
font:16px/1.65 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei UI","Segoe UI",sans-serif;padding:24px}
main{width:min(420px,100%);background:var(--card);border:1px solid var(--rule);border-radius:16px;padding:28px}
h1{font-size:21px;line-height:1.4;margin:0 0 8px}p{margin:8px 0;color:var(--muted)}ul{margin:12px 0;padding-left:1.2em;color:var(--muted)}
label{display:block;font-size:14px;margin:18px 0 6px}input{width:100%;font:inherit;padding:10px 12px;border:1px solid var(--rule);border-radius:10px;background:transparent;color:inherit}
button{font:inherit;font-weight:600;border-radius:10px;padding:10px 16px;border:1px solid var(--rule);background:transparent;color:inherit;cursor:pointer}
button.primary{background:var(--brand);border-color:var(--brand);color:#fff;width:100%;margin-top:14px}
.row{display:flex;gap:10px;margin-top:18px}.row button{flex:1;margin:0}.err{color:#d93025}.who{font-weight:600;color:var(--ink)}
details>summary{cursor:pointer;list-style:none}details>summary::-webkit-details-marker{display:none}
details>summary::marker{content:""}details>summary::after{content:" ↓"}details[open]>summary::after{content:" ↑"}
.link{border:0;padding:0;margin-top:12px;color:var(--brand);font-weight:500;background:none}small{color:var(--muted)}
"""


def page(title, body, *, form_targets=()):
    targets = " ".join(["'self'", *form_targets])
    csp = (
        "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
        f"form-action {targets}; frame-ancestors 'none'; base-uri 'none'"
    )
    doc = (
        "<!doctype html><html lang=zh-CN><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<meta name=referrer content=no-referrer>"
        f"<title>{html.escape(title)} · 超级清单</title><style>{STYLE}</style><main>{body}</main></html>"
    )
    return HTMLResponse(doc, headers={"Content-Security-Policy": csp, "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


def problem(message, status=400):
    response = page("无法授权", f"<h1>无法完成授权</h1><p>{html.escape(message)}</p>")
    response.status_code = status
    return response


def hidden(req):
    return (
        f"<input type=hidden name=request value='{html.escape(req.id)}'>"
        f"<input type=hidden name=csrf value='{html.escape(req.csrf)}'>"
    )


def masked(email):
    name, _, domain = (email or "").partition("@")
    return (name[:2] + "***@" + domain) if domain else "你的账号"


SCOPE_TEXT = (
    "<ul><li>可以查你的事项、联系人和最近的会议</li>"
    "<li>不能新建、修改、发送或删除任何内容</li>"
    "<li>数据从你的电脑经服务器转发给它，服务器不保存</li></ul>"
)


def apple_ready(request):
    from .login_service import methods
    service = request.app.state.identity_providers.get("apple")
    return bool(service and getattr(service, "browser_flow", False) and "apple" in methods(request.app.state.settings))


def password_ready(db):
    from .dedicated import provisioned
    return provisioned(db)


def login_page(request, req, client, *, db, error=None, email="", developer=False, username=""):
    apple = ""
    if apple_ready(request):
        apple = (
            f"<form method=post action='/oauth/authorize/apple'>{hidden(req)}"
            "<button class=primary type=submit>通过 Apple 登录</button></form>"
            "<p style='text-align:center'><small>或用邮箱验证码</small></p>"
        )
    return page(
        "授权",
        f"<h1>{html.escape(client.name)} 想查看你的超级清单</h1>{SCOPE_TEXT}"
        + (f"<p class=err>{html.escape(error)}</p>" if error else "")
        + apple
        + f"<form method=post action='/oauth/authorize/email'>{hidden(req)}"
        "<label for=email>超级清单账号邮箱</label>"
        f"<input id=email name=email type=email autocomplete=email required maxlength=254 value='{html.escape(email)}'>"
        "<button class=primary type=submit>发送验证码</button></form>"
        + (password_form(db, req, username) if developer else ""),
    )


DEVELOPER_PATH = "/oauth/authorize/developer"   # 不公开：哪个页面都不链接它，只写在 cloud/DEV-ACCOUNT.md


def password_form(db, req, username=""):
    """开发者账号测外部 AI 授权用：只在不公开的开发者授权地址上、且服务器开通了专用账号时出现。
    密码不对时保留刚填的账号，只清空密码。"""
    if not password_ready(db):
        return ""
    return (
        "<div style='margin-top:18px'>"
        f"<form method=post action='/oauth/authorize/password'>{hidden(req)}"
        "<label for=pw-user>专用账号</label>"
        f"<input id=pw-user name=username autocomplete=username required maxlength=254 value='{html.escape(str(username or '')[:254], quote=True)}'>"
        "<label for=pw-pass>密码</label>"
        "<input id=pw-pass name=password type=password autocomplete=current-password required maxlength=256>"
        "<button class=primary type=submit>登录</button></form></div>"
    )


def code_page(req, client, *, error=None):
    return page(
        "输入验证码",
        f"<h1>输入验证码</h1><p>验证码已发到 <span class=who>{html.escape(masked(req.destination))}</span>，5 分钟内有效。没收到请看看垃圾邮件。</p>"
        + (f"<p class=err>{html.escape(error)}</p>" if error else "")
        + f"<form method=post action='/oauth/authorize/verify'>{hidden(req)}"
        "<label for=code>6 位验证码</label>"
        "<input id=code name=code inputmode=numeric autocomplete=one-time-code pattern='[0-9]{6}' maxlength=6 required autofocus>"
        "<button class=primary type=submit>继续</button></form>"
        f"<form method=post action='/oauth/authorize/email'>{hidden(req)}"
        f"<input type=hidden name=email value='{html.escape(req.destination or '')}'>"
        "<button class=link type=submit>重新发送</button></form>",
    )


def redirect_target(uri):
    parts = urlsplit(uri)
    if parts.scheme in {"http", "https"}:
        return f"{parts.scheme}://{parts.netloc}"
    return parts.scheme + ":"


def consent_page(req, client, who, *, error=None):
    return page(
        "确认授权",
        f"<h1>允许 {html.escape(client.name)} 只读查看？</h1>"
        f"<p>已登录：<span class=who>{html.escape(who)}</span></p>{SCOPE_TEXT}"
        "<p><small>以后可以在超级清单电脑端「设置 → 数据接入 → 允许 AI 访问」里随时撤销。</small></p>"
        + (f"<p class=err>{html.escape(error)}</p>" if error else "")
        + f"<form method=post action='/oauth/authorize/decision'>{hidden(req)}"
        "<div class=row><button type=submit name=decision value=deny>拒绝</button>"
        "<button class=primary type=submit name=decision value=allow>允许</button></div></form>",
        form_targets=[redirect_target(req.params["redirect_uri"])],
    )


def with_query(uri, values):
    parts = urlsplit(uri)
    query = parse_qsl(parts.query, keep_blank_values=True) + [(k, v) for k, v in values.items() if v is not None]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


@router.get("/oauth/authorize", include_in_schema=False)
def authorize(request: Request, db=Depends(get_db)):
    return start_authorize(request, db)


@router.get(DEVELOPER_PATH, include_in_schema=False)
def authorize_developer(request: Request, db=Depends(get_db)):
    """The same request, with the developer account's sign-in on the page (not linked from anywhere)."""
    return start_authorize(request, db, developer=True)


def start_authorize(request, db, developer=False):
    settings = request.app.state.settings
    base(settings)
    q = request.query_params
    client = db.get(McpClient, q.get("client_id") or "")
    if not client:
        return problem("这个 AI 客户端没有登记，请回到 AI 应用重新连接超级清单。")
    redirect_uri = q.get("redirect_uri") or (client.redirect_uris[0] if len(client.redirect_uris) == 1 else "")
    if not redirect_uri or not same_redirect(client.redirect_uris, redirect_uri):
        return problem("回调地址和登记的不一致，请回到 AI 应用重新连接超级清单。")
    state = q.get("state")

    def refuse(error, description):
        return RedirectResponse(
            with_query(redirect_uri, {"error": error, "error_description": description, "state": state, "iss": base(settings)}),
            status_code=302,
        )

    if q.get("response_type") != "code":
        return refuse("unsupported_response_type", "只支持授权码方式")
    if q.get("code_challenge_method") != "S256" or not CHALLENGE.fullmatch(q.get("code_challenge") or ""):
        return refuse("invalid_request", "需要 PKCE（S256）")
    scopes = set((q.get("scope") or SCOPE).split())
    if not scopes <= {SCOPE}:
        return refuse("invalid_scope", "只能申请只读权限")
    asked = q.get("resource")
    if asked and asked.rstrip("/") not in {resource(settings), base(settings)}:
        return refuse("invalid_target", "资源地址不是超级清单的远程 MCP")
    consume(db, "mcp-authorize-ip:" + client_ip(request), settings.auth_ip_minute_limit, timedelta(minutes=1),
            "此 IP 的授权请求较多，请稍后再试")
    req = McpRequest(
        id=secrets.token_urlsafe(32),
        client_id=client.id,
        params={"redirect_uri": redirect_uri, "state": state, "code_challenge": q.get("code_challenge"),
                "resource": asked, "scope": SCOPE},
        csrf=secrets.token_urlsafe(24),
        expires_at=now() + timedelta(minutes=REQUEST_MINUTES),
    )
    db.add(req)
    db.flush()
    return login_page(request, req, client, db=db, developer=developer)


async def form(request):
    raw = await request.body()
    if len(raw) > 8192:
        fail(413, "BODY_TOO_LARGE", "提交内容过大")
    try:
        return dict(parse_qsl(raw.decode("utf-8"), keep_blank_values=True, max_num_fields=16))
    except (ValueError, UnicodeError):
        fail(400, "FORM_INVALID", "提交内容格式不正确")


def pending(db, data):
    req = db.scalar(select(McpRequest).where(McpRequest.id == str(data.get("request") or "")).with_for_update())
    if not req or req.done or req.expires_at <= now() or not hmac.compare_digest(req.csrf, str(data.get("csrf") or "")):
        return None, None
    return req, db.get(McpClient, req.client_id)


EXPIRED = "这次授权已过期或已完成，请回到 AI 应用重新连接超级清单。"


@router.post("/oauth/authorize/email", include_in_schema=False)
async def authorize_email(request: Request):
    data = await form(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(send_email_code, request, data)


def send_email_code(request, data):
    from .auth_routes import issue_email_code
    settings = request.app.state.settings
    with request.app.state.sessions() as db:
        try:
            req, client = pending(db, data)
            if not req:
                return problem(EXPIRED)
            try:
                email = CodeRequest(destination=str(data.get("email") or "")).destination
            except ValidationError:
                return login_page(request, req, client, db=db, error="邮箱格式不正确", email=str(data.get("email") or "")[:254])
            consume(db, "mcp-login-ip:" + client_ip(request), settings.auth_ip_minute_limit, timedelta(minutes=1),
                    "此 IP 的登录请求较多，请一分钟后再试")
            req.destination = email
            db.commit()
            try:
                issue_email_code(db, request, email)
            except HTTPException as exc:
                db.rollback()
                return login_page(request, req, client, db=db, error=exc.detail.get("message"), email=email)
            db.commit()
            return code_page(req, client)
        except HTTPException as exc:
            db.rollback()
            return problem(exc.detail.get("message") if isinstance(exc.detail, dict) else "请稍后再试", exc.status_code)


@router.post("/oauth/authorize/verify", include_in_schema=False)
async def authorize_verify(request: Request):
    data = await form(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(verify_email_code, request, data)


def verify_email_code(request, data):
    from .auth_routes import consume_email_code
    settings = request.app.state.settings
    with request.app.state.sessions() as db:
        try:
            req, client = pending(db, data)
            if not req or not req.destination:
                return problem(EXPIRED)
            consume(db, "mcp-login-ip:" + client_ip(request), settings.auth_ip_minute_limit, timedelta(minutes=1),
                    "此 IP 的登录请求较多，请一分钟后再试")
            try:
                body = Login(destination=req.destination, code=str(data.get("code") or "").strip())
            except ValidationError:
                return code_page(req, client, error="请输入 6 位数字验证码")
            req_id = req.id
            db.commit()
            try:
                verified = consume_email_code(body, request, db)
            except HTTPException as exc:
                db.commit()   # 记下这次尝试
                req = db.get(McpRequest, req_id)
                return code_page(req, client, error=exc.detail.get("message"))
            user_id = identity_account(db, verified.provider, verified.tenant, verified.subject)
            req = db.scalar(select(McpRequest).where(McpRequest.id == req_id).with_for_update())
            if not user_id:
                db.commit()
                return login_page(request, req, client, db=db, error="这个邮箱还没有超级清单账号。请先在电脑端用它登录超级清单，再回来授权。",
                                  email=req.destination)
            req.user_id = user_id
            db.commit()
            return consent_page(req, client, masked(req.destination))
        except HTTPException as exc:
            db.rollback()
            return problem(exc.detail.get("message") if isinstance(exc.detail, dict) else "请稍后再试", exc.status_code)


@router.post("/oauth/authorize/password", include_in_schema=False)
async def authorize_password(request: Request):
    data = await form(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(check_password, request, data)


def check_password(request, data):
    from .dedicated import LOGIN_NAME, verify
    settings = request.app.state.settings
    with request.app.state.sessions() as db:
        try:
            req, client = pending(db, data)
            if not req:
                return problem(EXPIRED)
            if not password_ready(db):
                return login_page(request, req, client, db=db, error="请用邮箱验证码登录")
            consume(db, "mcp-login-ip:" + client_ip(request), settings.auth_ip_minute_limit, timedelta(minutes=1),
                    "此 IP 的登录请求较多，请一分钟后再试")
            req_id = req.id
            db.commit()
            try:
                user = verify(db, request, data.get("username"), data.get("password"))
            except HTTPException as exc:
                db.commit()   # 失败也计入限频
                req = db.get(McpRequest, req_id)
                return login_page(request, req, client, db=db, error=exc.detail.get("message"), developer=True,
                                  username=data.get("username"))
            req = db.scalar(select(McpRequest).where(McpRequest.id == req_id).with_for_update())
            req.user_id, req.destination = user.id, LOGIN_NAME
            db.commit()
            return consent_page(req, client, LOGIN_NAME)
        except HTTPException as exc:
            db.rollback()
            return problem(exc.detail.get("message") if isinstance(exc.detail, dict) else "请稍后再试", exc.status_code)


@router.post("/oauth/authorize/apple", include_in_schema=False)
async def authorize_apple(request: Request):
    data = await form(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(start_apple, request, data)


def start_apple(request, data):
    from .federated_routes import FlowStart, start_flow
    with request.app.state.sessions() as db:
        try:
            req, client = pending(db, data)
            if not req:
                return problem(EXPIRED)
            if not apple_ready(request):
                return login_page(request, req, client, db=db, error="Apple 登录暂未开通，请用邮箱验证码")
            flow = start_flow("apple", request, db, options=FlowStart(mode="browser"))
            req.flow_state, req.flow_proof = flow["state"], flow["flow_token"]
            db.commit()
            return RedirectResponse(flow["authorization_url"], status_code=303)
        except HTTPException as exc:
            db.rollback()
            return problem(exc.detail.get("message") if isinstance(exc.detail, dict) else "请稍后再试", exc.status_code)


def apple_return(request, db, state):
    """Apple 网页授权回调后：如果是授权页发起的，带回授权页继续；否则交还原有回调页。"""
    settings = request.app.state.settings
    if not settings.mcp_public_url:
        return None
    req = db.scalar(select(McpRequest).where(McpRequest.flow_state == state))
    if not req:
        return None
    return RedirectResponse(base(settings) + "/oauth/authorize/apple/continue?request=" + req.id, status_code=303)


@router.get("/oauth/authorize/apple/continue", include_in_schema=False)
def apple_continue(request: Request, db=Depends(get_db)):
    from .federated_routes import get_flow
    from .apple_auth import save_grant
    req = db.scalar(select(McpRequest).where(McpRequest.id == (request.query_params.get("request") or "")).with_for_update())
    if not req or req.done or req.expires_at <= now() or not req.flow_state:
        return problem(EXPIRED)
    client = db.get(McpClient, req.client_id)
    try:
        flow = get_flow(db, req.flow_state, "apple")
    except HTTPException:
        return problem(EXPIRED)
    if not hmac.compare_digest(flow.proof_hash, digest(req.flow_proof or "")) or flow.error or not flow.identity:
        return login_page(request, req, client, db=db, error="Apple 授权没有完成，请重试或改用邮箱验证码")
    identity = flow.identity
    user_id = identity_account(db, "apple", identity["tenant"], identity["subject"])
    if not user_id:
        flow.consumed, flow.identity = True, None
        return login_page(request, req, client, db=db, error="这个 Apple ID 还没有超级清单账号。请先在电脑端用它登录超级清单，再回来授权。")
    save_grant(db, user_id, flow)
    flow.consumed, flow.identity = True, None
    req.user_id = user_id
    return consent_page(req, client, identity.get("email") and masked(identity["email"]) or "你的 Apple ID")


def enabled(db, user_id):
    access = db.get(McpAccess, user_id)
    user = db.get(User, user_id)
    return bool(access and access.enabled and user and not user.deletion_at)


@router.post("/oauth/authorize/decision", include_in_schema=False)
async def authorize_decision(request: Request):
    data = await form(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(decide, request, data)


def decide(request, data):
    settings = request.app.state.settings
    with request.app.state.sessions.begin() as db:
        req, client = pending(db, data)
        if not req or not req.user_id:
            return problem(EXPIRED)
        params = req.params
        back = {"state": params.get("state"), "iss": base(settings)}
        if data.get("decision") != "allow":
            req.done = True
            return RedirectResponse(with_query(params["redirect_uri"], {"error": "access_denied", **back}), status_code=303)
        if not enabled(db, req.user_id):
            return consent_page(req, client, masked(req.destination) if req.destination else "你的账号",
                                error="还没有打开「允许 AI 访问」。请在超级清单电脑端打开「设置 → 数据接入 → 允许 AI 访问」，再点「允许」。")
        # 同一个客户端再次授权时换一份新的，旧的随之失效：每个客户端只留一份。
        for old in db.scalars(select(McpGrant).where(McpGrant.user_id == req.user_id, McpGrant.client_id == client.id,
                                                     McpGrant.revoked_at.is_(None))):
            revoke_grant(db, old)
        grant = McpGrant(user_id=req.user_id, client_id=client.id, kind="oauth", label=client.name, scope=SCOPE)
        db.add(grant)
        db.flush()
        code = secrets.token_urlsafe(32)
        db.add(McpCode(code_hash=digest(code), grant_id=grant.id, redirect_uri=params["redirect_uri"],
                       code_challenge=params["code_challenge"], resource=params.get("resource"),
                       expires_at=now() + timedelta(minutes=CODE_MINUTES)))
        req.done = True
        log.info("MCP 授权 client=%s", client.name)
        return RedirectResponse(with_query(params["redirect_uri"], {"code": code, **back}), status_code=303)


# ---- 令牌 -------------------------------------------------------------------------------------------------

def revoke_grant(db, grant):
    stamp = now()
    grant.revoked_at = grant.revoked_at or stamp
    db.execute(update(McpToken).where(McpToken.grant_id == grant.id, McpToken.revoked_at.is_(None)).values(revoked_at=stamp))


def revoke_all(db, user_id):
    for grant in db.scalars(select(McpGrant).where(McpGrant.user_id == user_id, McpGrant.revoked_at.is_(None))):
        revoke_grant(db, grant)


def issue(db, settings, grant):
    access, refresh = "hla_" + secrets.token_urlsafe(32), "hlr_" + secrets.token_urlsafe(32)
    current = now()
    db.add(McpToken(token_hash=digest(access), grant_id=grant.id, kind="access",
                    expires_at=current + timedelta(minutes=settings.mcp_access_minutes)))
    db.add(McpToken(token_hash=digest(refresh), grant_id=grant.id, kind="refresh",
                    expires_at=current + timedelta(days=settings.mcp_refresh_days)))
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": settings.mcp_access_minutes * 60,
        "refresh_token": refresh,
        "scope": SCOPE,
    }


def issue_pat(db, settings, user_id, label):
    token = "hlpat_" + secrets.token_urlsafe(32)
    grant = McpGrant(user_id=user_id, kind="pat", label=label, scope=SCOPE)
    db.add(grant)
    db.flush()
    db.add(McpToken(token_hash=digest(token), grant_id=grant.id, kind="pat",
                    expires_at=now() + timedelta(days=settings.mcp_pat_days)))
    return token, grant


def client_auth(request, data, db):
    """返回已验证的客户端；公开客户端只靠 PKCE。"""
    client_id, secret = data.get("client_id"), data.get("client_secret")
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            raw = base64.b64decode(header[6:].strip(), validate=True).decode()
            from urllib.parse import unquote
            client_id, secret = (unquote(x) for x in raw.split(":", 1))
        except (ValueError, UnicodeError):
            return None
    client = db.get(McpClient, str(client_id or ""))
    if not client:
        return None
    if client.auth_method == "none":
        return client
    if not secret or not client.secret_hash or not hmac.compare_digest(client.secret_hash, digest(str(secret))):
        return None
    return client


def pkce_ok(verifier, challenge):
    if not isinstance(verifier, str) or not VERIFIER.fullmatch(verifier):
        return False
    computed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return hmac.compare_digest(computed, challenge)


@router.post("/oauth/token", include_in_schema=False)
async def token(request: Request):
    data = await form(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(exchange, request, data)


def exchange(request, data):
    settings = request.app.state.settings
    base(settings)
    with request.app.state.sessions.begin() as db:
        try:
            consume(db, "mcp-token-ip:" + client_ip(request), 120, timedelta(minutes=1), "令牌请求过多，请稍后再试")
        except HTTPException:
            return oauth_error("slow_down", "令牌请求过多，请稍后再试", 429)
        client = client_auth(request, data, db)
        if not client:
            return oauth_error("invalid_client", "客户端认证失败", 401)
        client.last_used_at = now()
        kind = data.get("grant_type")
        asked = data.get("resource")
        if asked and asked.rstrip("/") not in {resource(settings), base(settings)}:
            return oauth_error("invalid_target", "资源地址不是超级清单的远程 MCP")
        if kind == "authorization_code":
            row = db.scalar(select(McpCode).where(McpCode.code_hash == digest(str(data.get("code") or ""))).with_for_update())
            grant = db.get(McpGrant, row.grant_id) if row else None
            if not row or not grant or grant.client_id != client.id:
                return oauth_error("invalid_grant", "授权码无效")
            if row.used:
                revoke_grant(db, grant)   # 授权码被重复使用：整份授权作废
                return oauth_error("invalid_grant", "授权码已使用")
            row.used = True
            if row.expires_at <= now() or grant.revoked_at:
                return oauth_error("invalid_grant", "授权码已过期")
            if data.get("redirect_uri") and data["redirect_uri"] != row.redirect_uri:
                return oauth_error("invalid_grant", "回调地址不一致")
            if not pkce_ok(data.get("code_verifier"), row.code_challenge):
                return oauth_error("invalid_grant", "PKCE 校验失败")
            if not enabled(db, grant.user_id):
                return oauth_error("access_denied", "本人已关闭「允许 AI 访问」")
            return JSONResponse(issue(db, settings, grant), headers={**CORS, "Cache-Control": "no-store", "Pragma": "no-cache"})
        if kind == "refresh_token":
            row = db.scalar(select(McpToken).where(McpToken.token_hash == digest(str(data.get("refresh_token") or "")),
                                                   McpToken.kind == "refresh").with_for_update())
            grant = db.get(McpGrant, row.grant_id) if row else None
            if not row or not grant or grant.client_id != client.id:
                return oauth_error("invalid_grant", "刷新令牌无效")
            if row.rotated:
                revoke_grant(db, grant)   # 旧刷新令牌被重放：可能已泄露，整份授权作废
                return oauth_error("invalid_grant", "刷新令牌已使用")
            if row.revoked_at or row.expires_at <= now() or grant.revoked_at:
                return oauth_error("invalid_grant", "授权已撤销或过期，请重新连接")
            if not enabled(db, grant.user_id):
                return oauth_error("access_denied", "本人已关闭「允许 AI 访问」")
            row.rotated = True
            return JSONResponse(issue(db, settings, grant), headers={**CORS, "Cache-Control": "no-store", "Pragma": "no-cache"})
        return oauth_error("unsupported_grant_type", "只支持授权码和刷新令牌")


@router.post("/oauth/revoke", include_in_schema=False)
async def revoke(request: Request):
    data = await form(request)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(revoke_token, request, data)


def revoke_token(request, data):
    base(request.app.state.settings)
    with request.app.state.sessions.begin() as db:
        client = client_auth(request, data, db)
        if not client:
            return oauth_error("invalid_client", "客户端认证失败", 401)
        row = db.scalar(select(McpToken).where(McpToken.token_hash == digest(str(data.get("token") or ""))))
        grant = db.get(McpGrant, row.grant_id) if row else None
        if row and grant and grant.client_id == client.id:
            if row.kind == "refresh":
                revoke_grant(db, grant)
            else:
                row.revoked_at = row.revoked_at or now()
    return Response(status_code=200, headers=CORS)


def bearer(db, settings, token):
    """远程 MCP 请求的令牌：返回 (授权编号, 账号, 客户端名称)；无效时返回 None。"""
    if not isinstance(token, str) or not token.isascii() or not 20 <= len(token) <= 200:
        return None
    row = db.get(McpToken, digest(token))
    if not row or row.kind not in {"access", "pat"} or row.revoked_at or row.expires_at <= now():
        return None
    grant = db.get(McpGrant, row.grant_id)
    if not grant or grant.revoked_at or not enabled(db, grant.user_id):
        return None
    current = now()
    if not grant.last_used_at or current - grant.last_used_at > timedelta(seconds=60):
        grant.last_used_at = current
    return grant.id, grant.user_id, grant.label

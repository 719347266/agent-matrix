"""远程 MCP：授权（OAuth 2.1 + PKCE + 动态注册）、个人访问令牌、电脑长连接转发、离线、撤销与关闭开关。"""
import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import func, select

from superlist_cloud.models import McpGrant, McpToken, User

REDIRECT = "https://client.example/callback"
BASE = "http://testserver"


@pytest.fixture
def mcp(app):
    app.state.settings.mcp_public_url = BASE
    app.state.settings.otp_interval = 0
    return app


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def fields(html):
    return dict(re.findall(r"name=(request|csrf) value='([^']+)'", html))


def register(client, **extra):
    body = {"client_name": "虚构 AI", "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none", **extra}
    response = client.post("/oauth/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def enable(user, on=True):
    response = user.put("/v1/mcp/access", json={"enabled": on})
    assert response.status_code == 200, response.text
    return response.json()


def authorize(app, client, user, registered, *, decision="allow", state="st-1"):
    verifier, challenge = pkce()
    page = client.get("/oauth/authorize", params={
        "response_type": "code", "client_id": registered["client_id"], "redirect_uri": REDIRECT,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "scope": "superlist:read", "resource": BASE + "/mcp",
    })
    assert page.status_code == 200 and "虚构 AI 想查看你的超级清单" in page.text
    assert "form-action" in page.headers["content-security-policy"]
    hidden = fields(page.text)
    sent = client.post("/oauth/authorize/email", data={**hidden, "email": user.destination})
    assert "输入验证码" in sent.text, sent.text
    code = app.state.code_sender.codes[user.destination]
    consent = client.post("/oauth/authorize/verify", data={**hidden, "code": code})
    assert "只读查看" in consent.text, consent.text
    assert "client.example" in consent.headers["content-security-policy"]
    done = client.post("/oauth/authorize/decision", data={**hidden, "decision": decision}, follow_redirects=False)
    assert done.status_code == 303
    query = parse_qs(urlsplit(done.headers["location"]).query)
    assert query["state"] == [state] and query["iss"] == [BASE]
    return query, verifier


def tokens(client, registered, query, verifier):
    response = client.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": query["code"][0], "redirect_uri": REDIRECT,
        "client_id": registered["client_id"], "code_verifier": verifier, "resource": BASE + "/mcp",
    })
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def rpc(client, token, method, params=None, msg_id=1, version="2025-06-18"):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
    if version:
        headers["MCP-Protocol-Version"] = version
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}, headers=headers)


class Desktop:
    """在另一个线程里扮演电脑端：收到调用就按 handler 回复。"""

    def __init__(self, client, user, handler):
        self.ws = client.websocket_connect("/v1/mcp/link", headers={"Authorization": "Bearer " + user.tokens["access_token"]})
        self.session = self.ws.__enter__()
        assert self.session.receive_json() == {"type": "ready"}
        self.handler, self.calls = handler, []
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        try:
            while True:
                message = self.session.receive_json()
                if message.get("type") != "call":
                    continue
                self.calls.append(message)
                reply = self.handler(message)
                if reply is not None:
                    self.session.send_text(reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False))
        except Exception:
            pass

    def close(self):
        try:
            self.ws.__exit__(None, None, None)
        except Exception:
            pass


def answer(message):
    return {"type": "result", "id": message["id"], "ok": True,
            "content": {"items": [{"number": 7, "title": "虚构：整理纸月书展布场清单"}], "tool": message["tool"]}}


def test_metadata_and_challenge(mcp, client):
    resource = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == BASE + "/mcp" and resource["authorization_servers"] == [BASE]
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["registration_endpoint"] == BASE + "/oauth/register"
    response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert response.status_code == 401
    assert 'resource_metadata="http://testserver/.well-known/oauth-protected-resource/mcp"' in response.headers["www-authenticate"]
    assert client.options("/mcp").headers["access-control-allow-origin"] == "*"


def test_disabled_deployment_has_no_mcp(app, client):
    assert client.get("/.well-known/oauth-authorization-server").status_code == 404
    assert client.post("/mcp", json={}).status_code == 404


def test_registration_rejects_unsafe_redirects(mcp, client):
    for uri in ["http://evil.example/cb", "javascript:alert(1)", "https://x.example/cb#frag", "file:///etc/passwd"]:
        response = client.post("/oauth/register", json={"redirect_uris": [uri]})
        assert response.status_code == 400, uri
    ok = register(client, redirect_uris=["http://127.0.0.1:33418/callback", "cursor://anysphere/mcp/callback"])
    assert ok["token_endpoint_auth_method"] == "none" and "client_secret" not in ok


def test_full_flow_call_offline_refresh_and_revoke(mcp, client, account, caplog):
    user = account()
    enable(user)
    registered = register(client)
    query, verifier = authorize(mcp, client, user, registered)
    issued = tokens(client, registered, query, verifier)
    assert issued["token_type"] == "Bearer" and issued["scope"] == "superlist:read"

    init = rpc(client, issued["access_token"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                               "clientInfo": {"name": "t", "version": "1"}}, version=None)
    assert init.json()["result"]["protocolVersion"] == "2025-06-18"
    assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                       headers={"Authorization": "Bearer " + issued["access_token"]}).status_code == 202
    tools = rpc(client, issued["access_token"], "tools/list").json()["result"]["tools"]
    assert {t["name"] for t in tools} >= {"search_items", "get_item", "get_contact", "recent_meetings", "upcoming"}
    assert all(t["annotations"]["readOnlyHint"] for t in tools)

    offline = rpc(client, issued["access_token"], "tools/call", {"name": "search_items", "arguments": {}}).json()["result"]
    assert offline["isError"] and "电脑端未运行" in offline["content"][0]["text"]

    desktop = Desktop(client, user, answer)
    try:
        assert user.get("/v1/mcp/access").json()["online"] is True
        caplog.set_level(logging.INFO, logger="superlist.mcp")
        done = rpc(client, issued["access_token"], "tools/call",
                   {"name": "search_items", "arguments": {"keyword": "布场"}}).json()["result"]
        assert done["isError"] is False
        assert done["structuredContent"]["items"][0]["number"] == 7
        assert desktop.calls[-1]["arguments"] == {"keyword": "布场"}
        logged = "\n".join(r.getMessage() for r in caplog.records)
        assert "tool=search_items" in logged and "client=虚构 AI" in logged
        assert "布场" not in logged and "纸月" not in logged   # 参数和返回内容不进日志
    finally:
        desktop.close()

    # 刷新令牌轮换；旧刷新令牌重放会让整份授权作废
    renewed = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": issued["refresh_token"],
                                                "client_id": registered["client_id"]})
    assert renewed.status_code == 200
    fresh = renewed.json()
    assert rpc(client, fresh["access_token"], "ping").status_code == 200
    replay = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": issued["refresh_token"],
                                               "client_id": registered["client_id"]})
    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
    assert rpc(client, fresh["access_token"], "ping").status_code == 401


def test_code_reuse_bad_pkce_and_redirect_mismatch(mcp, client, account):
    user = account()
    enable(user)
    registered = register(client)
    query, verifier = authorize(mcp, client, user, registered)
    bad = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": query["code"][0],
                                            "client_id": registered["client_id"], "code_verifier": "x" * 50})
    assert bad.json()["error"] == "invalid_grant"
    again = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": query["code"][0],
                                              "client_id": registered["client_id"], "code_verifier": verifier})
    assert again.json()["error"] == "invalid_grant"   # 授权码只能用一次
    page = client.get("/oauth/authorize", params={"response_type": "code", "client_id": registered["client_id"],
                                                  "redirect_uri": "https://evil.example/cb", "code_challenge": pkce()[1],
                                                  "code_challenge_method": "S256"}, follow_redirects=False)
    assert page.status_code == 400 and "回调地址" in page.text   # 不跳转到未登记的地址
    no_pkce = client.get("/oauth/authorize", params={"response_type": "code", "client_id": registered["client_id"],
                                                     "redirect_uri": REDIRECT}, follow_redirects=False)
    assert no_pkce.status_code == 302 and "error=invalid_request" in no_pkce.headers["location"]


def test_unknown_email_is_not_signed_up(mcp, client, account):
    registered = register(client)
    page = client.get("/oauth/authorize", params={"response_type": "code", "client_id": registered["client_id"],
                                                  "redirect_uri": REDIRECT, "code_challenge": pkce()[1],
                                                  "code_challenge_method": "S256"})
    hidden = fields(page.text)
    email = "fictional-nobody@example.com"
    client.post("/oauth/authorize/email", data={**hidden, "email": email})
    with mcp.state.sessions() as db:
        before = db.scalar(select(func.count()).select_from(User))
    result = client.post("/oauth/authorize/verify", data={**hidden, "code": mcp.state.code_sender.codes[email]})
    assert "还没有超级清单账号" in result.text
    with mcp.state.sessions() as db:
        assert db.scalar(select(func.count()).select_from(User)) == before


def test_needs_switch_on_and_switch_off_revokes_everything(mcp, client, account):
    user = account()
    registered = register(client)
    verifier, challenge = pkce()
    page = client.get("/oauth/authorize", params={"response_type": "code", "client_id": registered["client_id"],
                                                  "redirect_uri": REDIRECT, "code_challenge": challenge,
                                                  "code_challenge_method": "S256", "state": "s"})
    hidden = fields(page.text)
    client.post("/oauth/authorize/email", data={**hidden, "email": user.destination})
    client.post("/oauth/authorize/verify", data={**hidden, "code": mcp.state.code_sender.codes[user.destination]})
    blocked = client.post("/oauth/authorize/decision", data={**hidden, "decision": "allow"}, follow_redirects=False)
    assert blocked.status_code == 200 and "允许 AI 访问" in blocked.text   # 没开开关不发授权码
    enable(user)
    allowed = client.post("/oauth/authorize/decision", data={**hidden, "decision": "allow"}, follow_redirects=False)
    assert allowed.status_code == 303
    query = parse_qs(urlsplit(allowed.headers["location"]).query)
    issued = tokens(client, registered, query, verifier)
    pat = user.post("/v1/mcp/tokens", json={"label": "命令行工具"}).json()
    assert pat["token"].startswith("hlpat_")
    assert rpc(client, pat["token"], "tools/list").status_code == 200
    listing = user.get("/v1/mcp/access").json()
    assert {g["kind"] for g in listing["grants"]} == {"oauth", "pat"}

    desktop = Desktop(client, user, answer)
    try:
        off = enable(user, False)
        assert off["grants"] == [] and off["online"] is False
        time.sleep(0.1)
        assert rpc(client, issued["access_token"], "ping").status_code == 401
        assert rpc(client, pat["token"], "ping").status_code == 401
        renewed = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": issued["refresh_token"],
                                                    "client_id": registered["client_id"]})
        assert renewed.status_code == 400
    finally:
        desktop.close()
    with mcp.state.sessions() as db:
        assert db.scalar(select(func.count()).select_from(McpToken).where(McpToken.revoked_at.is_(None))) == 0
    # 关闭后电脑连不上来
    with pytest.raises(Exception):
        with client.websocket_connect("/v1/mcp/link", headers={"Authorization": "Bearer " + user.tokens["access_token"]}) as ws:
            ws.receive_json()
    assert user.post("/v1/mcp/tokens", json={"label": "x"}).status_code == 409


def test_revoke_one_grant_keeps_others(mcp, client, account):
    user = account()
    enable(user)
    first = user.post("/v1/mcp/tokens", json={"label": "A"}).json()
    second = user.post("/v1/mcp/tokens", json={"label": "B"}).json()
    assert user.delete("/v1/mcp/grants/" + first["grant"]["id"]).status_code == 200
    assert rpc(client, first["token"], "ping").status_code == 401
    assert rpc(client, second["token"], "ping").status_code == 200
    other = account()
    assert other.delete("/v1/mcp/grants/" + second["grant"]["id"]).status_code == 404


def test_timeout_oversize_and_rate_limit(mcp, client, account):
    user = account()
    enable(user)
    token = user.post("/v1/mcp/tokens", json={"label": "A"}).json()["token"]
    mcp.state.settings.mcp_call_seconds = 0.3
    silent = Desktop(client, user, lambda m: None)
    try:
        slow = rpc(client, token, "tools/call", {"name": "upcoming", "arguments": {}}).json()["result"]
        assert slow["isError"] and "没有及时回应" in slow["content"][0]["text"]
    finally:
        silent.close()
    time.sleep(0.1)
    mcp.state.settings.mcp_call_seconds = 5
    huge = Desktop(client, user, lambda m: json.dumps({"type": "result", "id": m["id"], "ok": True,
                                                       "content": {"text": "字" * 40000}}, ensure_ascii=False))
    try:
        big = rpc(client, token, "tools/call", {"name": "upcoming", "arguments": {}}).json()["result"]
        assert big["isError"]   # 超过上限：连接被断开，按离线说明
    finally:
        huge.close()
    time.sleep(0.1)
    mcp.state.settings.mcp_calls_per_minute = 2
    fresh = user.post("/v1/mcp/tokens", json={"label": "B"}).json()["token"]   # 频率按授权分别计算
    ok = Desktop(client, user, answer)
    try:
        results = [rpc(client, fresh, "tools/call", {"name": "upcoming", "arguments": {}}).json()["result"] for _ in range(3)]
        assert [r["isError"] for r in results[:2]] == [False, False]
        assert results[-1]["isError"] and "太频繁" in results[-1]["content"][0]["text"]
    finally:
        ok.close()


def test_bad_rpc_inputs(mcp, client, account):
    user = account()
    enable(user)
    token = user.post("/v1/mcp/tokens", json={"label": "A"}).json()["token"]
    assert rpc(client, token, "tools/call", {"name": "delete_everything", "arguments": {}}).json()["error"]["code"] == -32602
    assert rpc(client, token, "nope").json()["error"]["code"] == -32601
    assert rpc(client, token, "ping", version="1999-01-01").status_code == 400
    raw = client.post("/mcp", content=b"{not json", headers={"Authorization": "Bearer " + token,
                                                             "Content-Type": "application/json"})
    assert raw.status_code == 400 and raw.json()["error"]["code"] == -32700
    assert client.get("/mcp", headers={"Authorization": "Bearer " + token}).status_code == 405


def test_confidential_client_and_revocation_endpoint(mcp, client, account):
    user = account()
    enable(user)
    registered = register(client, token_endpoint_auth_method="client_secret_basic")
    assert registered["client_secret"].startswith("hls_")
    query, verifier = authorize(mcp, client, user, registered)
    basic = base64.b64encode(f"{registered['client_id']}:wrong".encode()).decode()
    denied = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": query["code"][0],
                                               "code_verifier": verifier}, headers={"Authorization": "Basic " + basic})
    assert denied.status_code == 401
    query, verifier = authorize(mcp, client, user, registered, state="st-2")
    basic = base64.b64encode(f"{registered['client_id']}:{registered['client_secret']}".encode()).decode()
    issued = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": query["code"][0],
                                               "code_verifier": verifier}, headers={"Authorization": "Basic " + basic}).json()
    with mcp.state.sessions() as db:   # 同一客户端再次授权：只留最新一份
        assert db.scalar(select(func.count()).select_from(McpGrant).where(McpGrant.revoked_at.is_(None))) == 1
    client.post("/oauth/revoke", data={"token": issued["refresh_token"]}, headers={"Authorization": "Basic " + basic})
    assert rpc(client, issued["access_token"], "ping").status_code == 401


class FakeApple:
    """网页 Apple 登录的替身：不访问 Apple，按授权码给出固定身份。"""
    browser_flow = True

    def ready(self):
        pass

    def authorization_url(self, state, nonce):
        return "https://appleid.apple.com/auth/authorize?state=" + state

    def verify(self, code=None, nonce=None, **_):
        from superlist_cloud.identity_providers import VerifiedIdentity
        return VerifiedIdentity("apple", "apple", "fictional-apple-subject", "fictional@privaterelay.appleid.com", True)


def test_apple_browser_login_returns_to_authorize_page(mcp, client, account):
    from superlist_cloud.models import LoginIdentity
    user = account()
    enable(user)
    with mcp.state.sessions.begin() as db:
        db.add(LoginIdentity(user_id=user.user_id, provider="apple", tenant="apple", subject="fictional-apple-subject"))
    mcp.state.identity_providers["apple"] = FakeApple()
    mcp.state.settings.enabled_login_methods = ["apple"]
    registered = register(client)
    verifier, challenge = pkce()
    page = client.get("/oauth/authorize", params={"response_type": "code", "client_id": registered["client_id"],
                                                  "redirect_uri": REDIRECT, "code_challenge": challenge,
                                                  "code_challenge_method": "S256", "state": "a"})
    assert "通过 Apple 登录" in page.text
    hidden = fields(page.text)
    to_apple = client.post("/oauth/authorize/apple", data=hidden, follow_redirects=False)
    assert to_apple.status_code == 303 and to_apple.headers["location"].startswith("https://appleid.apple.com/")
    state = parse_qs(urlsplit(to_apple.headers["location"]).query)["state"][0]
    back = client.get("/v1/auth/oauth/apple/callback", params={"state": state, "code": "fictional-code"}, follow_redirects=False)
    assert back.status_code == 303 and "/oauth/authorize/apple/continue" in back.headers["location"]
    consent = client.get(urlsplit(back.headers["location"]).path + "?" + urlsplit(back.headers["location"]).query)
    assert "只读查看" in consent.text and "fi***@privaterelay.appleid.com" in consent.text
    done = client.post("/oauth/authorize/decision", data={**hidden, "decision": "allow"}, follow_redirects=False)
    query = parse_qs(urlsplit(done.headers["location"]).query)
    assert rpc(client, tokens(client, registered, query, verifier)["access_token"], "ping").status_code == 200


def test_apple_hidden_when_not_configured(mcp, client):
    registered = register(client)
    page = client.get("/oauth/authorize", params={"response_type": "code", "client_id": registered["client_id"],
                                                  "redirect_uri": REDIRECT, "code_challenge": pkce()[1],
                                                  "code_challenge_method": "S256"})
    assert "Apple" not in page.text


def dev_login(client, password):
    from superlist_cloud import dedicated
    tokens = client.post("/v1/auth/password/login", json={"username": dedicated.LOGIN_NAME, "password": password}).json()
    headers = {"Authorization": "Bearer " + tokens["access_token"]}
    device = client.post("/v1/devices", json={"kind": "desktop", "name": "虚构开发者电脑"}, headers=headers)
    assert device.status_code == 200, device.text
    return headers


def test_dedicated_account_can_authorize_with_password_and_is_revocable(mcp, client):
    from superlist_cloud import dedicated
    from superlist_cloud.models import McpAccess
    registered = register(client)

    def open_page(path="/oauth/authorize/developer"):
        verifier, challenge = pkce()
        page = client.get(path, params={"response_type": "code", "client_id": registered["client_id"],
                                        "redirect_uri": REDIRECT, "code_challenge": challenge,
                                        "code_challenge_method": "S256", "state": "d"})
        return page, verifier

    page, _ = open_page()
    assert "专用账号" not in page.text   # 没开通专用账号时，开发者地址上也不显示
    password = secrets.token_urlsafe(32)
    with mcp.state.sessions.begin() as db:
        uid = dedicated.change(db, "provision", password, years=10)
    public, _ = open_page("/oauth/authorize")
    assert public.status_code == 200 and "发送验证码" in public.text
    for hint in ("专用账号", "password", "developer", "密码"):   # 公开授权页上看不到、也不链接开发者入口
        assert hint not in public.text
    page, verifier = open_page()
    assert "专用账号" in page.text and "发送验证码" in page.text
    hidden = fields(page.text)
    wrong = client.post("/oauth/authorize/password", data={**hidden, "username": dedicated.LOGIN_NAME, "password": "wrong"})
    assert "账号或密码不正确" in wrong.text and "专用账号" in wrong.text and "wrong" not in wrong.text
    assert f"value='{dedicated.LOGIN_NAME}'" in wrong.text   # 密码不对：账号留着，只重填密码
    odd = client.post("/oauth/authorize/password", data={**hidden, "username": "x'><script>alert(1)</script>", "password": "wrong"})
    assert "<script>alert" not in odd.text and "value='x&#x27;&gt;&lt;script&gt;" in odd.text
    other = client.post("/oauth/authorize/password", data={**hidden, "username": "someone@example.com", "password": password})
    assert "账号或密码不正确" in other.text
    consent = client.post("/oauth/authorize/password", data={**hidden, "username": " DEV@hyperlist.top ", "password": password})
    assert "只读查看" in consent.text and "dev@hyperlist.top" in consent.text
    blocked = client.post("/oauth/authorize/decision", data={**hidden, "decision": "allow"}, follow_redirects=False)
    assert blocked.status_code == 200 and "允许 AI 访问" in blocked.text
    headers = dev_login(client, password)
    assert client.put("/v1/mcp/access", json={"enabled": True}, headers=headers).status_code == 200
    done = client.post("/oauth/authorize/decision", data={**hidden, "decision": "allow"}, follow_redirects=False)
    issued = tokens(client, registered, parse_qs(urlsplit(done.headers["location"]).query), verifier)
    assert rpc(client, issued["access_token"], "ping").status_code == 200
    pat = client.post("/v1/mcp/tokens", json={"label": "开发者令牌"}, headers=headers).json()["token"]
    with mcp.state.sessions.begin() as db:   # 换密码：外部 AI 的授权一并作废
        dedicated.change(db, "rotate", secrets.token_urlsafe(32))
    assert rpc(client, issued["access_token"], "ping").status_code == 401
    assert rpc(client, pat, "ping").status_code == 401
    with mcp.state.sessions.begin() as db:   # 一键吊销：会员、会话、AI 访问全部关掉
        dedicated.change(db, "revoke")
        assert db.get(McpAccess, uid).enabled is False
    page, _ = open_page()
    assert "专用账号" not in page.text


def test_dedicated_password_on_authorize_page_shares_the_limit(mcp, client):
    from superlist_cloud import dedicated
    with mcp.state.sessions.begin() as db:
        dedicated.change(db, "provision", secrets.token_urlsafe(32))
    registered = register(client)
    page = client.get("/oauth/authorize/developer", params={"response_type": "code", "client_id": registered["client_id"],
                                                            "redirect_uri": REDIRECT, "code_challenge": pkce()[1],
                                                            "code_challenge_method": "S256"})
    hidden = fields(page.text)
    for _ in range(20):
        client.post("/v1/auth/password/login", json={"username": dedicated.LOGIN_NAME, "password": "wrong"})
    limited = client.post("/oauth/authorize/password", data={**hidden, "username": dedicated.LOGIN_NAME, "password": "wrong"})
    assert "操作太频繁" in limited.text

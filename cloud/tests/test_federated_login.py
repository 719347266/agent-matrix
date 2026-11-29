import json
from datetime import datetime, timedelta, UTC
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives import serialization
from sqlalchemy import select, func
from superlist_cloud.models import AuthFlow, LoginIdentity, User, now
from superlist_cloud.identity_providers import (
    VerifiedIdentity,
    EnterpriseOAuth,
    OIDCVerifier,
)
from superlist_cloud.carrier import AliyunCarrier, JVerificationCarrier
from superlist_cloud.config import Settings
from conftest import Account


class FakeIdentityProvider:
    def __init__(
        self, provider, subject="fictional-user", tenant="fictional-corp", email=None
    ):
        self.provider, self.subject, self.tenant, self.email = (
            provider,
            subject,
            tenant,
            email,
        )

    def ready(self):
        pass

    def authorization_url(self, state, nonce):
        return "https://example.com/authorize?state=" + state

    def verify(self, **kwargs):
        return VerifiedIdentity(self.provider, self.tenant, self.subject, self.email)


def begin(app, client, provider="dingtalk", actor=None):
    app.state.settings.enabled_login_methods = [
        "dingtalk",
        "feishu",
        "wecom",
        "google",
        "apple",
        "carrier",
        "qr",
    ]
    caller = actor or client
    prefix = "/v1/account/identities" if actor else "/v1/auth"
    response = caller.post(f"{prefix}/{provider}/start")
    assert response.status_code == 200, response.text
    return response.json()


def finish(client, provider, flow, token="fictional-code"):
    key = (
        "id_token"
        if provider in {"google", "apple"}
        else "carrier_token"
        if provider == "carrier"
        else "code"
    )
    return client.post(
        f"/v1/auth/{provider}/complete",
        json={"state": flow["state"], "flow_token": flow["flow_token"], key: token},
    )


def test_default_login_methods_no_sms_and_email_disabled(app, client):
    assert Settings().email_login_enabled is False
    app.state.settings.email_login_enabled = False
    methods = client.get("/v1/auth/methods").json()["methods"]
    assert {m["provider"] for m in methods} == {
        "apple",
        "dingtalk",
        "feishu",
        "wecom",
        "carrier",
        "qr",
    }
    assert (
        client.post(
            "/v1/auth/email/code", json={"destination": "fictional@example.com"}
        ).status_code
        == 503
    )
    assert client.post("/v1/auth/code", json={}).status_code == 404
    assert client.post("/v1/auth/login", json={}).status_code == 404
    assert (
        client.post(
            "/v1/auth/email/code",
            json={"channel": "phone", "destination": "+8613800000000"},
        ).status_code
        == 422
    )
    assert client.post("/v1/auth/dingtalk/start").status_code == 503
    assert client.post("/v1/auth/carrier/start").status_code == 503
    assert client.post("/v1/auth/apple/start").status_code == 503
    app.state.settings.login_profile = "global"
    assert {
        m["provider"] for m in client.get("/v1/auth/methods").json()["methods"]
    } == {"google", "apple", "qr"}
    assert client.post("/v1/auth/google/start").status_code == 503


@pytest.mark.parametrize(
    "provider", ["dingtalk", "feishu", "wecom", "carrier", "google", "apple"]
)
def test_flow_login_once_and_expiry(app, client, provider):
    app.state.identity_providers[provider] = FakeIdentityProvider(provider)
    flow = begin(app, client, provider)
    wrong = {**flow, "flow_token": "wrong-proof-" * 5}
    assert finish(client, provider, wrong).status_code == 401
    response = finish(client, provider, flow)
    assert response.status_code == 200, response.text
    actor = Account(client, response.json(), "fictional")
    identities = actor.get("/v1/account/identities").json()["identities"]
    assert identities[0]["provider"] == provider
    assert actor.get("/v1/membership").json()["subscription"]["trial"] is True
    assert finish(client, provider, flow).status_code == 400
    expired = begin(app, client, provider)
    with app.state.sessions.begin() as db:
        db.get(AuthFlow, expired["state"]).expires_at = now() - timedelta(seconds=1)
    assert finish(client, provider, expired, token="another-code").status_code == 400


def test_oauth_callback_keeps_tokens_off_browser_and_requires_proof(app, client):
    app.state.identity_providers["dingtalk"] = FakeIdentityProvider("dingtalk")
    flow = begin(app, client)
    response = client.get(
        "/v1/auth/oauth/dingtalk/callback",
        params={"state": flow["state"], "code": "callback-code"},
    )
    assert response.status_code == 200
    assert "授权已完成" in response.text and "access_token" not in response.text
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert (
        client.get(
            "/v1/auth/oauth/dingtalk/callback",
            params={"state": flow["state"], "code": "callback-code"},
        ).status_code
        == 409
    )
    response = client.post(
        "/v1/auth/dingtalk/complete",
        json={"state": flow["state"], "flow_token": flow["flow_token"]},
    )
    assert response.status_code == 200
    replay = begin(app, client)
    assert finish(client, "dingtalk", replay, "callback-code").status_code == 401


def test_binding_and_no_automatic_email_account_merge(app, client, account):
    original = account()
    app.state.identity_providers["google"] = FakeIdentityProvider(
        "google", email=original.destination, tenant="global"
    )
    fresh = finish(client, "google", begin(app, client, "google"), "id-token-a")
    assert fresh.json()["user_id"] != original.user_id
    conflict_flow = begin(app, client, "google", original)
    assert finish(client, "google", conflict_flow, "id-token-b").status_code == 409
    app.state.identity_providers["apple"] = FakeIdentityProvider(
        "apple", tenant="global"
    )
    binding = finish(
        client, "apple", begin(app, client, "apple", original), "id-token-c"
    )
    assert binding.status_code == 200 and "access_token" not in binding.json()
    later = finish(client, "apple", begin(app, client, "apple"), "id-token-d")
    assert later.json()["user_id"] == original.user_id
    assert len(original.get("/v1/account/identities").json()["identities"]) == 2
    other = account()
    assert all(
        i["provider"] == "email"
        for i in other.get("/v1/account/identities").json()["identities"]
    )


def test_binding_aborts_if_original_session_revoked(app, client, account):
    original = account()
    app.state.identity_providers["feishu"] = FakeIdentityProvider("feishu")
    flow = begin(app, client, "feishu", original)
    original.post("/v1/auth/logout")
    assert finish(client, "feishu", flow).status_code == 401
    with app.state.sessions() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(LoginIdentity)
                .where(LoginIdentity.provider == "feishu")
            )
            == 0
        )


def test_same_subject_in_different_enterprises_is_different_account(app, client):
    provider = FakeIdentityProvider("dingtalk")
    app.state.identity_providers["dingtalk"] = provider
    first = finish(client, "dingtalk", begin(app, client), "corp1-code").json()
    provider.tenant = "fictional-another-corp"
    second = finish(client, "dingtalk", begin(app, client), "corp2-code").json()
    assert first["user_id"] != second["user_id"]


def test_parallel_new_logins_resolve_to_one_account(app, client):
    app.state.identity_providers["wecom"] = FakeIdentityProvider("wecom")
    flows = [begin(app, client, "wecom"), begin(app, client, "wecom")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda n: finish(client, "wecom", flows[n], f"parallel-code-{n}"),
                range(2),
            )
        )
    assert [r.status_code for r in responses] == [200, 200]
    assert responses[0].json()["user_id"] == responses[1].json()["user_id"]


def test_parallel_same_provider_token_only_one_use(app, client):
    app.state.identity_providers["carrier"] = FakeIdentityProvider("carrier")
    flows = [begin(app, client, "carrier"), begin(app, client, "carrier")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda n: finish(client, "carrier", flows[n], "same-carrier-token"),
                range(2),
            )
        )
    assert sorted(r.status_code for r in responses) == [200, 401]


@pytest.fixture
def rsa_keys():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class Keys:
        def get_signing_key_from_jwt(self, token):
            return SimpleNamespace(key=key.public_key())

    return key, Keys()


def signed(key, nonce, provider="google", **overrides):
    payload = {
        "iss": "https://accounts.google.com"
        if provider == "google"
        else "https://appleid.apple.com",
        "aud": "fictional-client",
        "sub": "fictional-user",
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=5),
        "nonce": nonce,
        **overrides,
    }
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "test-key"})


@pytest.mark.parametrize("provider", ["google", "apple"])
def test_real_oidc_signature_audience_expiry_nonce_and_issuer(
    app, client, rsa_keys, provider
):
    key, keys = rsa_keys
    setattr(app.state.settings, provider + "_client_ids", ["fictional-client"])
    app.state.identity_providers[provider] = OIDCVerifier(
        app.state.settings, provider, key_client=keys
    )
    for override in [
        {"aud": "attacker-client"},
        {"exp": datetime.now(UTC) - timedelta(minutes=1)},
        {"iss": "https://attacker.example.com"},
        {"nonce": "wrong-nonce"},
        {"azp": "wrong-client"},
    ]:
        flow = begin(app, client, provider)
        nonce = override.pop("nonce", flow["nonce"])
        assert (
            finish(
                client, provider, flow, signed(key, nonce, provider, **override)
            ).status_code
            == 401
        )
    flow = begin(app, client, provider)
    attacker = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert (
        finish(
            client, provider, flow, signed(attacker, flow["nonce"], provider)
        ).status_code
        == 401
    )
    flow = begin(app, client, provider)
    assert (
        finish(client, provider, flow, signed(key, flow["nonce"], provider)).status_code
        == 200
    )


def test_apple_first_email_and_private_relay_persist(app, client, rsa_keys):
    key, keys = rsa_keys
    app.state.settings.apple_client_ids = ["fictional-client"]
    app.state.identity_providers["apple"] = OIDCVerifier(
        app.state.settings, "apple", key_client=keys
    )
    flow = begin(app, client, "apple")
    first = finish(
        client,
        "apple",
        flow,
        signed(
            key,
            flow["nonce"],
            "apple",
            email="fictional@privaterelay.appleid.com",
            email_verified="true",
            is_private_email="true",
        ),
    ).json()
    flow = begin(app, client, "apple")
    later = finish(client, "apple", flow, signed(key, flow["nonce"], "apple")).json()
    assert first["user_id"] == later["user_id"]
    actor = Account(client, later, "fictional")
    identity = actor.get("/v1/account/identities").json()["identities"][0]
    assert (
        identity["email"] == "fictional@privaterelay.appleid.com"
        and identity["email_private"] is True
    )


@pytest.mark.parametrize("provider", ["dingtalk", "feishu", "wecom"])
def test_enterprise_adapters_exchange_server_side(provider):
    settings = Settings(
        dingtalk_client_id="test-client",
        dingtalk_client_secret="test-secret",
        dingtalk_corp_id="test-corp",
        feishu_client_id="test-client",
        feishu_client_secret="test-secret",
        feishu_tenant_key="test-tenant",
        wecom_corp_id="test-corp",
        wecom_agent_id="1000001",
        wecom_secret="test-secret",
    )
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("userAccessToken"):
            assert json.loads(request.content)["code"] == "fictional-code"
            return httpx.Response(200, json={"accessToken": "user-token"})
        if request.url.path.endswith("users/me"):
            assert request.headers["x-acs-dingtalk-access-token"] == "user-token"
            return httpx.Response(200, json={"unionId": "test-union"})
        if request.url.path.endswith("gettoken"):
            return httpx.Response(200, json={"errcode": 0, "access_token": "app-token"})
        if request.url.path.endswith("getbyunionid"):
            return httpx.Response(
                200, json={"errcode": 0, "result": {"userid": "test-user"}}
            )
        if request.url.path.endswith("oauth/token"):
            assert json.loads(request.content)["client_secret"] == "test-secret"
            return httpx.Response(200, json={"access_token": "user-token"})
        if request.url.path.endswith("user_info"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {"open_id": "test-user", "tenant_key": "test-tenant"},
                },
            )
        return httpx.Response(200, json={"errcode": 0, "userid": "test-user"})

    adapter = EnterpriseOAuth(
        settings, provider, transport=httpx.MockTransport(handler)
    )
    assert "state=opaque-state" in adapter.authorization_url("opaque-state", "nonce")
    identity = adapter.verify(code="fictional-code")
    assert identity.provider == provider and identity.subject == "test-user"
    assert identity.tenant == ("test-tenant" if provider == "feishu" else "test-corp")
    assert all(r.url.scheme == "https" for r in calls)


def test_feishu_wrong_tenant_and_wecom_visitor_rejected():
    from fastapi import HTTPException

    settings = Settings(
        feishu_client_id="id",
        feishu_client_secret="secret",
        feishu_tenant_key="expected",
        wecom_corp_id="corp",
        wecom_agent_id="1",
        wecom_secret="secret",
    )

    def handler(request):
        if request.url.path.endswith("token"):
            return httpx.Response(200, json={"access_token": "token"})
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"tenant_key": "other", "open_id": "user"},
                "OpenId": "visitor",
            },
        )

    for provider in ("feishu", "wecom"):
        with pytest.raises(HTTPException) as error:
            EnterpriseOAuth(
                settings, provider, transport=httpx.MockTransport(handler)
            ).verify(code="code")
        assert error.value.status_code == 403


def test_feishu_store_app_lets_any_company_in_but_only_when_switched_on():
    from fastapi import HTTPException

    def handler(request):
        if request.url.path.endswith("token"):
            return httpx.Response(200, json={"access_token": "token"})
        return httpx.Response(200, json={"code": 0, "data": {"tenant_key": "some-other-company", "open_id": "ou_example"}})

    store = Settings(feishu_client_id="id", feishu_client_secret="secret", feishu_any_tenant=True)
    oauth = EnterpriseOAuth(store, "feishu", transport=httpx.MockTransport(handler))
    oauth.ready()                                   # no tenant key needed for a store app
    identity = oauth.verify(code="code")
    assert (identity.provider, identity.tenant, identity.subject) == ("feishu", "some-other-company", "ou_example")
    # left off, an empty tenant key does not quietly open the door to everyone
    closed = Settings(feishu_client_id="id", feishu_client_secret="secret")
    with pytest.raises(HTTPException):
        EnterpriseOAuth(closed, "feishu", transport=httpx.MockTransport(handler)).ready()


def test_aliyun_carrier_signed_exchange():
    from urllib.parse import parse_qs

    def handler(request):
        body = parse_qs(request.content.decode())
        assert request.url.host == "dypnsapi.aliyuncs.com"
        assert body["Action"] == ["GetMobile"] and body["AccessToken"] == [
            "fictional-carrier-token"
        ]
        assert body["Signature"] and body["SignatureNonce"]
        assert "AccessToken" not in request.url.query.decode()
        return httpx.Response(
            200, json={"Code": "OK", "GetMobileResultDTO": {"Mobile": "13800000000"}}
        )

    adapter = AliyunCarrier(
        Settings(
            aliyun_access_key_id="test-id", aliyun_access_key_secret="test-secret"
        ),
        httpx.MockTransport(handler),
    )
    assert (
        adapter.verify(carrier_token="fictional-carrier-token").subject
        == "+8613800000000"
    )


def test_jverification_carrier_encrypted_phone(rsa_keys):
    import base64

    key, _ = rsa_keys
    encrypted = base64.b64encode(
        key.public_key().encrypt(b"13800000000", padding.PKCS1v15())
    ).decode()

    def handler(request):
        assert request.url.host == "api.verification.jpush.cn"
        assert request.headers["Authorization"].startswith("Basic ")
        assert json.loads(request.content)["loginToken"] == "fictional-carrier-token"
        return httpx.Response(200, json={"code": 8000, "phone": encrypted})

    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    adapter = JVerificationCarrier(
        Settings(
            jverification_app_key="test-app",
            jverification_master_secret="test-secret",
            jverification_private_key=pem,
        ),
        httpx.MockTransport(handler),
    )
    assert (
        adapter.verify(carrier_token="fictional-carrier-token").subject
        == "+8613800000000"
    )


def test_optional_email_binding_requires_code_and_preserves_account(
    app, client, account
):
    user = account()
    destination = "fictional-bound-email@example.com"
    assert (
        client.post(
            "/v1/auth/email/code", json={"destination": destination}
        ).status_code
        == 200
    )
    code = app.state.code_sender.codes[destination]
    assert (
        user.post(
            "/v1/auth/email/bind", json={"destination": destination, "code": code}
        ).status_code
        == 200
    )
    with app.state.sessions.begin() as db:
        from superlist_cloud.models import RateBucket

        for bucket in db.scalars(select(RateBucket)):
            bucket.last_at = now() - timedelta(minutes=2)
    client.post("/v1/auth/email/code", json={"destination": destination})
    result = client.post(
        "/v1/auth/email/login",
        json={
            "destination": destination,
            "code": app.state.code_sender.codes[destination],
        },
    )
    assert result.json()["user_id"] == user.user_id


def test_provider_network_error_is_chinese_and_does_not_create_account(app, client):
    class Unavailable(FakeIdentityProvider):
        def verify(self, **kwargs):
            raise httpx.ConnectError("fictional external failure")

    app.state.identity_providers["dingtalk"] = Unavailable("dingtalk")
    flow = begin(app, client)
    response = finish(client, "dingtalk", flow)
    assert (
        response.status_code == 503
        and "暂时无法连接" in response.json()["error"]["message"]
    )
    with app.state.sessions() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0


def test_login_callback_query_not_in_access_log():
    import logging
    from superlist_cloud.main import RedactAccessQuery

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        1,
        '%s - "%s %s HTTP/%s" %d',
        (
            "127.0.0.1",
            "GET",
            "/v1/auth/oauth/feishu/callback?code=secret&state=secret",
            "1.1",
            200,
        ),
        None,
    )
    RedactAccessQuery().filter(record)
    assert "secret" not in record.getMessage()

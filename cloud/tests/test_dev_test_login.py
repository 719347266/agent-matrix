"""本机测试环境的管理员测试账号（Miles / 8888）：只在非正式环境、显式打开时有；正式环境既不能打开，也看不出有这回事。"""

import pytest
from fastapi.testclient import TestClient

from superlist_cloud.config import Settings
from superlist_cloud.main import create_app
from superlist_cloud.models import Base

SECRET = "fictional-test-secret-not-for-production-123456"


def app_with(database_url, **extra):
    settings = Settings(environment="test", database_url=database_url, jwt_secret=SECRET, email_login_enabled=True, **extra)
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    return app


def email_entry(client):
    return next(m for m in client.get("/v1/auth/methods").json()["methods"] if m["provider"] == "email")


def test_production_refuses_to_start_with_the_switch():
    with pytest.raises(ValueError, match="CLOUD_DEV_TEST_LOGIN"):
        Settings(environment="production", jwt_secret="x" * 64, public_url="https://list.example.com",
                 entitlement_private_key="x", database_url="postgresql+psycopg://u@h/db", dev_test_login=True)
    assert Settings().dev_test_login is False, "off unless asked for"


def test_without_the_switch_miles_is_like_any_wrong_input(database_url):
    app = app_with(database_url)
    with TestClient(app) as client:
        assert "test_login" not in email_entry(client)
        code = client.post("/v1/auth/email/code", json={"destination": "Miles"})
        assert code.status_code == 422, "not an email address"
        assert client.post("/v1/auth/email/login", json={"destination": "Miles", "code": "8888"}).status_code == 422
        real = client.post("/v1/auth/email/login", json={"destination": "miles@example.com", "code": "888888"})
        assert real.status_code == 400 and real.json()["error"]["code"] == "CODE_EXPIRED"


def test_switched_on_miles_signs_in_as_a_premium_test_account(database_url):
    app = app_with(database_url, dev_test_login=True)
    with TestClient(app) as client:
        assert email_entry(client)["test_login"] is True
        sent = client.post("/v1/auth/email/code", json={"destination": "Miles"})
        assert sent.status_code == 200 and "8888" not in sent.text, "the code is not handed out"
        assert client.post("/v1/auth/email/login", json={"destination": "Miles", "code": "1234"}).status_code == 400
        first = client.post("/v1/auth/email/login", json={"destination": "Miles", "code": "8888"})
        assert first.status_code == 200, first.text
        bearer = {"Authorization": "Bearer " + first.json()["access_token"]}
        member = client.get("/v1/membership", headers=bearer).json()
        assert member["plan"] == "premium" and member["subscription"]["trial"] is False and member["subscription"]["expires_at"] is None
        assert member["credits"]["remaining"] >= 100_000
        assert member["limits"]["wechat_conversations"] is None and member["limits"]["monthly_meetings"] is None
        ident = client.get("/v1/account/identities", headers=bearer).json()["identities"][0]
        assert (ident["provider"], ident["tenant"], ident["subject"]) == ("email", "dev-test", "Miles")
        client.post("/v1/auth/logout", headers=bearer)
        again = client.post("/v1/auth/email/login", json={"destination": "miles", "code": "8888"})
        assert again.status_code == 200 and again.json()["user_id"] == first.json()["user_id"], "signs in again, same account"
        again_member = client.get("/v1/membership", headers={"Authorization": "Bearer " + again.json()["access_token"]}).json()
        assert again_member["credits"]["remaining"] == member["credits"]["remaining"], "the test points are given once"
        # everything else still goes the usual way
        assert client.post("/v1/auth/email/code", json={"destination": "not-an-email"}).status_code == 422
        assert client.post("/v1/auth/email/code", json={"destination": "wang@example.com"}).status_code == 200
        assert client.post("/v1/auth/email/login", json={"destination": "wang@example.com", "code": "8888"}).status_code == 422


def test_production_never_registers_the_test_route(database_url, monkeypatch):
    from superlist_cloud import main, test_login
    settings = Settings(environment="test", database_url=database_url, jwt_secret=SECRET, email_login_enabled=True)
    object.__setattr__(settings, "dev_test_login", True)
    object.__setattr__(settings, "environment", "production")   # as if the guard were bypassed: still not active
    assert test_login.active(settings) is False
    app = main.create_app(settings)
    assert not any(getattr(r, "endpoint", None) in (test_login.login, test_login.send_code) for r in app.routes)

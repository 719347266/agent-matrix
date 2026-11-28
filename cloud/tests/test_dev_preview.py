"""本机预览的登录替身：只在 development 运行，走与正式平台相同的网页回调和领取流程。"""

import re
from html import unescape

import pytest
from fastapi.testclient import TestClient

from superlist_cloud import dev_preview
from superlist_cloud.config import Settings
from superlist_cloud.models import Base


def preview(database_url, profile="cn"):
    settings = Settings(
        environment="development",
        database_url=database_url,
        jwt_secret="fictional-test-secret-not-for-production-123456",
        login_profile=profile,
        public_url="http://testserver",
    )
    app = dev_preview.create_app(settings)
    Base.metadata.create_all(app.state.engine)
    return app


def test_refuses_outside_development(database_url):
    with pytest.raises(RuntimeError):
        dev_preview.create_app(Settings(environment="test", database_url=database_url))


def test_the_real_app_has_no_stand_in_routes(client):
    assert client.get("/dev/authorize/dingtalk", params={"state": "x" * 40}).status_code == 404


@pytest.mark.parametrize("provider,profile", [("dingtalk", "cn"), ("feishu", "cn"), ("google", "global"), ("apple", "global")])
def test_browser_login_through_the_stand_in(database_url, provider, profile):
    app = preview(database_url, profile)
    with TestClient(app) as client:
        flow = client.post(f"/v1/auth/{provider}/start").json()
        assert flow["authorization_url"].startswith("http://testserver/dev/authorize/" + provider)
        body = {"state": flow["state"], "flow_token": flow["flow_token"]}
        assert client.post(f"/v1/auth/{provider}/complete", json=body).json()["error"]["code"] == "AUTHORIZATION_PENDING"
        page = client.get(flow["authorization_url"].removeprefix("http://testserver")).text
        link = unescape(re.search(r'href="http://testserver([^"]+)"', page).group(1))
        assert "授权已完成" in client.get(link).text
        login = client.post(f"/v1/auth/{provider}/complete", json=body).json()
        assert login["access_token"] and login["user_id"]
        again = client.post(f"/v1/auth/{provider}/complete", json=body)
        assert again.status_code == 400, "a flow is taken once"
        assert client.get(link).status_code in {400, 409}, "the same callback cannot log in twice"


def test_stand_in_rejects_anything_but_its_own_codes(database_url):
    app = preview(database_url)
    with TestClient(app) as client:
        flow = client.post("/v1/auth/dingtalk/start").json()
        bad = client.get("/v1/auth/oauth/dingtalk/callback", params={"state": flow["state"], "code": "real-platform-code"})
        assert bad.status_code == 401

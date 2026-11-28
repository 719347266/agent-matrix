from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import select
from superlist_cloud.models import OTP, Subscription, now


def test_email_login_trial(account):
    user = account()
    info = user.get("/v1/membership").json()
    assert info["plan"] == "premium"
    assert info["subscription"]["trial"] is True


def test_otp_rate_limit_and_attempts(app, client):
    body = {"channel": "email", "destination": "fictional-otp@example.com"}
    assert client.post("/v1/auth/email/code", json=body).status_code == 200
    assert "code" not in client.post("/v1/auth/email/code", json=body).json()
    assert client.post("/v1/auth/email/code", json=body).status_code == 429
    actual = app.state.code_sender.codes[body["destination"]]
    wrong = "000000" if actual != "000000" else "999999"
    for expected in range(4, -1, -1):
        response = client.post("/v1/auth/email/login", json={**body, "code": wrong})
        assert response.status_code == 400
        assert response.json()["error"]["remaining_attempts"] == expected
    assert (
        client.post("/v1/auth/email/login", json={**body, "code": actual}).json()[
            "error"
        ]["code"]
        == "CODE_EXPIRED"
    )
    with app.state.sessions() as db:
        assert db.scalar(select(OTP)).attempts == 5


def test_otp_expiry_and_single_use(app, client, account):
    user = account(kind=None)
    body = {
        "channel": "email",
        "destination": user.destination,
        "code": app.state.code_sender.codes[user.destination],
    }
    assert client.post("/v1/auth/email/login", json=body).status_code == 400
    client.post(
        "/v1/auth/email/code",
        json={"channel": "email", "destination": "fictional-expire@example.com"},
    )
    with app.state.sessions.begin() as db:
        otp = db.scalar(
            select(OTP).where(OTP.identity == "fictional-expire@example.com")
        )
        otp.expires_at = now() - timedelta(seconds=1)
    assert (
        client.post(
            "/v1/auth/email/login",
            json={
                "channel": "email",
                "destination": "fictional-expire@example.com",
                "code": app.state.code_sender.codes["fictional-expire@example.com"],
            },
        ).status_code
        == 400
    )


def test_parallel_code_requests_share_database_limit(app, client):
    body = {"channel": "email", "destination": "fictional-parallel@example.com"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: client.post("/v1/auth/email/code", json=body).status_code,
                range(2),
            )
        )
    assert sorted(results) == [200, 429]


def test_refresh_rotation_replay_and_logout(client, account):
    user = account()
    original = user.tokens["refresh_token"]
    response = client.post("/v1/auth/refresh", json={"refresh_token": original})
    assert response.status_code == 200
    assert response.json()["refresh_token"] != original
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": original}).status_code
        == 401
    )
    assert user.get("/v1/account").status_code == 401
    other = account()
    assert other.post("/v1/auth/logout").status_code == 200
    assert other.get("/v1/account").status_code == 401
    assert (
        client.post(
            "/v1/auth/refresh", json={"refresh_token": other.tokens["refresh_token"]}
        ).status_code
        == 401
    )


def test_bootstrap_binding_and_device_limit(app, account):
    app.state.plans["free"]["desktop_devices"] = 1
    user = account(kind=None, plan="free")
    assert user.get("/v1/quotas/wechat").status_code == 403
    device = user.post(
        "/v1/devices", json={"kind": "desktop", "name": "虚构电脑"}
    ).json()["device"]
    again = user.post(
        "/v1/devices", json={"kind": "desktop", "name": "虚构电脑"}
    ).json()["device"]
    assert device["id"] == again["id"]
    other = account(kind=None, destination=user.destination)
    assert (
        other.post(
            "/v1/devices", json={"kind": "desktop", "name": "第二台虚构电脑"}
        ).status_code
        == 409
    )


def test_device_rename_heartbeat_revoke_and_tenant_isolation(account):
    a, b = account(), account()
    path = "/v1/devices/" + a.device["id"]
    assert b.patch(path, json={"name": "恶意改名"}).status_code == 404
    assert b.delete(path).status_code == 404
    assert a.patch(path, json={"name": "虚构新名字"}).json()["name"] == "虚构新名字"
    assert a.post("/v1/devices/heartbeat").json()["online"] is True
    assert a.delete(path).status_code == 200
    assert a.get("/v1/account").status_code == 401
    assert b.get("/v1/devices").json()["devices"][0]["id"] == b.device["id"]


def test_downgrade_keeps_excess_device_read_only(app, account):
    app.state.plans["free"]["desktop_devices"] = 1
    first = account()
    second = account(destination=first.destination)
    with app.state.sessions.begin() as db:
        db.get(Subscription, first.user_id).plan = "free"
    assert second.get("/v1/quotas/wechat").status_code == 200
    assert second.post("/v1/relay/take").status_code == 403
    assert first.post("/v1/relay/take").status_code == 200
    assert len(first.get("/v1/devices").json()["devices"]) == 2


def test_logout_all(account):
    first = account()
    second = account(destination=first.destination)
    assert first.post("/v1/auth/logout-all").status_code == 200
    assert first.get("/v1/account").status_code == 401
    assert second.get("/v1/account").status_code == 401


def test_validation_and_missing_auth_are_chinese(client):
    assert client.get("/v1/account").json()["error"]["message"] == "请先登录超级清单"
    response = client.post(
        "/v1/auth/email/code", json={"channel": "email", "destination": "not-an-email"}
    )
    assert response.status_code == 422
    assert "格式不正确" in response.json()["error"]["message"]
    assert (
        client.get("/no-such-route").json()["error"]["message"]
        == "接口不存在，请检查地址"
    )


def test_email_destination_quota_and_shared_ip_minute_cap(app, client):
    from superlist_cloud.models import RateBucket

    app.state.settings.otp_hour_limit = 2
    app.state.settings.auth_ip_minute_limit = 4
    body = {"channel": "email", "destination": "fictional-caps@example.com"}
    for _ in range(2):
        with app.state.sessions.begin() as db:
            for bucket in db.scalars(select(RateBucket)):
                bucket.last_at = now() - timedelta(minutes=2)
        assert client.post("/v1/auth/email/code", json=body).status_code == 200
    with app.state.sessions.begin() as db:
        for bucket in db.scalars(select(RateBucket)):
            bucket.last_at = now() - timedelta(minutes=2)
    assert client.post("/v1/auth/email/code", json=body).status_code == 429
    assert (
        client.post(
            "/v1/auth/email/code",
            json={**body, "destination": "fictional-caps2@example.com"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/v1/auth/email/code",
            json={**body, "destination": "fictional-caps3@example.com"},
        ).status_code
        == 429
    )


def test_region_tokens_do_not_cross_deployments(app, account):
    user = account()
    app.state.settings.region = "another-region"
    assert user.get("/v1/account").status_code == 401


def test_device_relogin_proof_preserves_identity_and_rejects_other_account(account):
    user = account(kind=None)
    registration = user.post(
        "/v1/devices", json={"kind": "desktop", "name": "虚构持久电脑"}
    ).json()
    device_id = registration["device"]["id"]
    proof = registration["device_token"]
    user.post("/v1/auth/logout")
    new_session = account(kind=None, destination=user.destination)
    other = account(kind=None)
    path = f"/v1/devices/{device_id}/bind"
    assert other.post(path, json={"device_token": proof}).status_code == 404
    assert (
        new_session.post(
            path, json={"device_token": "wrong-fictional-proof-000000"}
        ).status_code
        == 403
    )
    assert (
        new_session.post(path, json={"device_token": proof}).json()["device"]["id"]
        == device_id
    )
    assert len(new_session.get("/v1/devices").json()["devices"]) == 1
    assert new_session.post("/v1/relay/take").status_code == 200
    recovery = account(kind=None, destination=user.destination)
    new_session.delete(f"/v1/devices/{device_id}")
    assert recovery.post(path, json={"device_token": proof}).status_code == 403
    assert "binding_hash" not in str(recovery.get("/v1/devices").json())

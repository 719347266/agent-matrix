from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from fastapi.testclient import TestClient
from sqlalchemy import select
from superlist_cloud import auth_routes, security
from superlist_cloud.config import Settings
from superlist_cloud.models import Device, RateBucket, Session, now
from superlist_cloud.common import digest
from test_federated_login import FakeIdentityProvider, begin, finish


def test_sliding_window_passes_two_90_day_boundaries_then_expires(
    app, client, account, monkeypatch
):
    actor = account()
    assert actor.tokens["expires_in"] == 3600
    start = now()
    current = start
    monkeypatch.setattr(security, "now", lambda: current)
    monkeypatch.setattr(auth_routes, "now", lambda: current)
    token = actor.tokens["refresh_token"]
    for day in (89, 178, 267):
        current = start + timedelta(days=day)
        response = client.post("/v1/auth/refresh", json={"refresh_token": token})
        assert response.status_code == 200 and response.json()["expires_in"] == 3600
        replacement = response.json()["refresh_token"]
        assert token != replacement
        token = replacement
        with app.state.sessions() as db:
            session = db.scalar(select(Session).where(Session.user_id == actor.user_id))
            assert session.absolute_expires_at is None
            assert (
                session.refresh_expires_at
                == session.expires_at
                == current + timedelta(days=90)
            )
    current += timedelta(days=90)
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": token}).status_code
        == 401
    )


def test_optional_absolute_cap_clamps_both_tokens(app, client, account, monkeypatch):
    app.state.settings.session_max_days = 14
    actor = account()
    with app.state.sessions() as db:
        session = db.scalar(select(Session).where(Session.user_id == actor.user_id))
        end = session.absolute_expires_at
        assert end == session.refresh_expires_at and now() + timedelta(
            days=13
        ) < end <= now() + timedelta(days=14)
    current = end - timedelta(minutes=15)
    monkeypatch.setattr(auth_routes, "now", lambda: current)
    monkeypatch.setattr(security, "now", lambda: current)
    r = client.post(
        "/v1/auth/refresh", json={"refresh_token": actor.tokens["refresh_token"]}
    )
    assert r.status_code == 200 and r.json()["expires_in"] == 900
    current = end
    assert (
        client.post(
            "/v1/auth/refresh", json={"refresh_token": r.json()["refresh_token"]}
        ).status_code
        == 401
    )


def test_device_proof_and_entitlement_have_independent_deadlines(app, account):
    app.state.settings.trial_days = 14   # 试用比 7 天离线凭证长时，凭证按 7 天；更短的试用由下面单独核对
    actor = account()

    def near_days(expiry, days):
        return abs((expiry - now() - timedelta(days=days)).total_seconds()) < 5

    with app.state.sessions() as db:
        assert near_days(db.get(Device, actor.device["id"]).binding_expires_at, 30)
    result = actor.post("/v1/devices/proof").json()
    assert near_days(
        datetime.fromisoformat(result["expires_at"])
        .astimezone(UTC)
        .replace(tzinfo=None),
        30,
    )
    result = actor.post("/v1/membership/entitlement").json()
    assert near_days(
        datetime.fromisoformat(result["expires_at"])
        .astimezone(UTC)
        .replace(tzinfo=None),
        7,
    )


def test_ip_limit_shared_across_actions_and_resets(app, client):
    assert client.get("/v1/auth/methods").status_code == 200
    key = "login-ip:" + digest("testclient")
    with app.state.sessions.begin() as db:
        bucket = db.get(RateBucket, key)
        assert bucket.count == 1
        bucket.count = 59
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": "x" * 40}).status_code
        == 401
    )
    assert client.get("/v1/auth/methods").status_code == 429
    with TestClient(app, client=("192.0.2.10", 1000)) as other:
        assert other.get("/v1/auth/methods").status_code == 200
    with app.state.sessions.begin() as db:
        db.get(RateBucket, key).started_at -= timedelta(minutes=1)
    assert client.get("/v1/auth/methods").status_code == 200


def test_account_limit_spans_email_refresh_and_ips(app, client, account):
    app.state.settings.otp_interval = 0
    user, other = account(), account()
    key = "login-account:" + user.user_id
    with app.state.sessions.begin() as db:
        db.get(RateBucket, key).count = 299
    assert (
        client.post(
            "/v1/auth/refresh", json={"refresh_token": user.tokens["refresh_token"]}
        ).status_code
        == 200
    )
    with TestClient(app, client=("192.0.2.11", 1000)) as second:
        assert (
            second.post(
                "/v1/auth/email/code", json={"destination": user.destination.upper()}
            ).status_code
            == 429
        )
        assert (
            second.post(
                "/v1/auth/email/code", json={"destination": other.destination}
            ).status_code
            == 200
        )
    with app.state.sessions.begin() as db:
        db.get(RateBucket, key).started_at -= timedelta(hours=1)
    assert (
        client.post(
            "/v1/auth/email/code", json={"destination": user.destination}
        ).status_code
        == 200
    )


def test_oauth_account_charged_after_identity_verification(app, client):
    app.state.identity_providers["dingtalk"] = FakeIdentityProvider("dingtalk")
    r = finish(client, "dingtalk", begin(app, client), token="first-fictional-code")
    assert r.status_code == 200
    key = "login-account:" + r.json()["user_id"]
    with app.state.sessions.begin() as db:
        bucket = db.get(RateBucket, key)
        assert bucket.count == 1
        bucket.count = 299
    flow = begin(app, client)
    assert (
        client.get(
            "/v1/auth/oauth/dingtalk/callback",
            params={"state": flow["state"], "code": "next-fictional-code"},
        ).status_code
        == 200
    )
    assert finish(client, "dingtalk", flow).status_code == 429


def test_pair_limit_serializes_final_slot_and_isolates_devices(app, client, account):
    user = account()
    sibling = account(destination=user.destination)
    path = "/v1/relay/pairs"
    body = {"desktop_fp": "1" * 64}
    assert user.post(path, json=body).status_code == 200
    with app.state.sessions.begin() as db:
        db.get(RateBucket, "pair-device:" + user.device["id"]).count = 29
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(
            pool.map(lambda _: user.post(path, json=body).status_code, range(2))
        ) == [200, 429]
    assert user.post("/v1/auth/qr/create").status_code == 429
    assert sibling.post(path, json=body).status_code == 200


def test_thirtieth_failure_blocks_five_minutes_across_login_actions(app, client):
    for _ in range(30):
        assert (
            client.post(
                "/v1/auth/refresh", json={"refresh_token": "x" * 40}
            ).status_code
            == 401
        )
    assert client.get("/v1/auth/methods").status_code == 429
    key = "ban:ip:" + digest("testclient")
    with app.state.sessions.begin() as db:
        row = db.get(RateBucket, key)
        assert row.count == 30
        row.last_at = now() - timedelta(minutes=4)
    assert client.get("/v1/auth/methods").status_code == 429
    with app.state.sessions.begin() as db:
        db.get(RateBucket, key).last_at = now() - timedelta(minutes=5)
    assert client.get("/v1/auth/methods").status_code == 200


def test_settings_can_override_all_policy_knobs(monkeypatch):
    overrides = {
        "ACCESS_MINUTES": 45,
        "REFRESH_DAYS": 40,
        "SESSION_MAX_DAYS": 365,
        "DEVICE_PROOF_DAYS": 20,
        "AUTH_IP_MINUTE_LIMIT": 70,
        "AUTH_ACCOUNT_HOUR_LIMIT": 400,
        "PAIR_DEVICE_MINUTE_LIMIT": 35,
        "FAILURE_LIMIT": 40,
        "BAN_MINUTES": 10,
    }
    for name, value in overrides.items():
        monkeypatch.setenv("CLOUD_" + name, str(value))
    settings = Settings()
    assert all(
        getattr(settings, name.lower()) == value for name, value in overrides.items()
    )


def test_entitlement_never_outlives_a_short_trial(app, account):
    app.state.settings.trial_days = 3
    actor = account()
    result = actor.post("/v1/membership/entitlement").json()
    end = datetime.fromisoformat(result["expires_at"]).astimezone(UTC).replace(tzinfo=None)
    assert abs((end - now() - timedelta(days=3)).total_seconds()) < 5

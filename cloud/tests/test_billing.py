from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, UTC
from copy import deepcopy
import hmac
import json
import time
import pytest
from sqlalchemy import select
from superlist_cloud.models import Subscription, CreditLedger, now
from superlist_cloud.billing import change_subscription, month_key, shift_period


@pytest.fixture(autouse=True)
def legacy_monthly_credits_mode(app):
    # 验证可配置的按月点数方案；默认独立点数包在 test_allowances.py 验证。
    for name, credits in (("free", 600), ("basic", 6000), ("premium", 30000)):
        app.state.plans[name]["monthly_credits"] = credits


def charge(app, client, user, rid="debit-1", **kwargs):
    app.state.settings.internal_api_key = "fictional-server-only-key-0000000000000000"
    body = json.dumps(
        {
            "user_id": user.user_id,
            "request_id": rid,
            "operation": "chat",
            "provider": "hosted",
            **kwargs,
        }
    ).encode()
    timestamp = str(int(time.time()))
    signature = hmac.digest(
        app.state.settings.internal_api_key.encode(),
        b"v1\nPOST /internal/credits/debit\n" + timestamp.encode() + b"\n" + body,
        "sha256",
    ).hex()
    return client.post(
        "/internal/credits/debit",
        headers={
            "X-Service-Time": timestamp,
            "X-Service-Signature": signature,
            "Content-Type": "application/json",
        },
        content=body,
    )


def test_credits_ledger_idempotency_and_no_tenant_leak(app, client, account):
    a, b = account(plan="free"), account()
    result = charge(app, client, a).json()
    assert result["entry"]["credits"] == 30 and result["balance"]["remaining"] == 570
    assert charge(app, client, a).json()["replayed"] is True
    assert a.get("/v1/credits").json()["used"] == 30
    assert len(a.get("/v1/credits/ledger").json()["entries"]) == 1
    assert b.get("/v1/credits/ledger").json()["entries"] == []
    assert charge(app, client, a, operation="morning_brief").status_code == 409
    assert (
        a.post(
            "/internal/credits/debit",
            json={
                "user_id": b.user_id,
                "request_id": "bad",
                "operation": "chat",
                "provider": "byo",
            },
        ).status_code
        == 401
    )
    assert (
        charge(
            app, client, a, rid="email-1", operation="useful_email_sync", quantity=2
        ).json()["entry"]["credits"]
        == 6
    )


def test_credits_exhaustion_pauses_hosted_ai_only(app, client, account):
    user = account(plan="free")
    assert charge(app, client, user, quantity=20).status_code == 200
    failure = charge(app, client, user, rid="debit-2")
    assert (
        failure.status_code == 409
        and failure.json()["error"]["code"] == "CREDITS_EXHAUSTED"
    )
    own = charge(app, client, user, rid="own-1", provider="byo")
    assert own.json()["entry"]["credits"] == 0
    assert user.post("/v1/relay/take").status_code == 200
    assert user.get("/v1/account").status_code == 200
    assert user.get("/v1/credits").json()["used"] == 600


def test_month_reset_no_rollover_and_yearly_still_monthly(app, client, account):
    user = account(plan="free")
    charge(app, client, user, quantity=10)
    with app.state.sessions.begin() as db:
        entry = db.scalar(
            select(CreditLedger).where(CreditLedger.user_id == user.user_id)
        )
        entry.month = "2000-01"
        db.get(Subscription, user.user_id).billing_interval = "yearly"
    assert user.get("/v1/credits").json()["remaining"] == 600
    assert len(user.get("/v1/credits/ledger?month=2000-01").json()["entries"]) == 1
    assert charge(app, client, user, quantity=10).json()["replayed"] is True
    assert user.get("/v1/credits").json()["used"] == 0
    app.state.settings.billing_timezone = "Asia/Shanghai"
    assert (
        month_key(app.state.settings, datetime(2026, 11, 30, 17, tzinfo=UTC))
        == "2026-12"
    )


def test_concurrent_debits_cannot_overspend(app, client, account):
    user = account(plan="free")
    app.state.plans["free"]["monthly_credits"] = 30
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(
            pool.map(
                lambda n: charge(app, client, user, rid=f"parallel-{n}").status_code,
                range(2),
            )
        )
    assert sorted(statuses) == [200, 409]
    assert user.get("/v1/credits").json()["used"] == 30


def test_config_supports_credit_only_mode_and_unlimited(app, client, account):
    app.state.plans["_billing"]["mode"] = "credits"
    for name in ("free", "basic", "premium"):
        app.state.plans[name]["features"] = deepcopy(
            app.state.plans["premium"]["features"]
        )
        app.state.plans[name]["mobile_operations"] = ["*"]
        app.state.plans[name]["desktop_devices"] = None
        app.state.plans[name]["mobile_devices"] = None
    user = account(plan="free")
    second = account(destination=user.destination)
    mobile = account(kind="mobile", destination=user.destination)
    assert second.post("/v1/relay/take").status_code == 200
    assert mobile.post("/v1/relay/take").status_code == 200
    assert "storage_bytes" not in user.get("/v1/membership").json()["limits"]
    app.state.plans["free"]["features"]["hosted_ai"] = False
    assert charge(app, client, user).status_code == 403
    assert charge(app, client, user, rid="byo", provider="byo").status_code == 200


def test_upgrade_immediate_downgrade_at_period_end(app, account):
    user = account(plan="free")
    with app.state.sessions.begin() as db:
        subscription = db.get(Subscription, user.user_id)
        change_subscription(subscription, app.state.plans, "premium", "apple", "yearly")
    current = user.get("/v1/membership").json()
    assert (
        current["plan"] == "premium"
        and current["subscription"]["billing_interval"] == "yearly"
    )
    with app.state.sessions.begin() as db:
        subscription = db.get(Subscription, user.user_id)
        end = subscription.period_ends_at
        change_subscription(subscription, app.state.plans, "basic", "apple", "monthly")
        assert subscription.scheduled_at == end
    current = user.get("/v1/membership").json()
    assert (
        current["plan"] == "premium"
        and current["subscription"]["scheduled_plan"] == "basic"
    )
    with app.state.sessions.begin() as db:
        subscription = db.get(Subscription, user.user_id)
        subscription.scheduled_at = now() - timedelta(seconds=1)
    assert user.get("/v1/membership").json()["plan"] == "basic"


def test_cancel_at_end_and_upgrade_clears_schedule(app, account):
    user = account()
    with app.state.sessions.begin() as db:
        subscription = db.get(Subscription, user.user_id)
        change_subscription(
            subscription, app.state.plans, "free", "website", "monthly", cancel=True
        )
    assert (
        user.get("/v1/membership").json()["subscription"]["cancel_at_period_end"]
        is True
    )
    assert user.get("/v1/membership").json()["plan"] == "premium"
    with app.state.sessions.begin() as db:
        subscription = db.get(Subscription, user.user_id)
        subscription.scheduled_at = now() - timedelta(seconds=1)
    assert user.get("/v1/membership").json()["plan"] == "free"
    with app.state.sessions.begin() as db:
        subscription = db.get(Subscription, user.user_id)
        change_subscription(
            subscription, app.state.plans, "premium", "website", "monthly"
        )
        assert subscription.scheduled_at is None
    assert user.get("/v1/membership").json()["plan"] == "premium"


def test_calendar_month_and_annual_discount(app):
    assert shift_period(datetime(2026, 1, 31), "monthly") == datetime(2026, 2, 28)
    assert shift_period(datetime(2024, 2, 29), "yearly") == datetime(2025, 2, 28)
    assert app.state.plans["_billing"]["annual_price_multiplier"] == 0.8


def test_internal_debit_expiry_and_body_integrity(app, client, account):
    user = account()
    key = "fictional-signed-internal-credits-key-abcdef"
    app.state.settings.internal_api_key = key
    body = json.dumps(
        {
            "user_id": user.user_id,
            "request_id": "private-charge",
            "provider": "byo",
            "operation": "chat",
        }
    ).encode()
    for age, content, status in (
        (61, body, 401),
        (0, body + b" ", 401),
        (0, body, 200),
    ):
        timestamp = str(int(time.time()) - age)
        signature = hmac.digest(
            key.encode(),
            b"v1\nPOST /internal/credits/debit\n" + timestamp.encode() + b"\n" + body,
            "sha256",
        ).hex()
        response = client.post(
            "/internal/credits/debit",
            content=content,
            headers={
                "Content-Type": "application/json",
                "X-Service-Time": timestamp,
                "X-Service-Signature": signature,
            },
        )
        assert response.status_code == status

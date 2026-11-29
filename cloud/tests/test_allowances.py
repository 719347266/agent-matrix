import hmac

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from sqlalchemy import select
from superlist_cloud.models import Subscription, MeetingClaim, CreditGrant, now
from superlist_cloud.billing import grant_credits
from test_billing import charge


def identifier(value):
    return hmac.digest(b"fictional-pc-only-user-key", value.encode(), "sha256").hex()


def grant(app, user, credits, rid="package-1", **kwargs):
    with app.state.sessions.begin() as db:
        from superlist_cloud.models import User

        actor = db.scalar(select(User).where(User.id == user.user_id).with_for_update())
        return grant_credits(
            db,
            actor,
            app.state.settings,
            app.state.plans,
            request_id=rid,
            credits=credits,
            channel="admin",
            **kwargs,
        )


def test_latest_default_plans_all_features_open(app, account):
    for name, expected in [
        ("free", (2, False, 30)),
        ("pro", (None, True, None)),
    ]:
        plan = app.state.plans[name]
        assert (
            plan["max_sources"],
            plan["wechat_allowed"],
            plan["monthly_auto_items"],
        ) == expected
        assert plan["wechat_conversations"] is None and plan["monthly_meetings"] is None, "旧按渠道额度不再对外"
        assert plan["desktop_devices"] is plan["mobile_devices"] is None
        assert plan["monthly_credits"] == 0 and plan["mobile_operations"] == ["*"]
        assert all(plan["features"].values())
    desktop = account(plan="free")
    mobile = account(kind="mobile", destination=desktop.destination)
    assert mobile.post("/v1/relay/take").status_code == 200
    assert (
        mobile.put(
            "/v1/push/token", json={"provider": "fcm", "token": "fictional-push-token"}
        ).status_code
        == 200
    )
    assert app.state.plans["pro"]["price_cny_monthly"] == 29 and app.state.plans["pro"]["price_cny_yearly"] == 199
    assert app.state.plans["basic"] is app.state.plans["pro"] is app.state.plans["premium"], "旧档位并入 Pro"


def test_wechat_limit_idempotency_and_tenant_isolation(app, account):
    app.state.plans["free"]["wechat_conversations"] = 5   # 旧按会话额度机制仍保留（默认不限），这里显式打开来验证
    a, b = account(plan="free"), account(plan="free")
    for n in range(5):
        response = a.post(
            "/v1/quotas/wechat",
            json={"conversation_hmac": identifier(f"fictional-room-{n}@chatroom")},
        )
        assert response.status_code == 200
        if n == 3:
            assert any(
                w["resource"] == "wechat_conversations"
                for w in response.json()["warnings"]
            )
    assert (
        a.post(
            "/v1/quotas/wechat",
            json={"conversation_hmac": identifier("fictional-room-0@chatroom")},
        ).json()["used"]
        == 5
    )
    assert (
        a.post(
            "/v1/quotas/wechat",
            json={"conversation_hmac": identifier("fictional-room-extra")},
        ).json()["error"]["code"]
        == "WECHAT_LIMIT"
    )
    assert b.get("/v1/quotas/wechat").json()["conversations"] == []
    assert (
        b.delete(
            "/v1/quotas/wechat/" + identifier("fictional-room-0@chatroom")
        ).status_code
        == 404
    )
    assert (
        a.delete(
            "/v1/quotas/wechat/" + identifier("fictional-room-0@chatroom")
        ).status_code
        == 200
    )
    assert (
        a.post(
            "/v1/quotas/wechat",
            json={"conversation_hmac": identifier("fictional-room-extra")},
        ).status_code
        == 200
    )


def test_wechat_downgrade_requires_user_selection_not_auto_removal(app, account):
    app.state.plans["free"]["wechat_conversations"] = 5
    user = account()
    for n in range(6):
        user.post(
            "/v1/quotas/wechat",
            json={"conversation_hmac": identifier(f"fictional-room-{n}")},
        )
    with app.state.sessions.begin() as db:
        db.get(Subscription, user.user_id).plan = "free"
    state = user.get("/v1/quotas/wechat").json()
    assert len(state["conversations"]) == 6 and state["selection_required"] is True
    assert not any(c["allowed_to_read"] for c in state["conversations"])
    assert (
        user.post(
            "/v1/quotas/wechat",
            json={"conversation_hmac": identifier("fictional-room-1")},
        ).status_code
        == 409
    )
    mobile = account(kind="mobile", destination=user.destination)
    assert (
        mobile.delete("/v1/quotas/wechat/" + identifier("fictional-room-5")).json()[
            "selection_required"
        ]
        is False
    )
    assert user.get("/v1/quotas/wechat").json()["used"] == 5


def test_meetings_monthly_limit_retry_and_reset(app, account):
    app.state.plans["free"]["monthly_meetings"] = 10
    user, other = account(plan="free"), account(plan="free")
    for n in range(10):
        response = user.post(
            "/v1/quotas/meetings/claim",
            json={"meeting_hmac": identifier(f"fictional-meeting-{n}")},
        )
        assert response.status_code == 200
        if n == 7:
            assert any(
                w["resource"] == "monthly_meetings"
                for w in response.json()["quota"]["warnings"]
            )
    response = user.post(
        "/v1/quotas/meetings/claim",
        json={"meeting_hmac": identifier("fictional-meeting-pending")},
    )
    assert (
        response.status_code == 409
        and response.json()["error"]["code"] == "MEETING_LIMIT"
    )
    assert (
        user.post(
            "/v1/quotas/meetings/claim",
            json={"meeting_hmac": identifier("fictional-meeting-0")},
        ).json()["replayed"]
        is True
    )
    assert other.get("/v1/quotas/meetings").json()["used"] == 0
    with app.state.sessions.begin() as db:
        for claim in db.scalars(
            select(MeetingClaim).where(MeetingClaim.user_id == user.user_id)
        ):
            claim.month = "2000-01"
    assert user.get("/v1/quotas/meetings").json()["remaining"] == 10
    assert (
        user.post(
            "/v1/quotas/meetings/claim",
            json={"meeting_hmac": identifier("fictional-meeting-pending")},
        ).status_code
        == 200
    )
    assert (
        user.post(
            "/v1/quotas/meetings/claim",
            json={"meeting_hmac": identifier("fictional-meeting-0")},
        ).json()["claimed_month"]
        == "2000-01"
    )


def test_meeting_and_wechat_concurrency_respect_limits(app, account):
    user = account(plan="free")
    app.state.plans["free"]["monthly_meetings"] = 1
    app.state.plans["free"]["wechat_conversations"] = 1
    for path, key in [
        ("meetings/claim", "meeting_hmac"),
        ("wechat", "conversation_hmac"),
    ]:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    lambda n: (
                        user.post(
                            "/v1/quotas/" + path,
                            json={key: identifier(f"fictional-{n}")},
                        ).status_code
                    ),
                    range(2),
                )
            )
        assert sorted(results) == [200, 409]


def test_independent_packages_stack_expire_and_deduct_earliest_first(
    app, client, account
):
    user, other = account(plan="free"), account()
    assert charge(app, client, user).status_code == 409
    assert (
        charge(app, client, user, rid="byo", provider="byo", quantity=1000000).json()[
            "entry"
        ]["credits"]
        == 0
    )
    first = grant(app, user, 30, expires_at=now() + timedelta(hours=1))
    second = grant(app, user, 60, rid="package-2", permanent=True)
    assert user.get("/v1/credits").json()["remaining"] == 90
    assert len(user.get("/v1/credits/packages").json()["packages"]) == 2
    assert other.get("/v1/credits/packages").json()["packages"] == []
    assert charge(app, client, user).json()["balance"]["remaining"] == 60
    with app.state.sessions() as db:
        assert db.get(CreditGrant, first["grant"]["id"]).remaining == 0
        assert db.get(CreditGrant, second["grant"]["id"]).remaining == 60
    assert grant(app, user, 60, rid="package-2", permanent=True)["replayed"] is True
    assert user.get("/v1/credits").json()["remaining"] == 60
    with app.state.sessions.begin() as db:
        db.get(CreditGrant, second["grant"]["id"]).expires_at = now() - timedelta(
            seconds=1
        )
    assert user.get("/v1/credits").json()["remaining"] == 0
    assert user.post("/v1/relay/take").status_code == 200


def test_package_grant_defaults_to_month_end_and_warning(app, client, account):
    user = account(plan="free")
    package = grant(app, user, 150)
    assert package["grant"]["expires_at"] is not None
    response = charge(app, client, user, quantity=4)
    assert response.json()["balance"]["remaining"] == 30
    assert any(w["resource"] == "monthly_credits" for w in response.json()["warnings"])
    assert charge(app, client, user, rid="extra", quantity=2).status_code == 409


def test_parallel_packages_debit_cannot_overspend(app, client, account):
    user = account(plan="free")
    grant(app, user, 30)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda n: (
                    charge(app, client, user, rid=f"parallel-package-{n}").status_code
                ),
                range(2),
            )
        )
    assert sorted(results) == [200, 409]
    assert user.get("/v1/credits").json()["remaining"] == 0

from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import select, func
from superlist_cloud.models import QRLogin, Device, now
from conftest import Account


def create(desktop):
    response = desktop.post("/v1/auth/qr/create")
    assert response.status_code == 200, response.text
    return response.json()


def scan(client, qr):
    response = client.post(
        "/v1/auth/qr/scan",
        json={"qr_token": qr["qr_payload"]["qr_token"], "device_name": "虚构扫码手机"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_qr_full_flow_desktop_confirms_mobile_own_session(account, client):
    desktop = account()
    qr = create(desktop)
    phone = scan(client, qr)
    assert (
        client.post(
            "/v1/auth/qr/redeem", json={"scan_token": phone["scan_token"]}
        ).status_code
        == 409
    )
    assert (
        desktop.post(
            f"/v1/auth/qr/{qr['id']}/confirm",
            json={
                "confirmation_code": "999999"
                if phone["confirmation_code"] != "999999"
                else "000000"
            },
        ).status_code
        == 409
    )
    state = desktop.get(f"/v1/auth/qr/{qr['id']}").json()
    assert (
        state["confirmation_code"] == phone["confirmation_code"]
        and state["device_name"] == "虚构扫码手机"
    )
    assert "scan_token" not in state
    assert (
        desktop.post(
            f"/v1/auth/qr/{qr['id']}/confirm",
            json={"confirmation_code": phone["confirmation_code"]},
        ).status_code
        == 200
    )
    result = client.post("/v1/auth/qr/redeem", json={"scan_token": phone["scan_token"]})
    assert result.status_code == 200, result.text
    mobile = Account(client, result.json(), "fictional")
    assert (
        mobile.user_id == desktop.user_id
        and mobile.tokens["access_token"] != desktop.tokens["access_token"]
    )
    assert mobile.tokens["device_id"] != desktop.device["id"]
    assert mobile.post("/v1/devices/heartbeat").json()["kind"] == "mobile"
    assert mobile.push().json()["results"][0]["status"] == "accepted"
    assert (
        client.post(
            "/v1/auth/qr/redeem", json={"scan_token": phone["scan_token"]}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/v1/auth/qr/scan",
            json={"qr_token": qr["qr_payload"]["qr_token"], "device_name": "重复扫码"},
        ).status_code
        == 409
    )
    mobile.post("/v1/auth/logout")
    assert desktop.get("/v1/account").status_code == 200


def test_qr_foreign_account_same_account_other_desktop_cannot_confirm(account, client):
    desktop = account()
    foreign = account()
    other_desktop = account(destination=desktop.destination)
    mobile = account(kind="mobile", destination=desktop.destination)
    qr, body = create(desktop), None
    phone = scan(client, qr)
    body = {"confirmation_code": phone["confirmation_code"]}
    assert foreign.get(f"/v1/auth/qr/{qr['id']}").status_code == 404
    assert foreign.post(f"/v1/auth/qr/{qr['id']}/confirm", json=body).status_code == 404
    assert foreign.post(f"/v1/auth/qr/{qr['id']}/cancel").status_code == 404
    assert (
        other_desktop.post(f"/v1/auth/qr/{qr['id']}/confirm", json=body).status_code
        == 403
    )
    assert mobile.post("/v1/auth/qr/create").status_code == 403
    assert (
        client.post(
            "/v1/auth/qr/redeem", json={"scan_token": qr["qr_payload"]["qr_token"]}
        ).status_code
        == 401
    )


def test_qr_cancel_expiry_and_desktop_revocation(app, account, client):
    desktop = account()
    qr = create(desktop)
    phone = scan(client, qr)
    assert desktop.post(f"/v1/auth/qr/{qr['id']}/cancel").status_code == 200
    assert (
        client.post(
            "/v1/auth/qr/redeem", json={"scan_token": phone["scan_token"]}
        ).status_code
        == 409
    )
    expired = create(desktop)
    with app.state.sessions.begin() as db:
        db.get(QRLogin, expired["id"]).expires_at = now() - timedelta(seconds=1)
    assert (
        client.post(
            "/v1/auth/qr/scan",
            json={
                "qr_token": expired["qr_payload"]["qr_token"],
                "device_name": "过期手机",
            },
        ).status_code
        == 409
    )
    qr = create(desktop)
    phone = scan(client, qr)
    desktop.post(
        f"/v1/auth/qr/{qr['id']}/confirm",
        json={"confirmation_code": phone["confirmation_code"]},
    )
    desktop.delete("/v1/devices/" + desktop.device["id"])
    assert (
        client.post(
            "/v1/auth/qr/redeem", json={"scan_token": phone["scan_token"]}
        ).status_code
        == 401
    )


def test_qr_parallel_redemption_only_one_mobile(app, account, client):
    desktop = account()
    qr = create(desktop)
    phone = scan(client, qr)
    desktop.post(
        f"/v1/auth/qr/{qr['id']}/confirm",
        json={"confirmation_code": phone["confirmation_code"]},
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(
            pool.map(
                lambda _: (
                    client.post(
                        "/v1/auth/qr/redeem", json={"scan_token": phone["scan_token"]}
                    ).status_code
                ),
                range(2),
            )
        )
    assert sorted(statuses) == [200, 409]
    with app.state.sessions() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(Device)
                .where(Device.user_id == desktop.user_id, Device.kind == "mobile")
            )
            == 1
        )


def test_qr_mobile_quota_checked_at_redemption(app, account, client):
    desktop = account(plan="free")
    app.state.plans["free"]["mobile_devices"] = 0
    qr = create(desktop)
    phone = scan(client, qr)
    desktop.post(
        f"/v1/auth/qr/{qr['id']}/confirm",
        json={"confirmation_code": phone["confirmation_code"]},
    )
    assert (
        client.post(
            "/v1/auth/qr/redeem", json={"scan_token": phone["scan_token"]}
        ).status_code
        == 409
    )

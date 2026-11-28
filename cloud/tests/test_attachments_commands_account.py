import io
import json
import zipfile
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import select, func
from superlist_cloud.models import (
    Attachment,
    Command,
    User,
    Session,
    Record,
    Change,
    Device,
    PushToken,
    Subscription,
    Mutation,
    OTP,
    CreditLedger,
    CreditGrant,
    CreditAllocation,
    WechatAllowance,
    MeetingClaim,
    now,
)
from superlist_cloud.maintenance import maintain


def upload(user, data=b"fictional document"):
    response = user.post(
        "/v1/attachments",
        json={
            "filename": "虚构附件.txt",
            "size_bytes": len(data),
            "content_type": "text/plain",
        },
    )
    assert response.status_code == 200, response.text
    aid = response.json()["attachment"]["id"]
    assert user.put(f"/v1/attachments/{aid}/upload", content=data).status_code == 200
    assert user.post(f"/v1/attachments/{aid}/complete").status_code == 200
    return aid


def command(mobile, desktop, request_id="request-1"):
    response = mobile.post(
        "/v1/commands",
        json={
            "request_id": request_id,
            "target_device_id": desktop.device["id"],
            "action": "chat",
            "payload": {"text": "虚构问题"},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_attachment_lifecycle_accounting_and_cross_user(account):
    a, b = account(), account()
    aid = upload(a)
    assert a.get(f"/v1/attachments/{aid}/download").content == b"fictional document"
    assert a.get("/v1/membership").json()["usage"]["attachments_bytes"] == len(
        b"fictional document"
    )
    for method, path in [
        ("GET", "download"),
        ("PUT", "upload"),
        ("POST", "complete"),
        ("POST", "restore"),
    ]:
        assert b.request(method, f"/v1/attachments/{aid}/{path}").status_code == 404
    assert b.delete(f"/v1/attachments/{aid}").status_code == 404
    assert b.get("/v1/attachments").json()["attachments"] == []
    assert (
        b.push(content={"title": "虚构事项", "attachment_ids": [aid]}).json()[
            "results"
        ][0]["error"]["code"]
        == "ATTACHMENT_INVALID"
    )
    assert (
        a.push(content={"title": "虚构事项", "attachment_ids": [aid]}).json()[
            "results"
        ][0]["status"]
        == "accepted"
    )
    assert a.delete(f"/v1/attachments/{aid}").status_code == 200
    assert a.get(f"/v1/attachments/{aid}/download").status_code == 404
    assert a.post(f"/v1/attachments/{aid}/restore").status_code == 200
    assert (
        a.put(f"/v1/attachments/{aid}/upload", content=b"replaced").status_code == 409
    )


def test_reservations_prevent_concurrent_quota_overrun(app, account):
    user = account(plan="free")
    app.state.plans["free"]["storage_bytes"] = 100
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: (
                    user.post(
                        "/v1/attachments",
                        json={"filename": "虚构.txt", "size_bytes": 60},
                    ).status_code
                ),
                range(2),
            )
        )
    assert sorted(results) == [200, 409]
    assert user.get("/v1/membership").json()["usage"]["storage_bytes"] == 60


def test_attachment_size_expiry_and_cleanup(app, account):
    user = account(plan="free")
    aid = user.post(
        "/v1/attachments", json={"filename": "虚构.txt", "size_bytes": 4}
    ).json()["attachment"]["id"]
    assert (
        user.put(f"/v1/attachments/{aid}/upload", content=b"too-long").status_code
        == 400
    )
    assert user.post(f"/v1/attachments/{aid}/complete").status_code == 409
    with app.state.sessions.begin() as db:
        db.get(Attachment, aid).expires_at = now() - timedelta(seconds=1)
    assert user.put(f"/v1/attachments/{aid}/upload", content=b"test").status_code == 409
    assert user.get("/v1/membership").json()["usage"]["attachments_bytes"] == 0
    assert (
        maintain(app.state.sessions, app.state.storage, app.state.plans)[
            "purged_attachments"
        ]
        == 1
    )
    other = upload(user)
    user.delete(f"/v1/attachments/{other}")
    with app.state.sessions.begin() as db:
        db.get(Attachment, other).deleted_at = now() - timedelta(days=8)
    assert user.post(f"/v1/attachments/{other}/restore").status_code == 409
    assert (
        maintain(app.state.sessions, app.state.storage, app.state.plans)[
            "purged_attachments"
        ]
        == 1
    )


def test_attachment_path_and_size_guards(app, account):
    user = account()
    assert (
        user.post(
            "/v1/attachments", json={"filename": "../escape", "size_bytes": 1}
        ).status_code
        == 422
    )
    assert (
        user.post(
            "/v1/attachments",
            json={
                "filename": "虚构.bin",
                "size_bytes": app.state.settings.max_upload_bytes + 1,
            },
        ).status_code
        == 413
    )
    with pytest.raises(ValueError):
        app.state.storage.path("../outside")


def test_command_offline_queue_claim_progress_result_and_isolation(app, account):
    desktop = account()
    mobile = account(kind="mobile", destination=desktop.destination)
    outsider = account()
    wrong_desktop = account(destination=desktop.destination)
    with app.state.sessions.begin() as db:
        db.get(Device, desktop.device["id"]).last_seen = now() - timedelta(hours=1)
    cmd = command(mobile, desktop)
    assert cmd["status"] == "queued"
    assert command(mobile, desktop)["id"] == cmd["id"]
    assert outsider.get(f"/v1/commands/{cmd['id']}").status_code == 404
    assert outsider.post(f"/v1/commands/{cmd['id']}/cancel").status_code == 404
    assert wrong_desktop.post("/v1/commands/claim").json()["command"] is None
    claimed = desktop.post("/v1/commands/claim").json()
    assert claimed["command"]["id"] == cmd["id"]
    report = {
        "lease_token": claimed["lease_token"],
        "status": "running",
        "progress": 40,
    }
    assert (
        outsider.post(f"/v1/commands/{cmd['id']}/report", json=report).status_code
        == 404
    )
    assert (
        wrong_desktop.post(f"/v1/commands/{cmd['id']}/report", json=report).status_code
        == 403
    )
    assert (
        desktop.post(f"/v1/commands/{cmd['id']}/report", json=report).json()["progress"]
        == 40
    )
    assert (
        desktop.post(
            f"/v1/commands/{cmd['id']}/report",
            json={**report, "status": "succeeded", "result": "虚构结果"},
        ).json()["progress"]
        == 100
    )
    assert mobile.get(f"/v1/commands/{cmd['id']}").json()["result"] == "虚构结果"


def test_command_cancel_expiry_and_lease_reassignment(app, account):
    desktop = account()
    mobile = account(kind="mobile", destination=desktop.destination)
    cmd = command(mobile, desktop)
    first = desktop.post("/v1/commands/claim").json()
    with app.state.sessions.begin() as db:
        db.get(Command, cmd["id"]).lease_until = now() - timedelta(seconds=1)
    second = desktop.post("/v1/commands/claim").json()
    assert first["lease_token"] != second["lease_token"]
    report = {"lease_token": first["lease_token"], "status": "succeeded"}
    assert (
        desktop.post(f"/v1/commands/{cmd['id']}/report", json=report).status_code == 409
    )
    assert (
        mobile.post(f"/v1/commands/{cmd['id']}/cancel").json()["status"] == "cancelled"
    )
    assert (
        desktop.post(
            f"/v1/commands/{cmd['id']}/report",
            json={**report, "lease_token": second["lease_token"]},
        ).status_code
        == 409
    )
    expiring = command(mobile, desktop, "request-2")
    with app.state.sessions.begin() as db:
        db.get(Command, expiring["id"]).expires_at = now() - timedelta(seconds=1)
    assert desktop.post("/v1/commands/claim").json()["command"] is None
    assert mobile.get(f"/v1/commands/{expiring['id']}").json()["status"] == "expired"


def test_parallel_command_claim_only_one_lease(account):
    desktop = account()
    mobile = account(kind="mobile", destination=desktop.destination)
    command(mobile, desktop)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: desktop.post("/v1/commands/claim").json()["command"], range(2)
            )
        )
    assert sum(c is not None for c in results) == 1


def test_push_registration_log_adapter_and_permissions(app, account):
    user = account(kind="mobile")
    response = user.put(
        "/v1/push/token",
        json={"provider": "apns", "token": "fictional-device-push-token"},
    )
    assert response.status_code == 200
    assert user.post("/v1/push/test").status_code == 200
    assert app.state.push_sender.calls[0][:2] == ("apns", "fictional-device-push-token")
    outsider = account(kind="mobile")
    assert outsider.post("/v1/push/test").status_code == 404
    assert outsider.delete("/v1/push/token").status_code == 200
    assert user.post("/v1/push/test").status_code == 200
    user.delete("/v1/push/token")
    assert user.post("/v1/push/test").status_code == 404
    app.state.plans["free"]["features"]["push"] = False
    free = account(kind="mobile", plan="free")
    assert (
        free.put(
            "/v1/push/token", json={"provider": "fcm", "token": "fictional-token"}
        ).status_code
        == 403
    )


def test_export_is_complete_and_tenant_isolated(account):
    a, b = account(), account()
    a.push(content={"title": "只有虚构甲的数据"})
    b.push(content={"title": "只有虚构乙的数据"})
    aid = upload(a)
    response = a.get("/v1/account/export")
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        data = json.loads(archive.read("data.json"))
        assert data["account"]["id"] == a.user_id
        assert data["records"][0]["content"]["title"] == "只有虚构甲的数据"
        assert b.user_id not in json.dumps(data)
        assert "refresh_token" not in json.dumps(data)
        assert archive.read("attachments/" + aid) == b"fictional document"


def test_deletion_cooling_cancel_and_final_purge(app, account):
    user, survivor = account(), account()
    user.push()
    user.post("/v1/quotas/wechat", json={"conversation_id": "fictional-delete-room"})
    user.post(
        "/v1/quotas/meetings/claim", json={"meeting_id": "fictional-delete-meeting"}
    )
    from superlist_cloud.billing import grant_credits, debit

    with app.state.sessions.begin() as db:
        actor = db.get(User, user.user_id)
        grant_credits(
            db,
            actor,
            app.state.settings,
            app.state.plans,
            request_id="delete-package",
            credits=100,
            channel="admin",
        )
        debit(
            db,
            actor,
            app.state.plans["premium"],
            app.state.plans,
            app.state.settings,
            request_id="delete-debit",
            operation="chat",
            provider="hosted",
            quantity=1,
        )
    aid = upload(user)
    request = {"confirmation": "确认注销超级清单账号"}
    first = user.post("/v1/account/deletion", json=request).json()
    assert (
        user.post("/v1/account/deletion", json=request).json()["deletion_at"]
        == first["deletion_at"]
    )
    assert user.push("item-2").status_code == 403
    assert user.get("/v1/account/export").status_code == 200
    assert user.delete("/v1/account/deletion").status_code == 200
    assert user.push("item-2").json()["results"][0]["status"] == "accepted"
    user.post("/v1/account/deletion", json=request)
    with app.state.sessions.begin() as db:
        db.get(User, user.user_id).deletion_at = now() - timedelta(seconds=1)
        key = db.get(Attachment, aid).object_key
    assert user.delete("/v1/account/deletion").status_code == 403
    assert (
        maintain(app.state.sessions, app.state.storage, app.state.plans)[
            "deleted_accounts"
        ]
        == 1
    )
    assert not app.state.storage.path(key).exists()
    assert user.get("/v1/account").status_code == 401
    assert survivor.get("/v1/account").status_code == 200
    with app.state.sessions() as db:
        assert db.get(User, user.user_id) is None
        for model in (
            Session,
            Record,
            Change,
            Device,
            Attachment,
            Subscription,
            Mutation,
            Command,
            PushToken,
            CreditLedger,
            CreditGrant,
            CreditAllocation,
            WechatAllowance,
            MeetingClaim,
        ):
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.user_id == user.user_id)
                )
                == 0
            )
        assert (
            db.scalar(
                select(func.count())
                .select_from(OTP)
                .where(OTP.identity == user.destination)
            )
            == 0
        )


def test_account_cleanup_waits_for_object_storage_and_retries(
    app, account, monkeypatch
):
    user = account()
    aid = upload(user)
    user.post("/v1/account/deletion", json={"confirmation": "确认注销超级清单账号"})
    with app.state.sessions.begin() as db:
        db.get(User, user.user_id).deletion_at = now() - timedelta(seconds=1)
    original = app.state.storage.delete

    def unavailable(key):
        raise OSError("虚构存储故障")

    monkeypatch.setattr(app.state.storage, "delete", unavailable)
    with pytest.raises(OSError):
        maintain(app.state.sessions, app.state.storage, app.state.plans)
    with app.state.sessions() as db:
        assert db.get(User, user.user_id) is not None
        assert db.get(Attachment, aid) is not None
    monkeypatch.setattr(app.state.storage, "delete", original)
    assert (
        maintain(app.state.sessions, app.state.storage, app.state.plans)[
            "deleted_accounts"
        ]
        == 1
    )

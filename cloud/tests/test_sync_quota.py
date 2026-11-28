from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import jwt
import pytest
from superlist_cloud.models import Record, Subscription, Change, now
from superlist_cloud.maintenance import maintain


def test_sync_all_types_pagination_and_tenant_isolation(account):
    a, b = account(), account()
    for rid, kind, content in [
        ("person-1", "person", {"name": "虚构甲"}),
        ("project-1", "project", {"name": "虚构项目"}),
        (
            "item-1",
            "item",
            {
                "title": "虚构事项",
                "person_ids": ["person-1"],
                "project_id": "project-1",
            },
        ),
        (
            "message-1",
            "message",
            {
                "conversation_id": "chat-1",
                "role": "user",
                "text": "虚构对话",
                "item_id": "item-1",
            },
        ),
        ("deliverable-1", "deliverable", {"title": "虚构交付物", "item_id": "item-1"}),
    ]:
        response = a.push(rid, content=content, kind=kind)
        assert response.status_code == 200, response.text
        assert response.json()["results"][0]["status"] == "accepted", response.text
    cursor, ids = 0, []
    while True:
        page = a.get(f"/v1/sync/pull?cursor={cursor}&limit=2").json()
        ids.extend(c["record"]["id"] for c in page["changes"])
        cursor = page["next_cursor"]
        if not page["has_more"]:
            break
    assert len(ids) == 5 and cursor == 5
    assert b.get("/v1/sync/pull").json()["changes"] == []
    assert b.get("/v1/records/item-1").status_code == 404
    assert b.get("/v1/records/item-1/history").status_code == 404
    assert b.push("item-1", version=1).json()["results"][0]["status"] == "conflict"
    assert b.push("item-1").json()["results"][0]["status"] == "accepted"
    assert a.get("/v1/records/item-1").json()["content"]["title"] == "虚构事项"


def test_conflict_idempotency_and_batch_partial(account):
    user = account()
    response = user.push(mutation="stable-id")
    first = response.json()["results"][0]
    assert first["version"] == 1
    assert user.push(mutation="stable-id").json()["results"][0]["replayed"] is True
    conflict = user.push().json()["results"][0]
    assert conflict["status"] == "conflict" and conflict["current"]["version"] == 1
    reused = user.push(
        content={"title": "另一个虚构事项"}, mutation="stable-id"
    ).json()["results"][0]
    assert reused["error"]["code"] == "MUTATION_REUSED"
    batch = user.post(
        "/v1/sync/push",
        json={
            "changes": [
                {
                    "mutation_id": "batch-1",
                    "id": "item-1",
                    "kind": "item",
                    "base_version": 0,
                    "content": {"title": "冲突"},
                },
                {
                    "mutation_id": "batch-2",
                    "id": "item-2",
                    "kind": "item",
                    "base_version": 0,
                    "content": {"title": "成功"},
                },
            ]
        },
    ).json()
    assert [r["status"] for r in batch["results"]] == ["conflict", "accepted"]
    assert batch["cursor"] == 2


def test_parallel_updates_never_silently_overwrite(account):
    user = account()
    user.push()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda n: user.push(
                    version=1, content={"title": f"虚构版本{n}"}
                ).json()["results"][0]["status"],
                range(2),
            )
        )
    assert sorted(results) == ["accepted", "conflict"]
    assert user.get("/v1/records/item-1").json()["version"] == 2


def test_delete_restore_expiry_and_history(app, account):
    user = account(plan="free")
    user.push()
    assert (
        user.push(version=1, op="delete").json()["results"][0]["status"] == "accepted"
    )
    assert user.get("/v1/records/item-1").json()["deleted"] is True
    assert (
        user.push(version=2).json()["results"][0]["error"]["code"] == "RESTORE_REQUIRED"
    )
    assert user.push(version=2, op="restore").json()["results"][0]["version"] == 3
    user.push(version=3, op="delete")
    with app.state.sessions.begin() as db:
        db.get(Record, (user.user_id, "item-1")).deleted_at = now() - timedelta(days=8)
    assert (
        user.push(version=4, op="restore").json()["results"][0]["error"]["code"]
        == "RECOVERY_EXPIRED"
    )
    assert len(user.get("/v1/records/item-1/history").json()["changes"]) == 4


def test_storage_warning_and_no_deletion_on_overquota(app, account):
    user = account(plan="free")
    user.push()
    used = user.get("/v1/membership").json()["usage"]["storage_bytes"]
    app.state.plans["free"]["storage_bytes"] = int(used / 0.85)
    assert any(
        w["resource"] == "storage_bytes"
        for w in user.get("/v1/membership").json()["warnings"]
    )
    result = user.push("item-2").json()["results"][0]
    assert result["error"]["code"] == "STORAGE_LIMIT"
    app.state.plans["free"]["storage_bytes"] = used - 1
    assert user.get("/v1/records/item-1").json()["read_only"] is True
    assert (
        user.push(version=1).json()["results"][0]["error"]["code"] == "RECORD_READ_ONLY"
    )
    assert user.get("/v1/account/export").status_code == 200
    assert (
        user.push(version=1, op="delete").json()["results"][0]["status"] == "accepted"
    )


def test_source_limit_and_mobile_permissions(app, account):
    app.state.plans["free"]["sources"] = 2
    app.state.plans["free"]["mobile_operations"] = ["read", "complete", "reschedule"]
    user = account(plan="free")
    for n in range(2):
        assert (
            user.push(
                f"item-{n}", content={"title": "虚构事项", "source": f"source{n}"}
            ).json()["results"][0]["status"]
            == "accepted"
        )
    assert (
        user.push("item-3", content={"title": "虚构事项", "source": "source3"}).json()[
            "results"
        ][0]["error"]["code"]
        == "SOURCE_LIMIT"
    )
    mobile = account(kind="mobile", destination=user.destination)
    assert (
        mobile.push("item-4").json()["results"][0]["error"]["code"] == "PLAN_OPERATION"
    )
    content = user.get("/v1/records/item-0").json()["content"]
    assert (
        mobile.push("item-0", 1, {**content, "status": "done"}).json()["results"][0][
            "status"
        ]
        == "accepted"
    )
    content["status"] = "done"
    assert (
        mobile.push("item-0", 2, {**content, "due_at": "2026-12-01T08:00:00Z"}).json()[
            "results"
        ][0]["status"]
        == "accepted"
    )
    assert (
        mobile.push("item-0", 3, {**content, "title": "不能改标题"}).json()["results"][
            0
        ]["error"]["code"]
        == "PLAN_OPERATION"
    )


@pytest.mark.parametrize(
    "content",
    [
        {"title": "虚构事项", "wechat_key": "secret"},
        {"title": "api_token=not-a-real-token"},
    ],
)
def test_credentials_rejected(account, content):
    assert account().push(content=content).status_code == 422


def test_foreign_reference_rejected(account):
    a, b = account(), account()
    a.push("project-1", kind="project", content={"name": "虚构项目"})
    response = b.push(content={"title": "虚构事项", "project_id": "project-1"})
    assert response.json()["results"][0]["error"]["code"] == "REFERENCE_INVALID"


def test_snapshot_and_expired_cursor(app, account):
    user = account(plan="free")
    user.push("a")
    first = user.get("/v1/sync/snapshot?limit=1").json()
    baseline = first["cursor"]
    user.push("b")
    user.push("a", version=1, content={"title": "更新"})
    second = user.get("/v1/sync/snapshot?after_id=a&limit=1").json()
    assert second["records"][0]["id"] == "b"
    changes = user.get(f"/v1/sync/pull?cursor={baseline}").json()["changes"]
    assert len(changes) == 2
    with app.state.sessions.begin() as db:
        db.get(Change, (user.user_id, 1)).created_at = now() - timedelta(days=91)
    result = maintain(app.state.sessions, app.state.storage, app.state.plans)
    assert result["purged_history"] == 1
    assert user.get("/v1/sync/pull?cursor=0").status_code == 410
    assert user.get("/v1/sync/pull?cursor=1").status_code == 200
    assert user.get("/v1/records/a").json()["content"]["title"] == "更新"


def test_signed_entitlement_can_be_verified_offline(client, account):
    user = account()
    credential = user.post("/v1/membership/entitlement").json()["credential"]
    public = client.get("/.well-known/entitlement-key").json()
    payload = jwt.decode(
        credential,
        public["public_key_pem"],
        algorithms=["EdDSA"],
        audience="superlist-desktop-entitlement",
        issuer="superlist:local",
    )
    assert payload["sub"] == user.user_id
    assert payload["device_id"] == user.device["id"]
    assert payload["exp"] - payload["iat"] <= 7 * 86400
    assert (
        client.get(
            "/v1/account", headers={"Authorization": "Bearer " + credential}
        ).status_code
        == 401
    )
    mobile = account(kind="mobile")
    assert mobile.post("/v1/membership/entitlement").status_code == 403


def test_expired_subscription_falls_back_to_free(app, account):
    user = account()
    with app.state.sessions.begin() as db:
        db.get(Subscription, user.user_id).expires_at = now() - timedelta(seconds=1)
    assert user.get("/v1/membership").json()["plan"] == "free"


def test_deleted_record_expiry_purges_body_and_history_but_keeps_tombstone(
    app, account
):
    user = account(plan="free")
    user.push(content={"title": "虚构应当删除的正文"})
    user.push(version=1, op="delete")
    with app.state.sessions.begin() as db:
        db.get(Record, (user.user_id, "item-1")).deleted_at = now() - timedelta(days=8)
    assert (
        maintain(app.state.sessions, app.state.storage, app.state.plans)[
            "purged_records"
        ]
        == 1
    )
    record = user.get("/v1/records/item-1").json()
    assert (
        record["deleted"] is True and record["content"] == {} and record["version"] == 3
    )
    assert all(
        c["record"]["content"] == {}
        for c in user.get("/v1/records/item-1/history").json()["changes"]
    )
    assert user.push(version=0).json()["results"][0]["status"] == "conflict"

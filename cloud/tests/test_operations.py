import os
import subprocess
import sys
from pathlib import Path
import pytest
from superlist_cloud.cli import main
from superlist_cloud.config import Settings
from superlist_cloud.storage import S3Storage
from superlist_cloud.adapters import DisabledCodeSender

ROOT = Path(__file__).resolve().parents[1]


def test_migration_upgrade_downgrade_roundtrip(database_url):
    env = {
        **os.environ,
        "CLOUD_DATABASE_URL": database_url,
        "CLOUD_ENVIRONMENT": "test",
    }

    def run(*args):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    run("upgrade", "head")
    run("check")
    run("downgrade", "base")
    run("upgrade", "head")


def test_admin_grant_and_credit_debit(app, account, monkeypatch):
    user = account()
    monkeypatch.setenv("CLOUD_DATABASE_URL", app.state.settings.database_url)
    monkeypatch.setenv("CLOUD_ENVIRONMENT", "test")
    main(
        [
            "subscription",
            "--user-id",
            user.user_id,
            "--plan",
            "basic",
            "--days",
            "30",
            "--channel",
            "website",
            "--immediate",
        ]
    )
    result = user.get("/v1/membership").json()
    assert result["plan"] == "basic" and result["subscription"]["channel"] == "website"
    main(
        [
            "credits-grant",
            "--user-id",
            user.user_id,
            "--request-id",
            "grant-cli-1",
            "--credits",
            "6000",
        ]
    )
    main(
        [
            "credits-debit",
            "--user-id",
            user.user_id,
            "--request-id",
            "cli-1",
            "--operation",
            "chat",
            "--quantity",
            "160",
        ]
    )
    assert user.get("/v1/credits").json()["used"] == 4800
    assert any(
        w["resource"] == "monthly_credits"
        for w in user.get("/v1/membership").json()["warnings"]
    )
    with pytest.raises(SystemExit):
        main(
            [
                "credits-debit",
                "--user-id",
                user.user_id,
                "--request-id",
                "cli-2",
                "--operation",
                "chat",
                "--quantity",
                "100",
            ]
        )
    assert user.get("/v1/credits").json()["used"] == 4800


def test_production_configuration_guard():
    with pytest.raises(ValueError):
        Settings(environment="production")
    with pytest.raises(ValueError):
        Settings(
            environment="production",
            jwt_secret="x" * 64,
            public_url="http://unsafe.example.com",
        )


def test_unconfigured_production_senders_fail_closed(app, client, account):
    app.state.code_sender = DisabledCodeSender()
    response = client.post(
        "/v1/auth/email/code",
        json={"channel": "email", "destination": "fictional-disabled@example.com"},
    )
    assert response.status_code == 503
    assert "验证码" in response.json()["error"]["message"]


class FakeS3:
    def __init__(self):
        self.calls = []

    def generate_presigned_post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {"url": "https://storage.example.com", "fields": {"key": args[1]}}

    def head_object(self, **kwargs):
        return {"ContentLength": 123}

    def copy_object(self, **kwargs):
        self.calls.append(kwargs)

    def delete_object(self, **kwargs):
        self.calls.append(kwargs)


def test_s3_contract_uses_size_policy_and_immutable_final_key():
    client = FakeS3()
    storage = S3Storage(Settings(s3_bucket="fictional-bucket"), client=client)
    target = storage.upload_target("objects/user/attachment", 123, "text/plain", 600)
    assert target["fields"]["key"].startswith("pending/")
    assert ["content-length-range", 123, 123] in client.calls[0][1]["Conditions"]
    assert storage.staged_size("objects/user/attachment") == 123
    storage.finalize("objects/user/attachment")
    assert client.calls[1]["Key"] == "objects/user/attachment"
    assert client.calls[1]["CopySource"]["Key"] == "pending/objects/user/attachment"


def test_health_and_openapi(client):
    assert client.get("/health").json()["status"] == "ok"
    paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/sync/push" in paths and "/v1/account/deletion" in paths


def test_body_limit(client):
    assert (
        client.post("/v1/auth/email/code", content=b"x" * 4_000_001).status_code == 413
    )
    assert (
        client.post(
            "/v1/auth/email/code", content=iter([b"x" * 2_000_001, b"x" * 2_000_001])
        ).status_code
        == 413
    )


def test_identity_migration_preserves_existing_account_data(database_url):
    from sqlalchemy import select
    from superlist_cloud.db import make_engine, session_factory
    from superlist_cloud.models import User, Subscription, Record, LoginIdentity, now

    env = {
        **os.environ,
        "CLOUD_DATABASE_URL": database_url,
        "CLOUD_ENVIRONMENT": "test",
    }

    def migrate(revision):
        response = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert response.returncode == 0, response.stdout + response.stderr

    migrate("0001")
    engine = make_engine(database_url)
    sessions = session_factory(engine)
    with sessions.begin() as db:
        user = User(identity="fictional-migrated@example.com", channel="email")
        db.add(user)
        db.flush()
        user_id = user.id
        db.add(
            Subscription(user_id=user.id, plan="basic", channel="admin", trial=False)
        )
        db.add(
            Record(
                user_id=user.id,
                id="retained-item",
                kind="item",
                version=1,
                updated_at=now(),
                device_id="fictional-device",
                content={"title": "迁移保留虚构数据"},
                size_bytes=60,
                created_sequence=1,
            )
        )
    migrate("head")
    with sessions() as db:
        identity = db.scalar(
            select(LoginIdentity).where(LoginIdentity.user_id == user_id)
        )
        assert (
            identity.provider == "email"
            and identity.subject == "fictional-migrated@example.com"
        )
        assert (
            db.get(Record, (user_id, "retained-item")).content["title"]
            == "迁移保留虚构数据"
        )
        assert db.get(Subscription, user_id).plan == "basic"
    engine.dispose()

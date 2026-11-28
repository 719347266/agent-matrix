import os
import subprocess
import sys
from pathlib import Path
import pytest
from superlist_cloud.cli import main
from superlist_cloud.config import Settings
from superlist_cloud.adapters import DisabledCodeSender

ROOT = Path(__file__).resolve().parents[1]


def test_migration_upgrade_matches_models(database_url):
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


def test_health_and_openapi(client):
    assert client.get("/health").json()["status"] == "ok"
    paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/relay/send" in paths and "/v1/account/deletion" in paths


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
    from sqlalchemy import text, inspect
    from superlist_cloud.db import make_engine

    env = {
        **os.environ,
        "CLOUD_DATABASE_URL": database_url,
        "CLOUD_ENVIRONMENT": "test",
    }

    def migrate(revision):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            cwd=ROOT,
            env=env,
            check=True,
        )

    migrate("0001")
    engine = make_engine(database_url)
    with engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO users (id, identity, channel, created_at, sequence, min_cursor) VALUES ('old','fictional@example.com','email',CURRENT_TIMESTAMP,0,0)"
            )
        )
        db.execute(
            text(
                "INSERT INTO wechat_allowances (user_id,conversation_id,created_at) VALUES ('old','fictional-room',CURRENT_TIMESTAMP)"
            )
        )
        db.execute(
            text(
                "INSERT INTO meeting_claims (id,user_id,meeting_id,month,created_at) VALUES ('test','old','fictional-private','2000-01',CURRENT_TIMESTAMP)"
            )
        )
    migrate("head")
    with engine.connect() as db:
        assert (
            db.scalar(text("SELECT subject FROM login_identities WHERE user_id='old'"))
            == "fictional@example.com"
        )
        assert db.scalar(text("SELECT count(*) FROM wechat_allowances")) == 0
        assert (
            db.scalar(
                text("SELECT used FROM legacy_meeting_counts WHERE user_id='old'")
            )
            == 1
        )
        assert db.scalar(text("SELECT count(*) FROM meeting_claims")) == 0
        assert not {"records", "changes", "mutations", "commands", "attachments"} & set(
            inspect(db).get_table_names()
        )
    engine.dispose()

import os
from datetime import timedelta
from uuid import uuid4
from urllib.parse import quote
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text, select
from superlist_cloud.config import Settings
from superlist_cloud.models import Base, Subscription, RateBucket, now
from superlist_cloud.main import create_app


class CodeRecorder:
    def __init__(self):
        self.codes = {}

    def send(self, channel, destination, code):
        self.codes[destination] = code


class PushRecorder:
    def __init__(self):
        self.calls = []

    def send(self, *args):
        self.calls.append(args)


@pytest.fixture
def database_url(tmp_path):
    url = os.getenv("CLOUD_TEST_DATABASE_URL")
    if not url:
        yield f"sqlite:///{tmp_path}/test.db"
        return
    schema = "test_" + uuid4().hex
    engine = create_engine(url)
    with engine.begin() as db:
        db.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        yield (
            url
            + ("&" if "?" in url else "?")
            + "options="
            + quote(f"-csearch_path={schema}")
        )
    finally:
        with engine.begin() as db:
            db.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


@pytest.fixture
def app(database_url, tmp_path):
    settings = Settings(
        environment="test",
        database_url=database_url,
        storage_path=tmp_path / "objects",
        jwt_secret="fictional-test-secret-not-for-production-123456",
        otp_interval=1,
    )
    app = create_app(settings, code_sender=CodeRecorder(), push_sender=PushRecorder())
    Base.metadata.create_all(app.state.engine)
    yield app
    app.state.engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


class Account:
    def __init__(self, client, result, destination, device=None):
        self.client, self.tokens, self.destination, self.device = (
            client,
            result,
            destination,
            device,
        )
        self.user_id = result["user_id"]

    def request(self, method, path, **kwargs):
        headers = {
            "Authorization": "Bearer " + self.tokens["access_token"],
            **kwargs.pop("headers", {}),
        }
        return self.client.request(method, path, headers=headers, **kwargs)

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)

    def push(
        self,
        rid="item-1",
        version=0,
        content=None,
        kind="item",
        op="upsert",
        mutation=None,
    ):
        data = {
            "id": rid,
            "kind": kind,
            "base_version": version,
            "mutation_id": mutation or str(uuid4()),
            "operation": op,
        }
        if op == "upsert":
            data["content"] = content or {"title": "虚构测试事项"}
        return self.post("/v1/sync/push", json={"changes": [data]})


@pytest.fixture
def account(app, client):
    count = 0

    def create(kind="desktop", destination=None, plan=None):
        nonlocal count
        count += 1
        destination = destination or f"fictional-{count}@example.com"
        with app.state.sessions.begin() as db:
            for bucket in db.scalars(select(RateBucket)):
                bucket.last_at = now() - timedelta(minutes=2)
        channel = "phone" if destination.startswith("+") else "email"
        response = client.post(
            "/v1/auth/code", json={"channel": channel, "destination": destination}
        )
        assert response.status_code == 200, response.text
        response = client.post(
            "/v1/auth/login",
            json={
                "channel": channel,
                "destination": destination,
                "code": app.state.code_sender.codes[destination],
            },
        )
        assert response.status_code == 200, response.text
        actor = Account(client, response.json(), destination)
        if plan:
            with app.state.sessions.begin() as db:
                subscription = db.get(Subscription, actor.user_id)
                subscription.plan, subscription.expires_at, subscription.trial = (
                    plan,
                    None,
                    False,
                )
        if kind:
            response = actor.post(
                "/v1/devices", json={"kind": kind, "name": "虚构测试设备"}
            )
            assert response.status_code == 200, response.text
            actor.device = response.json()["device"]
        return actor

    return create

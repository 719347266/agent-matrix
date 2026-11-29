"""邮箱验证码真正发信：阿里云邮件推送这类 SMTP（465 SSL / 587 STARTTLS），不连外网，全用假 SMTP。"""

import logging

import pytest
from fastapi.testclient import TestClient

from superlist_cloud import adapters
from superlist_cloud.config import Settings
from superlist_cloud.main import create_app
from superlist_cloud.models import Base

SMTP = dict(smtp_host="smtpdm.fiction.invalid", smtp_user="noreply@mail.fiction.invalid", smtp_password="fictional-smtp-password",
            smtp_from="noreply@mail.fiction.invalid")


class FakeSMTP:
    """Records what a real server would see; fails on demand."""

    sent, opened, fail = [], [], None

    def __init__(self, host, port, timeout=None, context=None):
        FakeSMTP.opened.append({"host": host, "port": port, "ssl": context is not None and type(self).__name__ == "FakeSSL",
                                "timeout": timeout})
        self.tls = False

    def starttls(self, context=None):
        self.tls = context is not None

    def login(self, user, password):
        self.user = (user, password)

    def send_message(self, msg):
        if FakeSMTP.fail:
            raise FakeSMTP.fail
        FakeSMTP.sent.append({"msg": msg, "tls": self.tls})

    def quit(self):
        pass


class FakeSSL(FakeSMTP):
    pass


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.opened, FakeSMTP.fail = [], [], None
    monkeypatch.setattr(adapters.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(adapters.smtplib, "SMTP_SSL", FakeSSL)


def app_with(database_url, environment="test", **extra):
    settings = Settings(environment=environment, database_url=database_url, email_login_enabled=True,
                        jwt_secret="fictional-test-secret-not-for-production-123456", **extra)
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    return app


def methods(client):
    return {m["provider"]: m["configured"] for m in client.get("/v1/auth/methods").json()["methods"]}


@pytest.mark.parametrize("port,ssl", [(465, True), (587, False)])
def test_a_code_is_mailed_over_ssl_or_starttls(database_url, port, ssl):
    app = app_with(database_url, smtp_port=port, **SMTP)
    assert isinstance(app.state.code_sender, adapters.SmtpCodeSender)
    with TestClient(app) as client:
        assert methods(client)["email"] is True
        r = client.post("/v1/auth/email/code", json={"destination": "Wang@Example.com"})
        assert r.status_code == 200, r.text
        assert "code" not in r.json()
        assert FakeSMTP.opened[0]["host"] == "smtpdm.fiction.invalid" and FakeSMTP.opened[0]["port"] == port
        sent = FakeSMTP.sent[0]
        assert sent["tls"] is (not ssl), "587: upgraded with STARTTLS before logging in"
        msg = sent["msg"]
        code = msg["Subject"].split(" ")[0]
        assert code.isdigit() and len(code) == 6
        assert msg["To"] == "wang@example.com"
        assert "超级清单" in msg["From"] and "noreply@mail.fiction.invalid" in msg["From"]
        text = msg.get_body(("plain",)).get_content()
        html = msg.get_body(("html",)).get_content()
        assert code in text and "5 分钟内有效" in text and "不是你本人操作请忽略" in text
        assert code in html and "http" not in html.replace("<!doctype html>", "") and "<a " not in html, "no tracking links"
        login = client.post("/v1/auth/email/login", json={"destination": "wang@example.com", "code": code})
        assert login.status_code == 200 and login.json()["access_token"]


def test_a_failed_send_says_one_thing_and_logs_no_code(database_url, caplog):
    app = app_with(database_url, **SMTP)
    FakeSMTP.fail = OSError("connection refused")
    with TestClient(app) as client, caplog.at_level(logging.WARNING):
        r = client.post("/v1/auth/email/code", json={"destination": "wang@example.com"})
    assert r.status_code == 503
    assert r.json()["error"]["message"] == "验证码发送失败，请稍后再试"
    logged = caplog.text
    assert "w***@example.com" in logged
    assert "wang@example.com" not in logged and "fictional-smtp-password" not in logged
    assert not any(ch.isdigit() and len(ch) == 6 for ch in logged.split()), "the code is never logged"


def test_switched_on_without_smtp_is_not_open_and_says_so(database_url):
    app = app_with(database_url)
    app.state.code_sender = adapters.DisabledCodeSender()   # what production gets without SMTP
    with TestClient(app) as client:
        assert methods(client)["email"] is False
        r = client.post("/v1/auth/email/code", json={"destination": "wang@example.com"})
        assert r.status_code == 503 and "邮箱登录暂未开通" in r.json()["error"]["message"]
        r = client.post("/v1/auth/email/login", json={"destination": "wang@example.com", "code": "123456"})
        assert r.status_code == 503


def test_production_never_falls_back_to_the_development_sender(database_url, monkeypatch):
    from superlist_cloud import main
    monkeypatch.setattr(main, "signing_key", lambda settings: None)
    settings = Settings(environment="test", database_url=database_url, email_login_enabled=True,
                        jwt_secret="fictional-test-secret-not-for-production-123456")
    object.__setattr__(settings, "environment", "production")   # the guard needs PostgreSQL etc.; only the sender choice matters here
    app = main.create_app(settings)
    assert isinstance(app.state.code_sender, adapters.DisabledCodeSender)
    for k, v in SMTP.items():
        object.__setattr__(settings, k, v)
    assert isinstance(main.create_app(settings).state.code_sender, adapters.SmtpCodeSender)
    development = app_with(database_url, environment="development")
    assert isinstance(development.state.code_sender, adapters.DevelopmentCodeSender), "development without SMTP: only logged"


def test_email_closed_is_still_closed(database_url):
    settings = Settings(environment="test", database_url=database_url, jwt_secret="fictional-test-secret-not-for-production-123456", **SMTP)
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    with TestClient(app) as client:
        assert "email" not in methods(client)
        assert client.post("/v1/auth/email/code", json={"destination": "wang@example.com"}).status_code == 503


def test_code_mail_structure_headers_and_no_tracking(database_url):
    import re
    app = app_with(database_url, **SMTP)
    msg = app.state.code_sender.message("wang@example.com", "123456")
    assert msg["Subject"] == "123456 是你的超级清单登录验证码"
    assert msg.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in msg.iter_parts()] == ["text/plain", "text/html"]
    assert msg["Date"] and msg["Auto-Submitted"] == "auto-generated"
    assert msg["Message-ID"].endswith("@mail.fiction.invalid>")
    assert msg["List-Unsubscribe"] is None
    raw = msg.as_bytes().decode("ascii", "ignore")
    assert "Subject: =?utf-8?" in raw.lower() or "Subject: 123456" in raw
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    for part in (text, html):
        assert "123456" in part and "5 分钟内有效" in part and "不是你本人操作请忽略" in part and "ppt1748@gmail.com" in part
        assert "http" not in part.lower()
    assert not re.search(r"<(a|img|script|iframe|link)\b", html, re.I), "no links, images or tracking"
    assert "超级清单" in html and "Hyper List" in html and "monospace" in html

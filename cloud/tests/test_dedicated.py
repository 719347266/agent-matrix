import secrets
from superlist_cloud import dedicated
from superlist_cloud.models import DedicatedLogin, Subscription


def test_password_account_is_provisioned_separately_and_revocable(app, client):
    path = "/v1/auth/password/login"
    def available():
        return {m["provider"] for m in client.get("/v1/auth/methods").json()["methods"]}
    password = secrets.token_urlsafe(32)
    data = {"username": dedicated.LOGIN_NAME, "password": password}
    assert "password" not in available()
    with app.state.sessions.begin() as db:
        uid = dedicated.change(db, "provision", password)
        assert db.get(DedicatedLogin, 1).verifier != password.encode()
        assert db.get(Subscription, uid).plan == "pro"
    assert "email" in available() and "password" not in available()   # 公开的登录方式里从不列出专用账号
    for body in ({**data, "password": "wrong"}, {**data, "username": "stranger@example.com"}):
        assert client.post(path, json=body).status_code == 401
    result = client.post(path, json=data)
    assert result.status_code == 200 and result.json()["user_id"] == uid
    old = result.json()["refresh_token"]
    fresh = secrets.token_urlsafe(32)
    with app.state.sessions.begin() as db:
        assert dedicated.change(db, "rotate", fresh) == uid
    assert client.post("/v1/auth/refresh", json={"refresh_token": old}).status_code == 401
    assert client.post(path, json=data).status_code == 401
    assert client.post(path, json={**data, "password": fresh}).json()["user_id"] == uid
    with app.state.sessions.begin() as db:
        dedicated.change(db, "revoke")
        assert db.get(Subscription, uid).plan == "free"
    assert "password" not in available() and "email" in available()
    assert client.post(path, json={**data, "password": fresh}).status_code == 401


def test_bad_password_attempts_share_a_persistent_limit(app, client):
    with app.state.sessions.begin() as db:
        dedicated.change(db, "provision", secrets.token_urlsafe(32))
    for i in range(21):
        response = client.post("/v1/auth/password/login", json={"username": dedicated.LOGIN_NAME, "password": "wrong"})
        assert response.status_code == (401 if i < 20 else 429)
        assert "wrong" not in response.text


def test_provision_years_and_the_dev_address_gets_no_code_and_no_hint(app, client):
    from datetime import timedelta
    from superlist_cloud.models import now
    with app.state.sessions.begin() as db:
        uid = dedicated.change(db, "provision", secrets.token_urlsafe(32), years=10)
        sub = db.get(Subscription, uid)
        assert sub.plan == "pro" and not sub.trial
        assert abs((sub.expires_at - now()) - timedelta(days=3652)).total_seconds() < 60
    assert dedicated.LOGIN_NAME == "dev@hyperlist.top"
    stranger = client.post("/v1/auth/email/code", json={"channel": "email", "destination": "stranger@example.com"})
    response = client.post("/v1/auth/email/code", json={"channel": "email", "destination": "DEV@hyperlist.top"})
    assert response.status_code == stranger.status_code == 200 and response.json() == stranger.json()   # 和普通地址一样，不透露什么
    assert "密码" not in response.text and "专用" not in response.text
    assert dedicated.LOGIN_NAME not in app.state.code_sender.codes   # 不收信的地址：不生成也不发验证码

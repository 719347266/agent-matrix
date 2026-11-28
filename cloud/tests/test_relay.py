import base64
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from sqlalchemy import select, inspect
from starlette.websockets import WebSocketDisconnect
from protocol.endpoint import associated_data, direction_key, fingerprint, seal, unseal
from superlist_cloud.maintenance import maintain
from superlist_cloud.models import (
    Device,
    User,
    RateBucket,
    LoginIdentity,
    Subscription,
    RelayPair,
    RelayEnvelope,
    RelayReceipt,
    Session,
    now,
)


def pair(pc, phone):
    desk_key, mobile_key = X25519PrivateKey.generate(), X25519PrivateKey.generate()
    desk_pub, mobile_pub = [
        k.public_key().public_bytes_raw() for k in (desk_key, mobile_key)
    ]
    fp = fingerprint(desk_pub)
    offer = pc.post("/v1/relay/pairs", json={"desktop_fp": fp}).json()
    url = "/v1/relay/pairs/" + offer["pair_id"]
    assert (
        phone.post(
            url + "/accept",
            json={
                "offer_token": offer["offer_token"],
                "desktop_fp": fp,
                "mobile_fp": fingerprint(mobile_pub),
            },
        ).status_code
        == 200
    )
    assert (
        pc.post(
            url + "/confirm", json={"mobile_fp": fingerprint(mobile_pub)}
        ).status_code
        == 200
    )
    return offer["pair_id"], desk_key, mobile_key


def message(pair_id, sender, recipient, sender_key, peer_key, content):
    src, dst = sender.device["id"], recipient.device["id"]
    msg_id, timestamp = str(uuid4()), int(time.time())
    aad = associated_data(pair_id, src, dst, msg_id, timestamp)
    outbound = direction_key(
        sender_key, peer_key.public_key().public_bytes_raw(), pair_id, src, dst
    )
    return {
        "pair_id": pair_id,
        "message_id": msg_id,
        "sent_at": timestamp,
        "ciphertext": seal(outbound, content, aad),
    }


def opened(envelope, key, peer):
    ids = [envelope[k] for k in ("pair_id", "sender_id", "recipient_id")]
    aad = associated_data(*ids, envelope["message_id"], envelope["sent_at"])
    inbound = direction_key(key, peer.public_key().public_bytes_raw(), *ids)
    return unseal(inbound, envelope["ciphertext"], aad)


def test_offline_delivery_encryption_integrity_replay_and_isolation(
    app, account, caplog
):
    caplog.set_level(logging.INFO, logger="superlist.relay")
    pc = account()
    phone = account(kind="mobile", destination=pc.destination)
    other, sibling = account(), account(destination=pc.destination)
    pid, dk, mk = pair(pc, phone)
    plaintext = b"fictional private checklist"
    msg = message(pid, phone, pc, mk, dk, plaintext)
    assert phone.post("/v1/relay/send", json=msg).status_code == 200
    with app.state.sessions() as db:
        envelope = db.scalar(select(RelayEnvelope))
        assert envelope.ciphertext == base64.b64decode(msg["ciphertext"])
        assert plaintext not in envelope.ciphertext
        assert (
            now() + timedelta(hours=23)
            < envelope.expires_at
            <= now() + timedelta(hours=24)
        )
        fp = db.get(RelayPair, pid)
        assert (
            fp.desktop_fp == fingerprint(dk.public_key().public_bytes_raw())
            and fp.offer_hash is None
        )
    for actor in (phone, other, sibling):
        assert actor.post("/v1/relay/take").json()["messages"] == []
    assert sibling.post("/v1/relay/send", json=msg).status_code == 404
    with ThreadPoolExecutor(max_workers=2) as pool:
        deliveries = list(
            pool.map(lambda _: pc.post("/v1/relay/take").json()["messages"], range(2))
        )
    assert sorted(map(len, deliveries)) == [0, 1]
    received = (deliveries[0] + deliveries[1])[0]
    assert opened(received, dk, mk) == plaintext
    with pytest.raises(InvalidTag):
        opened({**received, "sent_at": received["sent_at"] + 1}, dk, mk)
    with pytest.raises(InvalidTag):
        opened(received, X25519PrivateKey.generate(), mk)
    assert (
        phone.post("/v1/relay/send", json=msg).json()["error"]["code"] == "RELAY_REPLAY"
    )
    assert pc.post("/v1/relay/take").json()["messages"] == []
    assert (
        plaintext.decode() not in caplog.text and msg["ciphertext"] not in caplog.text
    )
    with app.state.sessions() as db:
        assert (
            db.scalar(select(RelayEnvelope)) is None
            and db.scalar(select(RelayReceipt)) is not None
        )


def test_websocket_bidirectional_and_revocation(client, account):
    pc = account()
    phone = account(kind="mobile", destination=pc.destination)
    pid, dk, mk = pair(pc, phone)
    headers = {"Authorization": "Bearer " + pc.tokens["access_token"]}
    with client.websocket_connect("/v1/relay/ws", headers=headers) as ws:
        request = message(pid, phone, pc, mk, dk, b"query")
        assert phone.post("/v1/relay/send", json=request).status_code == 200
        assert opened(ws.receive_json()["messages"][0], dk, mk) == b"query"
        reply = message(pid, pc, phone, dk, mk, b"result")
        ws.send_json(reply)
        assert ws.receive_json()["accepted"]["message_id"] == reply["message_id"]
        assert (
            opened(phone.post("/v1/relay/take").json()["messages"][0], mk, dk)
            == b"result"
        )
        phone.delete("/v1/devices/" + pc.device["id"])
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_pair_confirmation_account_scope_expiry_and_unpair(app, account):
    pc, outsider = account(), account(kind="mobile")
    phone = account(kind="mobile", destination=pc.destination)
    staged = pc.post("/v1/relay/pairs", json={"desktop_fp": "1" * 64}).json()
    url = "/v1/relay/pairs/" + staged["pair_id"]
    accept = {
        "desktop_fp": "1" * 64,
        "mobile_fp": "2" * 64,
        "offer_token": staged["offer_token"],
    }
    assert outsider.post(url + "/accept", json=accept).status_code == 404
    assert (
        phone.post(url + "/accept", json={**accept, "desktop_fp": "a" * 64}).status_code
        == 403
    )
    assert phone.post(url + "/accept", json=accept).status_code == 200
    assert phone.post(url + "/accept", json=accept).status_code == 403
    msg = {
        "pair_id": staged["pair_id"],
        "message_id": str(uuid4()),
        "sent_at": int(time.time()),
        "ciphertext": "YWFh" * 12,
    }
    assert phone.post("/v1/relay/send", json=msg).status_code == 409
    assert phone.post(url + "/confirm", json={"mobile_fp": "2" * 64}).status_code == 403
    assert pc.post(url + "/confirm", json={"mobile_fp": "3" * 64}).status_code == 403
    with app.state.sessions.begin() as db:
        db.get(RelayPair, staged["pair_id"]).expires_at = now() - timedelta(seconds=1)
    assert pc.post(url + "/confirm", json={"mobile_fp": "2" * 64}).status_code == 409
    maintain(app.state.sessions)
    assert pc.delete(url).status_code == 404
    pid, dk, mk = pair(pc, phone)
    msg = message(pid, pc, phone, dk, mk, b"answer")
    assert pc.post("/v1/relay/send", json=msg).status_code == 200
    assert phone.delete("/v1/relay/pairs/" + pid).status_code == 200
    assert phone.post("/v1/relay/take").json()["messages"] == []


def test_time_window_ttl_validation_and_concurrent_send(app, account):
    pc = account()
    phone = account(kind="mobile", destination=pc.destination)
    pid, dk, mk = pair(pc, phone)
    msg = message(pid, phone, pc, mk, dk, b"fictional")
    for offset in (-305, 305):
        assert (
            phone.post(
                "/v1/relay/send", json={**msg, "sent_at": int(time.time()) + offset}
            ).status_code
            == 409
        )
    for invalid in (
        {"title": "fictional"},
        {"ciphertext": "invalid"},
        {"ciphertext": "!" * 45},
        {"ciphertext": "A" * 90000},
    ):
        assert phone.post("/v1/relay/send", json={**msg, **invalid}).status_code == 422
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(
            pool.map(
                lambda _: phone.post("/v1/relay/send", json=msg).status_code, range(2)
            )
        ) == [200, 409]
    with app.state.sessions.begin() as db:
        db.scalar(select(RelayEnvelope)).expires_at = now() - timedelta(seconds=1)
    assert pc.post("/v1/relay/take").json()["messages"] == []
    maintain(app.state.sessions)
    with app.state.sessions() as db:
        assert db.scalar(select(RelayEnvelope)) is None


def test_business_data_surfaces_removed_and_hmac_only(app, account):
    pc = account()
    for path in (
        "/v1/sync/pull",
        "/v1/records",
        "/v1/commands",
        "/v1/account/export",
        "/v1/attachments",
    ):
        assert pc.get(path).status_code == 404
    for path, field in (
        ("wechat", "conversation_hmac"),
        ("meetings/claim", "meeting_hmac"),
    ):
        for data in (
            {field: "fictional-title"},
            {field: "a" * 64, "title": "fictional"},
            {field: "A" * 64},
        ):
            assert pc.post("/v1/quotas/" + path, json=data).status_code == 422
        assert pc.post("/v1/quotas/" + path, json={field: "a" * 64}).status_code == 200
    for table, old in (
        ("wechat_allowances", "conversation_id"),
        ("meeting_claims", "meeting_id"),
    ):
        assert old not in {
            c["name"] for c in inspect(app.state.engine).get_columns(table)
        }


def test_deletion_and_cooling_isolation(app, account):
    pc, other = account(), account()
    phone = account(kind="mobile", destination=pc.destination)
    pid, dk, mk = pair(pc, phone)
    msg = message(pid, phone, pc, mk, dk, b"private")
    assert phone.post("/v1/relay/send", json=msg).status_code == 200
    path = "/v1/account/deletion"
    data = {"confirmation": "确认注销超级清单账号"}
    assert pc.post(path, json=data).status_code == 200
    assert pc.post("/v1/relay/take").status_code == 403
    assert pc.delete(path).status_code == 200
    assert pc.post(path, json=data).status_code == 200
    with app.state.sessions.begin() as db:
        db.get(User, pc.user_id).deletion_at = now() - timedelta(seconds=1)
    assert maintain(app.state.sessions)["deleted_accounts"] == 1
    with app.state.sessions() as db:
        for model in (RelayPair, RelayEnvelope, RelayReceipt):
            assert db.scalar(select(model)) is None
        for model in (Device, Session, Subscription, LoginIdentity):
            assert db.scalar(select(model).where(model.user_id == pc.user_id)) is None
    assert (
        pc.get("/v1/account").status_code == 401
        and other.get("/v1/account").status_code == 200
    )


def test_security_headers_proxy_ban_and_expiry(client, app, account):
    response = client.get("/nothing")
    assert (
        response.headers["x-frame-options"] == "DENY"
        and response.headers["referrer-policy"] == "no-referrer"
    )
    app.state.settings.failure_limit = 2
    for addr in ("192.0.2.1", "192.0.2.2"):
        assert (
            client.post(
                "/v1/auth/refresh",
                headers={"X-Forwarded-For": addr},
                json={"refresh_token": "z" * 40},
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/v1/auth/refresh",
            headers={"X-Forwarded-For": "192.0.2.3"},
            json={"refresh_token": "z" * 40},
        ).status_code
        == 429
    )
    with app.state.sessions.begin() as db:
        for bucket in db.scalars(
            select(RateBucket).where(RateBucket.key.like("ban:%"))
        ):
            bucket.last_at = now() - timedelta(minutes=16)
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": "z" * 40}).status_code
        == 401
    )


def test_rotating_access_refresh_and_expiring_device_proof(client, app, account):
    pc = account()
    old_token = pc.tokens["access_token"]
    new = pc.post(
        "/v1/auth/refresh", json={"refresh_token": pc.tokens["refresh_token"]}
    ).json()
    assert pc.get("/v1/account").status_code == 401
    pc.tokens.update(new)
    assert old_token != new["access_token"]
    proof = pc.post("/v1/devices/proof").json()["device_token"]
    recovery = account(kind=None, destination=pc.destination)
    path = "/v1/devices/" + pc.device["id"] + "/bind"
    assert recovery.post(path, json={"device_token": proof}).status_code == 200
    assert recovery.post(path, json={"device_token": proof}).status_code == 403
    with app.state.sessions.begin() as db:
        target = db.get(Device, pc.device["id"])
        target.binding_expires_at = now() - timedelta(seconds=1)
        for row in db.scalars(select(Session).where(Session.user_id == pc.user_id)):
            row.refresh_expires_at = now() - timedelta(seconds=1)
    assert (
        pc.post(
            "/v1/auth/refresh", json={"refresh_token": new["refresh_token"]}
        ).status_code
        == 401
    )


def test_pair_failure_ban_and_trusted_proxy_sources(app, account):
    from fastapi.testclient import TestClient
    from superlist_cloud.main import create_app

    pc = account()
    phone = account(kind="mobile", destination=pc.destination)
    p = pc.post("/v1/relay/pairs", json={"desktop_fp": "1" * 64}).json()
    path = "/v1/relay/pairs/" + p["pair_id"] + "/accept"
    app.state.settings.failure_limit = 2
    invalid = {"desktop_fp": "1" * 64, "mobile_fp": "2" * 64, "offer_token": "x" * 44}
    for _ in range(2):
        assert phone.post(path, json=invalid).status_code == 403
    assert (
        phone.post(path, json={**invalid, "offer_token": p["offer_token"]}).status_code
        == 429
    )

    settings = app.state.settings.model_copy(update={"trusted_proxies": ["127.0.0.1"]})
    with TestClient(create_app(settings), client=("127.0.0.1", 9999)) as proxied:
        for address, status in [
            ("192.0.2.42", 401),
            ("192.0.2.42", 401),
            ("192.0.2.42", 429),
            ("192.0.2.43", 401),
        ]:
            r = proxied.post(
                "/v1/auth/refresh",
                headers={"X-Forwarded-For": address},
                json={"refresh_token": "z" * 40},
            )
            assert r.status_code == status


def test_websocket_requires_header_and_no_query_credentials(client, account):
    pc = account()
    for path in ("/v1/relay/ws", "/v1/relay/ws?token=fictional"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(path):
                pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/v1/relay/ws?unexpected=1",
            headers={"Authorization": "Bearer " + pc.tokens["access_token"]},
        ):
            pass


def test_endpoint_authenticates_before_marking_message_and_rejects_replay(account):
    from protocol.endpoint import open_message

    pc = account()
    phone = account(kind="mobile", destination=pc.destination)
    pid, dk, mk = pair(pc, phone)
    msg = message(pid, phone, pc, mk, dk, b"private request")
    route = pid, phone.device["id"], pc.device["id"]
    received = {**msg, "sender_id": route[1], "recipient_id": route[2]}
    store = set()

    def remember(*key):
        if key in store:
            return False
        store.add(key)
        return True

    inbound = direction_key(dk, mk.public_key().public_bytes_raw(), *route)
    current = msg["sent_at"]
    with pytest.raises(InvalidTag):
        open_message(
            inbound, *route, {**received, "message_id": str(uuid4())}, remember, current
        )
    with pytest.raises(ValueError):
        open_message(inbound, *route, received, remember, current + 86401)
    assert not store
    assert (
        open_message(inbound, *route, received, remember, current) == b"private request"
    )
    with pytest.raises(ValueError):
        open_message(inbound, *route, received, remember, current)

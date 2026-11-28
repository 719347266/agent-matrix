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

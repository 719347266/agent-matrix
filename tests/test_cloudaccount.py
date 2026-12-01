"""超级清单账号（电脑端）：浏览器登录、会员凭证验签、微信会话和会议额度、离线照常运行、页面拿不到任何凭证。

对面是一个本机假账号服务（虚构数据），按 cloud/API.md 的接口回话；权益凭证用真正的 Ed25519 签名。
"""
import base64
from hashlib import sha512
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from agent_matrix import cloudaccount as ca, ed25519, qrsvg
from agent_matrix.models import Config

SEED = bytes(range(32))


def _sign(seed, msg):
    h = sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    pub = _enc(ed25519._mul(a, ed25519.G))
    r = int.from_bytes(sha512(h[32:] + msg).digest(), "little") % ed25519.L
    big_r = _enc(ed25519._mul(r, ed25519.G))
    k = int.from_bytes(sha512(big_r + pub + msg).digest(), "little") % ed25519.L
    return pub, big_r + ((r + k * a) % ed25519.L).to_bytes(32, "little")


def _enc(p):
    zi = pow(p[2], ed25519.P - 2, ed25519.P)
    x, y = p[0] * zi % ed25519.P, p[1] * zi % ed25519.P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


PUB = _sign(SEED, b"")[0]
os.environ["SUPERLIST_TRUSTED_KEYS"] = PUB.hex()   # the fake service signs with its own key; real builds trust only the built-in ones (trust.py)
PEM = "-----BEGIN PUBLIC KEY-----\n" + base64.b64encode(ed25519.SPKI_PREFIX + PUB).decode() + "\n-----END PUBLIC KEY-----\n"


def credential(claims, seed=SEED):
    head = _b64(json.dumps({"alg": "EdDSA", "typ": "JWT"}).encode())
    body = _b64(json.dumps(claims).encode())
    return f"{head}.{body}.{_b64(_sign(seed, f'{head}.{body}'.encode())[1])}"


class FakeCloud:
    """The account service's side of the protocol, enough for the desktop: everything kept in memory."""

    def __init__(self, wechat_limit=2, meeting_limit=1):
        self.wechat, self.claims, self.calls, self.devices = set(), set(), [], {}
        self.wechat_limit, self.meeting_limit, self.flows, self.access = wechat_limit, meeting_limit, {}, 0
        self.selection_required, self.seed = False, SEED
        self.email, self.mailed, self.test_login = None, {}, False
        self.plan, self.limit_extra, self.usage_reports = "basic", {}, []
        cloud = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _go(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                cloud.calls.append((method, self.path, body, self.headers.get("Authorization")))
                status, data = cloud.handle(method, self.path, body, self.headers.get("Authorization") or "")
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._go("GET")

            def do_POST(self):
                self._go("POST")

            def do_PATCH(self):
                self._go("PATCH")

            def do_DELETE(self):
                self._go("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def err(self, status, code, message, **extra):
        return status, {"error": {"code": code, "message": message, **extra}}

    def tokens(self):
        self.access += 1
        return {"access_token": f"access-{self.access}", "refresh_token": f"refresh-{self.access}", "expires_in": 3600,
                "token_type": "bearer"}

    def wsum(self):
        over = self.selection_required or len(self.wechat) > self.wechat_limit
        return {"used": len(self.wechat), "limit": self.wechat_limit, "selection_required": over}

    def handle(self, method, path, body, auth):
        if path == "/v1/auth/methods":
            return 200, {"methods": [{"provider": p, "configured": True} for p in ("dingtalk", "feishu", "wecom", "carrier", "qr")]
                         + ([{"provider": "email", "configured": self.email, **({"test_login": True} if self.test_login else {})}]
                            if self.email is not None else [])}
        if path == "/v1/auth/email/code":
            if not self.email:
                return self.err(503, "LOGIN_NOT_CONFIGURED", "邮箱登录暂未开通，请选择其它登录方式")
            if body["destination"] in self.mailed:
                return self.err(429, "RATE_LIMIT", "操作太频繁，请稍后再试；每小时请求次数有限")
            if body["destination"].startswith("broken"):
                return self.err(503, "DELIVERY_UNAVAILABLE", "验证码发送失败，请稍后再试")
            self.mailed[body["destination"]] = "123456"
            return 200, {"message": "验证码已发送", "expires_in": 300}
        if path == "/v1/auth/password/login":   # the developer account (a source checkout only)
            if body.get("password") != "fictional-developer-password-0123456789":
                return self.err(401, "BAD_CREDENTIALS", "账号或密码不正确")
            self.identity = {"provider": "password", "tenant": "", "subject": "dev", "email": None}
            return 200, {**self.tokens(), "user_id": "user-dev", "device_id": None}
        if path == "/v1/auth/email/login":
            if self.test_login and body["destination"] == "miles" and body["code"] == "8888":
                self.identity = {"provider": "email", "tenant": "dev-test", "subject": "Miles", "email": None}
                return 200, {**self.tokens(), "user_id": "user-0001", "device_id": None}
            if self.mailed.get(body["destination"]) != body["code"]:
                return self.err(400, "CODE_INCORRECT", "验证码不正确，请检查后重试", remaining_attempts=4)
            return 200, {**self.tokens(), "user_id": "user-0001", "device_id": None}
        m = re.fullmatch(r"/v1/auth/(\w+)/start", path)
        if m:
            state = "s" * 40 + str(len(self.flows))
            self.flows[state] = {"done": False}
            return 200, {"state": state, "flow_token": "f" * 48, "nonce": "n", "authorization_url": f"{self.url}/dev/authorize?state={state}"}
        m = re.fullmatch(r"/v1/auth/(\w+)/complete", path)
        if m:
            flow = self.flows.get(body.get("state"))
            if not flow or body.get("flow_token") != "f" * 48:
                return self.err(400, "LOGIN_FLOW_EXPIRED", "登录请求已过期")
            if not flow["done"]:
                return self.err(409, "AUTHORIZATION_PENDING", "授权尚未完成")
            del self.flows[body["state"]]
            return 200, {**self.tokens(), "user_id": "user-0001", "device_id": None}
        if path == "/v1/auth/refresh":
            return 200, self.tokens()
        if path == "/.well-known/entitlement-key":
            return 200, {"kid": "k", "algorithm": "EdDSA", "region": "cn", "public_key_pem": PEM}
        if not auth.startswith("Bearer access-"):
            return self.err(401, "TOKEN_INVALID", "登录凭证已失效")
        if path == "/v1/auth/logout":
            return 200, {"message": "ok"}
        if path == "/v1/devices" and method == "POST":
            self.devices["dev-1"] = {"id": "dev-1", "kind": "desktop", "name": body["name"], "online": True, "revoked_at": None}
            return 200, {"device": self.devices["dev-1"], "device_token": "device-proof-secret"}
        if path == "/v1/devices" and method == "GET":
            return 200, {"devices": list(self.devices.values())}
        m = re.fullmatch(r"/v1/devices/([\w-]+)/bind", path)
        if m:
            return 200, {"device": self.devices[m.group(1)], "device_token": "device-proof-rotated"}
        m = re.fullmatch(r"/v1/devices/([\w-]+)", path)
        if m and method == "PATCH":
            self.devices[m.group(1)]["name"] = body["name"]
            return 200, self.devices[m.group(1)]
        if m and method == "DELETE" and m.group(1) != "heartbeat":
            self.devices[m.group(1)]["revoked_at"] = "now"
            return 200, {"message": "设备已下线"}
        if path == "/v1/devices/heartbeat":
            return 200, self.devices.get("dev-1", {})
        if path == "/v1/membership/entitlement":
            now = int(time.time())
            return 200, {"credential": credential({"sub": "user-0001", "device_id": "dev-1", "plan": self.plan, "iss": "superlist:cn",
                                                   "aud": "superlist-desktop-entitlement", "type": "entitlement", "iat": now, "exp": now + 7 * 86400,
                                                   "limits": {"wechat_conversations": self.wechat_limit, "monthly_meetings": self.meeting_limit, **self.limit_extra}}, self.seed),
                         "expires_at": "x"}
        if path == "/v1/membership":
            return 200, {"plan": self.plan, "subscription": {"plan": self.plan, "trial": False, "expires_at": None},
                         "usage": {"wechat_conversations": len(self.wechat), "monthly_meetings": len(self.claims)},
                         "credits": {"remaining": 0, "limit": 0, "active_used": 0}, "warnings": [{"message": "微信会话数已达到额度的 80%"}]}
        if path == "/v1/membership/usage":
            self.usage_reports.append(body)
            best = max([r["auto_items"] for r in self.usage_reports if r["month"] == body["month"]])   # the service only counts up
            return 200, {**body, "auto_items": best, "over": {"sources": False, "auto_items": False}}
        if path == "/v1/account":
            return 200, {"id":"user-0001","deletion_at":None}
        if path == "/v1/account/identities":
            return 200, {"identities": [getattr(self, "identity", None) or {"provider": "feishu", "tenant": "t", "subject": "s", "email": None}]}
        if path == "/v1/quotas/meetings":
            return 200, {"month": "2026-11", "used": len(self.claims), "limit": self.meeting_limit}
        if path == "/v1/quotas/wechat" and method == "POST":
            h = body["conversation_hmac"]
            assert re.fullmatch(r"[0-9a-f]{64}", h)
            s = self.wsum()
            if s["selection_required"] or (h not in self.wechat and len(self.wechat) >= self.wechat_limit):
                return self.err(409, "WECHAT_LIMIT", "可读取的微信会话已达到额度", quota=s)
            self.wechat.add(h)
            return 200, {"conversation_hmac": h, "allowed_to_read": True, **self.wsum()}
        if path.startswith("/v1/quotas/wechat?"):
            return 200, {**self.wsum(), "conversations": [{"conversation_hmac": h, "allowed_to_read": True} for h in sorted(self.wechat)],
                         "has_more": False, "next_after_id": ""}
        m = re.fullmatch(r"/v1/quotas/wechat/([0-9a-f]{64})", path)
        if m:
            if m.group(1) not in self.wechat:
                return self.err(404, "NOT_FOUND", "没有找到")
            self.wechat.discard(m.group(1))
            self.selection_required = False
            return 200, {"message": "ok", **self.wsum()}
        if path == "/v1/quotas/meetings/claim":
            h = body["meeting_hmac"]
            if h not in self.claims and len(self.claims) >= self.meeting_limit:
                return self.err(409, "MEETING_LIMIT", "本月整理会议场数已用完")
            self.claims.add(h)
            return 200, {"claim_id": "c", "meeting_hmac": h, "claimed_month": "2026-11", "replayed": False}
        if path == "/v1/auth/qr/create":
            return 200, {"id": "qr-1", "status": "pending", "expires_at": "x",
                         "qr_payload": {"type": "superlist-login", "version": 1, "region": "cn", "server": self.url, "qr_token": "q" * 43}}
        return self.err(404, "HTTP_ERROR", "接口不存在")


class CloudAccountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cloud = FakeCloud()
        self.addCleanup(self.cloud.stop)
        self.config = Config(cloud_cn_url=self.cloud.url)

    def login(self):
        out = ca.start_login(self.root, self.config, "cn", "feishu")
        self.assertTrue(out["url"].startswith(self.cloud.url))
        self.assertEqual(ca.poll_login(self.root)["state"], "pending")
        for f in self.cloud.flows.values():
            f["done"] = True
        self.assertEqual(ca.poll_login(self.root)["state"], "done")

    def secrets_on_disk(self):
        return [p for p in (self.root / "state/cloud").rglob("*") if p.is_file() and p.name != ".lock"]

    def test_trial_duration_uses_both_server_dates_even_when_opened_late(self):
        from datetime import datetime, timedelta, timezone
        self.login()
        end = datetime.now(timezone.utc) + timedelta(hours=4)
        cache = ca._read(self.root, "cache.json", {}) or {}
        cache["membership"] = {"subscription": {"trial": True, "expires_at": end.isoformat(),
                                                "period_started_at": (end - timedelta(days=5)).isoformat()}}
        ca._write(self.root, "cache.json", cache)
        view = ca.view(self.root, self.config)
        self.assertEqual((view["days_left"], view["trial_days"], view["trial_ends_at"]), (1, 5, end.isoformat()))

    def test_sign_in_in_the_browser_registers_this_computer_and_keeps_secrets_private(self):
        self.assertFalse(ca.view(self.root, self.config)["logged_in"])
        self.assertEqual([m["provider"] for m in ca.methods(self.root, self.config, "cn")], ["dingtalk", "feishu", "wecom"],
                         "the phone-number sign-in and the QR code are not desktop sign-ins")
        with self.assertRaises(ca.CloudError):
            ca.start_login(self.root, self.config, "cn", "carrier")
        self.login()
        v = ca.view(self.root, self.config)
        self.assertTrue(v["logged_in"])
        self.assertEqual((v["plan"], v["label"], v["device_id"]), ("basic", "飞书账号", "dev-1"))
        self.assertEqual(v["warnings"], ["微信会话数已达到额度的 80%"])
        self.assertEqual(ca.limits(self.root)["source"], "entitlement", "the signed credential was checked against the pinned key")
        page = json.dumps(v, ensure_ascii=False)
        for secret in ("access-", "refresh-", "device-proof", "f" * 48):
            self.assertNotIn(secret, page)
        if os.name == "posix":  # these bits apply to POSIX filesystems
            for path in self.secrets_on_disk():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
            self.assertEqual(stat.S_IMODE((self.root / "state/cloud").stat().st_mode), 0o700)
        ca.logout(self.root)
        self.assertFalse(ca.view(self.root, self.config)["logged_in"])
        self.assertEqual(ca.limits(self.root)["source"], "free")
        self.login()
        self.assertTrue(any(p.endswith("/dev-1/bind") for _, p, _, _ in self.cloud.calls), "the same computer keeps its device")

    def test_this_computer_is_named_plainly_not_after_its_own_name(self):
        out = ca.start_login(self.root, self.config, "cn", "feishu")
        for f in self.cloud.flows.values():
            f["done"] = True
        ca.poll_login(self.root)
        sent = [b for m, p, b, _ in self.cloud.calls if m == "POST" and p == "/v1/devices"]
        self.assertEqual(sent, [{"kind": "desktop", "name": "我的电脑"}])
        self.assertTrue(out["url"])

    @patch.object(ca, "windows", return_value=False)
    def test_eighty_percent_of_the_months_automatic_intake_is_said_once_per_plan_and_month(self, _windows):
        from datetime import datetime
        from agent_matrix import inbox, membership
        from agent_matrix.timeutil import TZ
        membership.record_auto(self.root, 23)
        self.assertEqual(membership.notices(self.root), [], "23 of 30 is not yet 80%")
        membership.record_auto(self.root, 1)
        self.assertEqual(membership.notices(self.root), ["auto_items"])
        self.assertEqual(membership.notices(self.root), [], "once")
        titles = [m["title"] for m in inbox.messages(self.root)]
        self.assertIn("本月自动收进已达 24 / 30 件（免费版），快到上限了", titles)
        self.assertEqual(membership.notices(self.root, now=datetime(2027, 1, 3, tzinfo=TZ)), [], "a new month starts from nothing")
        membership.record_auto(self.root, 24, now=datetime(2027, 1, 3, tzinfo=TZ))
        self.assertEqual(membership.notices(self.root, now=datetime(2027, 1, 3, tzinfo=TZ)), ["auto_items"], "said again in the new month")

    def test_a_credential_signed_by_another_key_or_for_another_computer_is_refused(self):
        self.login()
        held = json.loads((self.root / "state/cloud/entitlement.json").read_text())["credential"]
        key = PUB.hex()
        self.assertTrue(ca.check_credential(held, key, user_id="user-0001", device_id="dev-1", region="cn"))
        self.assertIsNone(ca.check_credential(held, key, user_id="user-0001", device_id="dev-2"))
        self.assertIsNone(ca.check_credential(held, key, user_id="user-0001", device_id="dev-1", now=time.time() + 8 * 86400),
                          "at most 7 days offline")
        head, body, sig = held.split(".")
        tampered = json.loads(base64.urlsafe_b64decode(body + "=="))
        tampered["limits"]["wechat_conversations"] = None
        forged = f"{head}.{_b64(json.dumps(tampered).encode())}.{sig}"
        self.assertIsNone(ca.check_credential(forged, key, user_id="user-0001", device_id="dev-1"))
        self.cloud.seed = bytes(32)   # the server now signs with a different key than the one pinned
        (self.root / "state/cloud/entitlement.json").unlink()
        ca.sync(self.root)
        self.assertEqual(ca.limits(self.root)["source"], "expired")
        self.assertIn("签名校验未通过", ca.view(self.root, self.config)["credential_error"])

    def test_wechat_conversations_over_the_quota_are_held_and_the_owner_picks(self):
        self.login()
        self.assertTrue(ca.wechat_allow(self.root, "wxid_fictional_a", "虚构群甲"))
        self.assertTrue(ca.wechat_allow(self.root, "wxid_fictional_b", "虚构群乙"))
        self.assertFalse(ca.wechat_allow(self.root, "wxid_fictional_c", "虚构好友"))
        sent = [b for _, p, b, _ in self.cloud.calls if p == "/v1/quotas/wechat"]
        self.assertTrue(sent and all(set(b) == {"conversation_hmac"} for b in sent))
        self.assertNotIn("wxid_fictional", json.dumps(self.cloud.calls, ensure_ascii=False), "raw ids never leave this computer")
        self.assertNotIn("虚构群", json.dumps(self.cloud.calls, ensure_ascii=False), "names never leave this computer")
        n = len(self.cloud.calls)
        self.assertFalse(ca.wechat_allow(self.root, "wxid_fictional_c"))
        self.assertEqual(len(self.cloud.calls), n, "a conversation already waiting does not ask the cloud every round")
        v = ca.view(self.root, self.config)
        self.assertEqual(v["wechat_held"], 1)
        pick = ca.wechat_choices(self.root)
        self.assertEqual((pick["limit"], [c["name"] for c in pick["chats"]]), (2, ["虚构群乙", "虚构群甲", "虚构好友"]))
        with self.assertRaises(ca.CloudError):
            ca.wechat_choose(self.root, ["wxid_fictional_a", "wxid_fictional_b", "wxid_fictional_c"])
        ca.wechat_choose(self.root, ["wxid_fictional_a", "wxid_fictional_c"])
        self.assertTrue(ca.wechat_allow(self.root, "wxid_fictional_c"))
        self.assertFalse(ca.wechat_allow(self.root, "wxid_fictional_b"), "the one not kept is no longer read")
        self.assertEqual(len(self.cloud.wechat), 2)
        # downgraded on the cloud: nothing is read until the owner picks again
        self.cloud.selection_required = True
        ca.sync(self.root)
        self.assertFalse(ca.wechat_allow(self.root, "wxid_fictional_a"))
        self.assertTrue(ca.view(self.root, self.config)["selection_required"])
        ca.wechat_choose(self.root, ["wxid_fictional_a"])
        self.assertTrue(ca.wechat_allow(self.root, "wxid_fictional_a"))

    def test_meetings_are_claimed_before_they_are_sorted_and_wait_when_used_up(self):
        self.login()
        self.assertTrue(ca.meeting_allow(self.root, "7000000001", "虚构周会"))
        self.assertTrue(ca.meeting_allow(self.root, "7000000001"), "the same meeting again is not counted twice")
        self.assertFalse(ca.meeting_allow(self.root, "7000000002", "虚构评审"))
        self.assertEqual(ca.meetings_waiting(self.root), [{"id": "7000000002", "topic": "虚构评审"}])
        self.assertNotIn("7000000001", json.dumps(self.cloud.calls))
        self.cloud.meeting_limit = 5   # a new month / a higher plan
        self.assertTrue(ca.meeting_allow(self.root, "7000000002"))
        self.assertEqual(ca.meetings_waiting(self.root), [])

    def test_signed_out_runs_as_the_free_plan_on_this_computer(self):
        from agent_matrix import membership
        self.assertFalse(ca.wechat_allow(self.root, "wxid_0", "虚构会话"), "WeChat is for Pro only")
        self.assertEqual(self.cloud.calls, [], "nothing is sent while signed out")
        lim = membership.limits(self.root)
        self.assertEqual((lim["plan"], lim["max_sources"], lim["wechat_allowed"], lim["monthly_auto_items"]), ("free", 2, False, 30))
        v = ca.view(Path(self.root), Config(cloud_cn_url=""))
        self.assertEqual(v["servers"], {"global": True}, "empty historical settings use the Singapore service")

    def test_the_cloud_out_of_reach_does_not_stop_local_work(self):
        self.login()
        self.cloud.stop()
        self.assertTrue(ca.wechat_allow(self.root, "wxid_offline", "虚构离线会话"), "counted here under the signed limits")
        self.assertTrue(ca.meeting_allow(self.root, "7000000010"))
        ca.sync(self.root)
        v = ca.view(self.root, self.config)
        self.assertTrue(v["logged_in"] and v["offline"])
        self.assertEqual(ca.limits(self.root)["wechat_conversations"], 2)
        back = FakeCloud()
        self.addCleanup(back.stop)
        # the service comes back (here: at a new port; the sign-in and the pinned key move with it)
        acc = json.loads((self.root / "state/cloud/account.json").read_text())
        ca._write(self.root, "account.json", {**acc, "server": back.url})
        pins = json.loads((self.root / "state/cloud/pinned.json").read_text())
        ca._write(self.root, "pinned.json", {back.url: next(iter(pins.values()))})
        back.devices["dev-1"] = {"id": "dev-1", "kind": "desktop", "name": "虚构电脑", "online": True, "revoked_at": None}
        ca.sync(self.root)
        self.assertEqual(len(back.wechat), 1, "what was allowed offline is reported once the cloud is back")
        self.assertEqual(len(back.claims), 1)
        self.assertFalse(ca.view(self.root, self.config)["offline"])

    def test_an_expired_access_token_is_refreshed_once(self):
        self.login()
        acc = json.loads((self.root / "state/cloud/account.json").read_text())
        ca._write(self.root, "account.json", {**acc, "access_token": "stale", "access_until": time.time() + 999})
        ca.devices(self.root)
        self.assertEqual(sum(1 for _, p, _, _ in self.cloud.calls if p == "/v1/auth/refresh"), 1)
        self.assertTrue(json.loads((self.root / "state/cloud/account.json").read_text())["access_token"].startswith("access-"))

    def test_devices_and_the_phone_qr(self):
        self.login()
        ca.rename_device(self.root, "dev-1", "  虚构的   工作电脑 ")
        self.assertEqual(self.cloud.devices["dev-1"]["name"], "虚构的 工作电脑")
        qr = ca.phone_qr(self.root)
        self.assertTrue(qr["svg"].startswith("<svg") and "qr_token" not in qr["svg"])
        ca.remove_device(self.root, "dev-1")
        self.assertFalse(ca.view(self.root, self.config)["logged_in"], "this computer kicked out: signed out here")

    def test_email_code_sign_in_goes_the_same_way_as_the_browser(self):
        self.assertNotIn("email", [m["provider"] for m in ca.methods(self.root, self.config, "cn")], "the server has none")
        self.cloud.email = False
        self.assertNotIn("email", [m["provider"] for m in ca.methods(self.root, self.config, "cn")], "switched on but cannot send")
        with self.assertRaises(ca.CloudError) as said:
            ca.email_code(self.root, self.config, "cn", "wang@example.com")
        self.assertEqual(said.exception.message, "服务器暂未开通邮箱登录")
        self.cloud.email = True
        self.assertIn("email", [m["provider"] for m in ca.methods(self.root, self.config, "cn")])
        for bad, words in (("not-an-email", "邮箱格式不对"), ("broken@example.com", "验证码发送失败，请稍后再试")):
            with self.assertRaises(ca.CloudError) as said:
                ca.email_code(self.root, self.config, "cn", bad)
            self.assertEqual(said.exception.message, words)
        self.assertEqual(ca.email_code(self.root, self.config, "cn", " Wang@Example.com "), {"expires_in": 300})
        with self.assertRaises(ca.CloudError) as said:
            ca.email_code(self.root, self.config, "cn", "wang@example.com")
        self.assertEqual(said.exception.message, "发送太频繁，请稍后再试")
        for code, words in (("12345", "验证码是 6 位数字"), ("000000", "验证码不对，还可以再试 4 次")):
            with self.assertRaises(ca.CloudError) as said:
                ca.email_login(self.root, self.config, "cn", "wang@example.com", code)
            self.assertEqual(said.exception.message, words)
        self.assertFalse(ca.view(self.root, self.config)["logged_in"])
        from agent_matrix import app
        (self.root / "config.yaml").write_text(f"cloud_cn_url: {self.cloud.url}\n")
        status, out = app.cloud_action(self.root, {"op": "email_login", "region": "cn", "email": "wang@example.com", "code": "123456"})
        self.assertEqual(status, 200)
        v = out["cloud"]
        self.assertTrue(v["logged_in"])
        self.assertEqual((v["provider"], v["device_id"], v["plan"]), ("email", "dev-1", "basic"), "device registered, membership read")
        sent = [b for m, p, b, _ in self.cloud.calls if m == "POST" and p == "/v1/devices"]
        self.assertEqual(sent, [{"kind": "desktop", "name": "我的电脑"}])
        self.assertNotIn("123456", json.dumps(v, ensure_ascii=False))
        self.assertEqual(ca.limits(self.root)["source"], "entitlement")

    def test_the_developer_sign_in_is_only_in_a_source_checkout_with_its_switch_on(self):
        import sys
        import agent_matrix
        from agent_matrix import app
        (self.root / "config.yaml").write_text(f"cloud_cn_url: {self.cloud.url}\n")
        gate = {"state": "login", "allowed": False}
        body = {"op": "password_login", "region": "cn", "username": "dev@example.com",
                "password": "fictional-developer-password-0123456789"}
        asked = lambda: [p for _, p, _, _ in self.cloud.calls if p.startswith("/v1/auth/password")]
        with patch.dict(os.environ, {"SUPERLIST_DEV_LOGIN": ""}):
            self.assertNotIn("dev_login", app.login_state(self.root, gate)["settings"]["cloud"], "switch off: no entry")
            self.assertNotEqual(app.cloud_action(self.root, body)[0], 200)
            self.assertEqual(asked(), [], "switch off: the page cannot ask for it either")
            (self.root / "dev-login").touch()   # the switch: an empty file in the data folder
            self.assertTrue(app.login_state(self.root, gate)["settings"]["cloud"]["dev_login"])
            status, out = app.cloud_action(self.root, {**body, "password": "wrong"})
            self.assertEqual((status, out["reply"]), (400, "账号或密码不正确"))
            self.assertFalse(ca.view(self.root, self.config)["logged_in"])
            status, out = app.cloud_action(self.root, body)
            self.assertEqual((status, out["state"]), (200, "done"))
            self.assertEqual(ca.view(self.root, self.config)["provider"], "password")
            self.assertNotIn("fictional-developer-password", json.dumps(out) + "".join(p.read_text() for p in self.secrets_on_disk()))
            ca.logout(self.root)
            calls = len(asked())
            # What packaging leaves: no devlogin module at all. The switch then does nothing.
            saved = agent_matrix.__dict__.pop("devlogin", None)
            try:
                with patch.dict(sys.modules, {"agent_matrix.devlogin": None}):
                    self.assertNotIn("dev_login", app.login_state(self.root, gate)["settings"]["cloud"])
                    self.assertNotEqual(app.cloud_action(self.root, body)[0], 200)
            finally:
                if saved:
                    agent_matrix.devlogin = saved
            self.assertEqual(len(asked()), calls)
        with patch.dict(os.environ, {"SUPERLIST_DEV_LOGIN": "1"}):
            (self.root / "dev-login").unlink()
            self.assertTrue(app.login_state(self.root, gate)["settings"]["cloud"]["dev_login"], "or the environment switch")

    def test_the_local_test_account_only_where_the_server_says_it_is_a_test_environment(self):
        self.cloud.email = True
        for call in (lambda: ca.email_code(self.root, self.config, "cn", "Miles"),
                     lambda: ca.email_login(self.root, self.config, "cn", "Miles", "8888")):
            with self.assertRaises(ca.CloudError) as said:
                call()
            self.assertEqual(said.exception.message, "邮箱格式不对", "a real server: Miles is just not an email address")
        self.assertFalse(any(p.startswith("/v1/auth/email/") for _, p, _, _ in self.cloud.calls), "nothing sent")
        self.cloud.test_login = True
        self.assertTrue([m for m in ca.methods(self.root, self.config, "cn") if m["provider"] == "email"][0]["test_login"])
        self.assertEqual(ca.email_code(self.root, self.config, "cn", "Miles"), {"expires_in": 300})
        with self.assertRaises(ca.CloudError):
            ca.email_login(self.root, self.config, "cn", "wang@example.com", "8888")   # a real address still needs 6 digits
        ca.email_login(self.root, self.config, "cn", "Miles", "8888")
        v = ca.view(self.root, self.config)
        self.assertTrue(v["logged_in"] and v["test_account"])
        self.assertEqual(v["label"], "Miles · 测试账号 · 仅本机")

    def test_the_agreement_links_come_from_one_place(self):
        endpoint = "https://sg.hyperlist.top"
        self.assertEqual(ca.legal(Config()), {"terms": endpoint + "/terms", "privacy": endpoint + "/privacy"})
        self.assertEqual(ca.SITE, endpoint)
        self.assertEqual(ca.legal(self.config)["terms"], ca.SITE + "/terms", "a local test service: the site constant")
        self.assertEqual(ca.legal(Config(cloud_cn_url="https://list.example.com/"))["privacy"], "https://list.example.com/privacy",
                         "a real service: the site follows its domain, so moving the domain is one change")
        self.assertEqual(ca.legal(Config(cloud_cn_url="https://117.72.149.73"))["terms"], ca.SITE + "/terms", "a bare address is not a site")
        self.assertEqual(ca.view(self.root, Config())["legal"]["privacy"], endpoint + "/privacy")

    def test_only_https_or_this_computer_is_trusted_as_the_account_service(self):
        self.assertEqual(ca.servers(Config(cloud_cn_url="http://example.invalid", cloud_global_url="https://list.example.invalid/")),
                         {"global": "https://list.example.invalid"})


class QrTests(unittest.TestCase):
    def test_finder_patterns_and_size(self):
        m = qrsvg.matrix("hi")
        self.assertEqual(len(m), 21)
        self.assertTrue(all(m[0][:7]) and not any(m[1][1:6]) and all(m[2][2:5]))
        long = qrsvg.matrix(json.dumps({"server": "https://list.example.invalid", "qr_token": "x" * 64}))
        self.assertGreater(len(long), 21)
        with self.assertRaises(ValueError):
            qrsvg.matrix("x" * 5000)

    def test_ed25519_rfc8032_vector(self):
        pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = bytes.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        self.assertTrue(ed25519.verify(pk, b"", sig))
        self.assertFalse(ed25519.verify(pk, b"x", sig))
        self.assertEqual(ed25519.public_from_pem(PEM), PUB)


if __name__ == "__main__":
    unittest.main()


class QuotaHookTests(unittest.TestCase):
    """The quotas where the work happens: a held WeChat conversation is never read, a meeting over the month waits."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()

    def test_a_held_conversation_is_not_read_or_filed(self):
        from datetime import datetime
        from types import SimpleNamespace
        from agent_matrix.listen import WechatGate
        from agent_matrix.sources import wechat
        from agent_matrix.timeutil import TZ
        now = datetime(2026, 11, 20, 14, 0, tzinfo=TZ)
        t = int(now.timestamp())
        sessions = [{"chat": "虚构群", "username": "1@chatroom", "is_group": True, "unread": 1, "last_message": "收到", "sender": "甲", "timestamp": t - 60},
                    {"chat": "虚构好友", "username": "wxid_b", "is_group": False, "unread": 1, "last_message": "在吗", "sender": "", "timestamp": t - 30}]
        calls = []

        def run(cli, *args, timeout=0):
            calls.append(args)
            return sessions if args[0] == "sessions" else {"messages": [f"[2026-11-20 13:59] 甲: 虚构消息 {args[1]}"]}
        gate = WechatGate(self.root, SimpleNamespace(_run=run, last_senders=lambda: {}))
        config = Config(owner_name="王小明", wechat_enabled=True, wechat_binary="/x/wechat-cli")
        with patch.object(ca, "limits", lambda root: {**ca.FREE, "wechat_conversations": 1, "wechat_allowed": True}):
            read = wechat.collect(config, {}, now, run=gate.run, senders=gate)
            kept = gate.keep(read["chats"])
        self.assertEqual([c["id"] for c in kept], ["wxid_b"], "the newest first, up to the plan")
        self.assertNotIn(("history", "1@chatroom"), [a[:2] for a in calls], "the conversation over the quota is never opened")
        self.assertEqual(ca.view(self.root, Config())["wechat_held"], 1)

    def test_a_meeting_over_the_month_waits_and_goes_on_when_there_is_room(self):
        from datetime import datetime, timedelta
        from types import SimpleNamespace
        from unittest.mock import Mock
        from agent_matrix.meeting_watch import MeetingQueue, fetch_ready, prepare, release_quota
        from agent_matrix.models import MatrixError
        from agent_matrix.state import State
        from agent_matrix.timeutil import TZ
        state = State(self.root / "state/state.db")
        self.addCleanup(state.close)
        queue, mid = MeetingQueue(state), "1234567890123456789"
        now = datetime(2026, 11, 16, 11, 30, tzinfo=TZ)
        queue.put({"meeting_id": mid, "topic": "虚构周会", "end_time": "2026-11-16 11:00", "note_id": "1"}, now)
        queue.update(mid, status="ready")
        config = Config(owner_name="王小明", transcripts_to_llm_allowed=True, llm_backend="cindy_current")
        client = SimpleNamespace(root=self.root, _exec=Mock())
        with patch.object(ca, "meeting_allow", lambda root, m, topic="": False):
            with self.assertRaises(MatrixError) as said:
                prepare(config, client, queue, mid)
            self.assertEqual(said.exception.code, "meeting_quota")
            client._exec.assert_not_called()
            self.assertEqual(queue.get(mid)["status"], "quota_wait")
            self.assertEqual(fetch_ready(config, client, queue, now), [])
            self.assertEqual(queue.get(mid)["status"], "quota_wait", "not a failure: no retry storm, nothing lost")
            later = datetime.now(TZ) + timedelta(hours=2)
            self.assertEqual(release_quota(self.root, queue, later), [])
        with patch.object(ca, "meeting_allow", lambda root, m, topic="": True):
            self.assertEqual(release_quota(self.root, queue, later + timedelta(hours=2)), [mid])
        self.assertEqual(queue.get(mid)["status"], "ready")

    def test_a_meeting_from_wecom_or_dingtalk_waits_with_its_words_kept_here(self):
        from datetime import datetime
        from agent_matrix.sources import outside
        from agent_matrix.state import State
        from agent_matrix.timeutil import TZ
        state = State(self.root / "state/state.db")
        self.addCleanup(state.close)
        with patch.object(ca, "meeting_allow", lambda root, m, topic="": False):
            mid = outside.put_meeting(self.root, state, "wecom", "k1", {"topic": "虚构会"}, "虚构的会议原文", datetime.now(TZ))
        status, path = state.db.execute("SELECT status, transcript_path FROM meeting_queue WHERE meeting_id=?", (mid,)).fetchone()
        self.assertEqual(status, "quota_wait")
        self.assertTrue((self.root / path).is_file())

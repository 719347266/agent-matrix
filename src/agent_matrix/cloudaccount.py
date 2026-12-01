"""超级清单账号：登录、会员、设备，以及微信会话和会议的额度。

云端只管账号、会员权益和设备；事项、聊天、会议都只在这台电脑上。额度按云端已定的协议：
电脑用本账号专有的本机随机密钥，对会话 / 会议的稳定 ID 做分域 HMAC-SHA256 后上报，名称和原始 ID 不出这台电脑。

没登录、或云端连不上时照常运行：没登录按免费版额度在本机计数；登录后连不上，用云端签过名的
离线权益凭证（Ed25519，最长 7 天）里的额度在本机计数，等连上再补报。

登录凭证、额度密钥、权益凭证都在 state/cloud/ 下，权限 0600；页面只拿到 view() 给出的内容，没有任何令牌。
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import json
import math
import os
import re
from pathlib import Path
import secrets
import socket
import threading
import time
from urllib import error as urlerror, request as urlrequest
from urllib.parse import urlsplit

from . import ed25519, trust
from .timeutil import TZ

FREE = {"plan": "free", "name": "免费版", "wechat_conversations": None, "monthly_meetings": None,
        "max_sources": 2, "wechat_allowed": False, "monthly_auto_items": 30}
PLAN_NAMES = {"free": "免费版", "pro": "Pro", "basic": "Pro", "premium": "Pro"}   # 旧档位并入 Pro
LEGACY_PLANS = {"basic": "pro", "premium": "pro"}


def canonical_plan(name):
    return LEGACY_PLANS.get(name, name)
# 电脑上能用的登录方式；本机号码一键登录只在手机上
DESKTOP_METHODS = {"cn": ("apple", "dingtalk", "feishu", "wecom"), "global": ("apple", "google")}
METHOD_NAMES = {"password": "专用账号", "dingtalk": "钉钉", "feishu": "飞书", "wecom": "企业微信", "google": "Google", "apple": "Apple", "email": "邮箱"}
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
REGIONS = {"cn": "国内", "global": "海外"}
WECHAT_DOMAIN, MEETING_DOMAIN = b"wechat\x00", b"meeting\x00"
OFFLINE_TEXT = "账号服务暂时连不上"
# 官网（用户协议、隐私政策）。配了正式的国内账号服务地址（HTTPS 域名）就跟它走；迁域名只改这里和部署配置
SITE = "https://sg.hyperlist.top"
TIMEOUT = 10
_lock = threading.RLock()
_depth = threading.local()


class CloudError(Exception):
    """The cloud said no, in its own words (Chinese, meant for the owner)."""

    def __init__(self, status, code, message, data=None):
        super().__init__(message)
        self.status, self.code, self.message, self.data = status, code, message, data or {}


class Unreachable(CloudError):
    def __init__(self):
        super().__init__(0, "UNREACHABLE", OFFLINE_TEXT)


# ---------- local files (0600, never shown to the page) ----------

def folder(root):
    d = Path(root) / "state" / "cloud"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _read(root, name, default=None):
    try:
        return json.loads((folder(root) / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(root, name, data):
    path = folder(root) / name
    tmp = path.with_name(f".{name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _drop(root, name):
    (folder(root) / name).unlink(missing_ok=True)


@contextmanager
def _guard(root):
    """One writer at a time across the page server and the background (they are separate threads, maybe processes)."""
    with _lock:
        outer = not getattr(_depth, "n", 0)
        _depth.n = getattr(_depth, "n", 0) + 1
        lock = open(folder(root) / ".lock", "a") if outer else None
        try:
            if lock:
                try:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX)
                except ImportError:   # Windows: the in-process lock is the one that matters there
                    pass
            yield
        finally:
            _depth.n -= 1
            if lock:
                lock.close()


def account(root):
    data = _read(root, "account.json")
    return data if isinstance(data, dict) and data.get("refresh_token") and data.get("server") else None


def _key(root, user_id):
    """This account's own random key for the HMACs; made once, kept on this computer only."""
    path = folder(root) / "keys" / f"{user_id}.key"
    if not path.is_file():
        path.parent.mkdir(exist_ok=True)
        os.chmod(path.parent, 0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    return bytes.fromhex(path.read_text().strip())


def digest(root, user_id, domain, raw_id):
    return hmac.new(_key(root, user_id), domain + str(raw_id).encode("utf-8"), hashlib.sha256).hexdigest()


# ---------- where the account service is ----------

def servers(config):
    out = {"cn": os.environ.get("SUPERLIST_CLOUD_CN") or getattr(config, "cloud_cn_url", ""),
           "global": os.environ.get("SUPERLIST_CLOUD_GLOBAL") or getattr(config, "cloud_global_url", "")}
    if (out["cn"] or "").rstrip("/") in {"https://hyperlist.replog.top", SITE} and not os.environ.get("SUPERLIST_CLOUD_CN"):
        out["cn"] = ""
    if not any(out.values()):
        out["global"] = SITE
    return {k: v.rstrip("/") for k, v in out.items() if v and _usable(v)}


def _usable(url):
    u = urlsplit(url)
    return bool(u.hostname) and not u.username and (u.scheme == "https" or u.scheme == "http" and u.hostname in {"127.0.0.1", "localhost", "::1"})


def site_root(config):
    """Use the configured HTTPS service for the legal pages."""
    available = servers(config)
    u = urlsplit(available.get("cn") or available.get("global") or "")
    host = u.hostname or ""
    if u.scheme == "https" and host and not re.fullmatch(r"[\d.:]+|localhost", host):
        return f"https://{host}"
    return SITE


def legal(config):
    root = site_root(config)
    return {"terms": root + "/terms", "privacy": root + "/privacy"}


def _http(server, method, path, body=None, token=None, timeout=TIMEOUT):
    data = None if body is None else json.dumps(body).encode()
    req = urlrequest.Request(server + path, data=data, method=method,
                             headers={"Content-Type": "application/json", "Accept": "application/json",
                                      **({"Authorization": "Bearer " + token} if token else {})})
    local = urlsplit(server).hostname in {"127.0.0.1", "localhost", "::1"}
    opener = urlrequest.build_opener(urlrequest.ProxyHandler({})) if local else urlrequest.build_opener()
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urlerror.HTTPError as exc:
        try:
            payload = json.loads(exc.read() or b"{}")
        except ValueError:
            payload = {}
        finally:
            exc.close()
        err = payload.get("error") if isinstance(payload, dict) else None
        err = err if isinstance(err, dict) else {}
        raise CloudError(exc.code, str(err.get("code") or "HTTP_ERROR"),
                         str(err.get("message") or "账号服务返回错误，请稍后重试"), err) from None
    except (urlerror.URLError, TimeoutError, ConnectionError, socket.timeout, ValueError, OSError):
        raise Unreachable() from None


def _save_tokens(root, acc, data):
    acc = {**acc, "access_token": data["access_token"], "refresh_token": data["refresh_token"],
           "access_until": time.time() + int(data.get("expires_in") or 3600) - 60}
    if data.get("device_id"):
        acc["device_id"] = data["device_id"]
    _write(root, "account.json", acc)
    return acc


def _refresh(root, used_access):
    with _guard(root):
        acc = account(root)
        if not acc:
            raise CloudError(401, "LOGIN_REQUIRED", "请重新登录")
        if acc.get("access_token") != used_access and acc.get("access_until", 0) > time.time():
            return acc   # another thread refreshed already
        try:
            data = _http(acc["server"], "POST", "/v1/auth/refresh", {"refresh_token": acc["refresh_token"]})
        except CloudError as exc:
            if exc.status in (400, 401, 403):   # the sign-in is over (expired, kicked out): this computer is signed out
                _signed_out(root, "登录已失效，请重新登录")
            raise
        return _save_tokens(root, acc, data)


def call(root, method, path, body=None):
    acc = account(root)
    if not acc:
        raise CloudError(401, "LOGIN_REQUIRED", "请先登录超级清单账号")
    if acc.get("access_until", 0) <= time.time():
        acc = _refresh(root, acc.get("access_token"))
    try:
        return _http(acc["server"], method, path, body, acc["access_token"])
    except CloudError as exc:
        if exc.status != 401:
            raise
    acc = _refresh(root, acc.get("access_token"))
    return _http(acc["server"], method, path, body, acc["access_token"])


def _signed_out(root, why=""):
    for name in ("account.json", "cache.json", "entitlement.json"):
        _drop(root, name)
    if why:
        _write(root, "notice.json", {"text": why, "at": time.time()})


# ---------- sign-in ----------

def methods(root, config, region):
    server = servers(config).get(region)
    if not server:
        raise CloudError(503, "SERVER_NOT_SET", "账号服务尚未配置")
    data = _http(server, "GET", "/v1/auth/methods")
    ready = {m.get("provider"): bool(m.get("configured")) for m in data.get("methods") or [] if isinstance(m, dict)}
    out = []
    for entry in data.get("methods") or []:
        p = entry.get("provider")
        if p not in METHOD_NAMES or p == "email":
            continue
        out.append({"provider":p,"name":METHOD_NAMES[p],"configured":bool(entry.get("configured")),
                    **({k:entry.get(k) for k in ("native","browser","client_ids")} if p=="apple" else {})})
    if ready.get("email"):   # only when the server can really send the code
        test = any(m.get("provider") == "email" and m.get("test_login") for m in data.get("methods") or [] if isinstance(m, dict))
        out.append({"provider": "email", "name": METHOD_NAMES["email"], "configured": True, **({"test_login": True} if test else {})})
    return out


def _test_login(root, config, region):
    """The server says it is a local test environment with its test account (never a real deployment)."""
    try:
        return any(m.get("test_login") for m in methods(root, config, region) if m["provider"] == "email")
    except CloudError:
        return False


EMAIL_SAYS = {"LOGIN_DISABLED": "服务器暂未开通邮箱登录", "LOGIN_NOT_CONFIGURED": "服务器暂未开通邮箱登录",
              "DELIVERY_UNAVAILABLE": "验证码发送失败，请稍后再试", "CODE_EXPIRED": "验证码已过期，请重新获取"}


def _email_error(exc, sending):
    """One sentence for whatever the server said about an email sign-in."""
    if isinstance(exc, Unreachable):
        return CloudError(0, "UNREACHABLE", OFFLINE_TEXT)
    if exc.code == "CODE_INCORRECT":
        left = (exc.data or {}).get("remaining_attempts")
        return CloudError(exc.status, exc.code, f"验证码不对，还可以再试 {left} 次" if left else "验证码不对，请重新获取")
    if exc.code in EMAIL_SAYS:
        return CloudError(exc.status, exc.code, EMAIL_SAYS[exc.code])
    if exc.status == 429:
        return CloudError(exc.status, exc.code, "发送太频繁，请稍后再试" if sending else "操作太频繁，请稍后再试")
    if exc.status == 422:
        return CloudError(exc.status, exc.code, "邮箱格式不对" if sending else "邮箱或验证码格式不对")
    return CloudError(exc.status, exc.code, "邮箱登录没有成功，请稍后再试")


def _email_server(config, region):
    server = servers(config).get(region)
    if not server:
        raise CloudError(503, "SERVER_NOT_SET", "账号服务尚未配置")
    return server


def email_code(root, config, region, address):
    """Ask the server to mail a 6-digit code. The code never comes back here."""
    address = str(address or "").strip().lower()
    if not EMAIL.match(address) and not (re.fullmatch(r"[a-z0-9_.-]{1,40}", address) and _test_login(root, config, region)):
        raise CloudError(400, "EMAIL_INVALID", "邮箱格式不对")
    try:
        data = _http(_email_server(config, region), "POST", "/v1/auth/email/code", {"destination": address}, timeout=30)
    except CloudError as exc:
        raise _email_error(exc, True) from None
    return {"expires_in": int(data.get("expires_in") or 300)}


def password_login(root, config, region, username, password, device_name=None):
    server = _email_server(config, region)
    if not isinstance(password, str) or not 1 <= len(password) <= 256:
        raise CloudError(400, "PASSWORD_INVALID", "请输入专用账号密码")
    data = _http(server, "POST", "/v1/auth/password/login", {"username": username, "password": password})
    _drop(root, "pending.json")
    switched = _finish_login(root, {"server": server, "region": region, "provider": "password"}, data, device_name,
                             label=str(username or "").strip().lower())
    return {"state": "done", "switch": switched}


def email_login(root, config, region, address, code, device_name=None):
    """Sign in with the mailed code: the same way on from here as a browser sign-in (tokens, device, membership)."""
    address, code = str(address or "").strip().lower(), str(code or "").strip()
    test = not (EMAIL.match(address) and re.fullmatch(r"\d{6}", code)) and _test_login(root, config, region)
    if not EMAIL.match(address) and not (test and re.fullmatch(r"[a-z0-9_.-]{1,40}", address)):
        raise CloudError(400, "EMAIL_INVALID", "邮箱格式不对")
    if not re.fullmatch(r"\d{6}", code) and not (test and re.fullmatch(r"\d{4,6}", code)):
        raise CloudError(400, "CODE_INVALID", "验证码是 6 位数字")
    server = _email_server(config, region)
    try:
        data = _http(server, "POST", "/v1/auth/email/login", {"destination": address, "code": code})
    except CloudError as exc:
        raise _email_error(exc, False) from None
    _drop(root, "pending.json")
    switched = _finish_login(root, {"server": server, "region": region, "provider": "email"}, data, device_name, label=address)
    return {"state": "done", "switch": switched}


def start_login(root, config, region, provider):
    """Begin a browser sign-in. Returns the address to open; the flow's own secret stays in a 0600 file."""
    if region not in DESKTOP_METHODS or provider not in METHOD_NAMES or provider in {"email", "password"}:
        raise CloudError(400, "METHOD_UNKNOWN", "这台电脑上不能用这个方式登录")
    server = servers(config).get(region)
    if not server:
        raise CloudError(503, "SERVER_NOT_SET", "账号服务尚未配置")
    available = next((m for m in methods(root,config,region) if m["provider"]==provider),None)
    if not available or not available["configured"] or (provider=="apple" and not available.get("browser")):
        raise CloudError(503,"LOGIN_NOT_CONFIGURED","此登录方式尚未配置，请使用邮箱验证码")
    flow = _http(server, "POST", f"/v1/auth/{provider}/start", {"mode":"browser"} if provider=="apple" else None)
    url = str(flow.get("authorization_url") or "")
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise CloudError(503, "BROWSER_FLOW_MISSING", f"{METHOD_NAMES[provider]}登录暂不支持在电脑上完成，请换一种方式")
    _write(root, "pending.json", {"server": server, "region": region, "provider": provider, "state": flow["state"],
                                  "flow_token": flow["flow_token"], "until": time.time() + 300})
    return {"url": url, "provider": provider}


def start_apple_native(root, config, region, client_id):
    available=next((m for m in methods(root,config,region) if m["provider"]=="apple"),{})
    if not available.get("configured") or not available.get("native") or client_id not in (available.get("client_ids") or []):
        raise CloudError(503,"APPLE_NATIVE_UNAVAILABLE","此 App 的 Apple 登录尚未配置，请使用邮箱验证码")
    server=_email_server(config,region)
    flow=_http(server,"POST","/v1/auth/apple/start",{"mode":"native","client_id":client_id})
    if flow.get("client_id")!=client_id or flow.get("mode")!="native":
        raise CloudError(503,"APPLE_FLOW_INVALID","Apple 登录配置不匹配")
    _write(root,"pending.json",{"server":server,"region":region,"provider":"apple","mode":"native","state":flow["state"],"flow_token":flow["flow_token"],"until":time.time()+300})
    return {"state":flow["state"],"nonce":flow["nonce"],"client_id":client_id}


def complete_apple_native(root, state, id_token, code):
    p=pending(root)
    if not p or p.get("mode")!="native" or p.get("state")!=state:
        raise CloudError(400,"LOGIN_FLOW_EXPIRED","Apple 登录请求已过期，请重新开始")
    if not isinstance(id_token,str) or not 1<=len(id_token)<=16384 or not isinstance(code,str) or not 1<=len(code)<=4096:
        raise CloudError(400,"APPLE_CREDENTIAL_INVALID","Apple 未返回完整凭据，请重新登录")
    data=_http(p["server"],"POST","/v1/auth/apple/complete",{"state":p["state"],"flow_token":p["flow_token"],"id_token":id_token,"code":code})
    _drop(root,"pending.json")
    switched=_finish_login(root,p,data)
    return {"state":"done","switch":switched}


def pending(root):
    p = _read(root, "pending.json")
    if not isinstance(p, dict):
        return None
    if p.get("until", 0) <= time.time():
        _drop(root, "pending.json")
        return None
    return p


def cancel_login(root):
    p = pending(root)
    if p:
        try:
            _http(p["server"],"POST",f"/v1/auth/{p['provider']}/cancel",{"state":p["state"],"flow_token":p["flow_token"]})
        except CloudError:
            pass  # Local cancellation is immediate; expired remote flows cannot be redeemed here.
    _drop(root,"pending.json")


def poll_login(root, device_name=None):
    """Ask whether the browser sign-in finished. "pending" until the owner approves in the browser."""
    p = pending(root)
    if not p:
        return {"state": "expired"}
    try:
        data = _http(p["server"], "POST", f"/v1/auth/{p['provider']}/complete",
                     {"state": p["state"], "flow_token": p["flow_token"]})
    except CloudError as exc:
        if exc.code == "AUTHORIZATION_PENDING":
            return {"state": "pending"}
        if isinstance(exc, Unreachable):
            raise
        _drop(root, "pending.json")
        raise
    _drop(root, "pending.json")
    switched = _finish_login(root, p, data, device_name)
    return {"state": "done", "switch": switched}


DEVICE_NAME = "我的电脑"   # the computer's own name is not sent; the owner renames it in 设备 if they like


def _finish_login(root, p, data, name=None, label=""):
    """Sign-in done: everything from here goes into this account's own space (its data follows the account).
    Returns True when that is another space than the one running now (the background then restarts into it)."""
    from . import spaces
    _, switched = spaces.for_login(root, p["server"], data["user_id"], label,
                                   land=lambda target: _land(target, p, data, name))
    return switched


def _land(root, p, data, name=None):
    with _guard(root):
        acc = _save_tokens(root, {"server": p["server"], "region": p["region"], "provider": p["provider"],
                                  "user_id": data["user_id"], "since": time.time()}, data)
    devices = _read(root, "devices.json", {}) or {}
    mine = devices.get(acc["user_id"]) or {}
    result = None
    if mine.get("device_id") and mine.get("device_token"):
        try:   # the same computer signing in again keeps its device (and its pairing with the phone)
            result = call(root, "POST", f"/v1/devices/{mine['device_id']}/bind", {"device_token": mine["device_token"]})
        except CloudError:
            result = None
    if result is None:
        result = call(root, "POST", "/v1/devices", {"kind": "desktop", "name": (name or DEVICE_NAME)[:80]})
    device = result.get("device") or {}
    token = result.get("device_token") or mine.get("device_token")
    devices[acc["user_id"]] = {"device_id": device.get("id"), "device_token": token}
    _write(root, "devices.json", devices)
    with _guard(root):
        acc = {**account(root), "device_id": device.get("id")}
        _write(root, "account.json", acc)
    _key(root, acc["user_id"])
    _drop(root, "notice.json")
    _mark_unsynced(root)
    try:
        sync(root)
    except CloudError:
        pass


def logout(root):
    acc = account(root)
    if acc:
        try:
            call(root, "POST", "/v1/auth/logout")
        except CloudError:
            pass   # signed out here either way; the cloud ends the session when it next sees it
    _signed_out(root)
    _mark_unsynced(root)


# ---------- membership credential (Ed25519, checked against the pinned key) ----------

def _b64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pinned(root, acc, fetch=True):
    keys = _read(root, "pinned.json", {}) or {}
    key = keys.get(acc["server"])
    if key or not fetch:
        return key
    data = _http(acc["server"], "GET", "/.well-known/entitlement-key")
    if data.get("algorithm") != "EdDSA":
        raise CloudError(502, "KEY_INVALID", "账号服务的签名公钥格式不对")
    raw = ed25519.public_from_pem(data["public_key_pem"])
    if not trust.trusted(raw.hex(), acc["server"]):   # only the keys built into the program: a server of one's own cannot sign Pro
        raise CloudError(502, "KEY_UNTRUSTED", "账号服务的签名公钥不是超级清单内置的，暂按免费版额度运行")
    keys[acc["server"]] = {"kid": data.get("kid"), "key": raw.hex(), "region": data.get("region")}
    _write(root, "pinned.json", keys)   # trusted from the first time on: a later different key is refused
    return keys[acc["server"]]


def credential_problem(credential, key, *, user_id, device_id, region=None, now=None):
    """Why a membership credential cannot be used here ("" when it can): not signed by `key` (hex) → tampered;
    another account or computer → mismatch; over its at most 7 days → expired; issued "in the future" → clock."""
    try:
        head, body, sig = credential.split(".")
        header, claims = json.loads(_b64(head)), json.loads(_b64(body))
        if header.get("alg") != "EdDSA" or not ed25519.verify(bytes.fromhex(key), f"{head}.{body}".encode(), _b64(sig)):
            return "tampered"
    except (ValueError, TypeError, AttributeError):
        return "tampered"
    now = time.time() if now is None else now
    if not (claims.get("type") == "entitlement" and claims.get("aud") == "superlist-desktop-entitlement"
            and isinstance(claims.get("exp"), (int, float)) and isinstance(claims.get("iat"), (int, float))
            and claims["exp"] - claims["iat"] <= 7 * 86400 + 60 and isinstance(claims.get("limits"), dict)):
        return "tampered"
    if claims.get("sub") != user_id or claims.get("device_id") != device_id or region is not None and claims.get("iss") != f"superlist:{region}":
        return "mismatch"
    if now < claims["iat"] - 300:
        return "clock"
    if now >= claims["exp"]:
        return "expired"
    return ""


def check_credential(credential, key, *, user_id, device_id, region=None, now=None):
    """The claims of a membership credential, or None unless it is signed by `key` (hex), is for this account and
    computer, and is still within its at most 7 days."""
    if credential_problem(credential, key, user_id=user_id, device_id=device_id, region=region, now=now):
        return None
    return json.loads(_b64(credential.split(".")[1]))


# ---------- the clock: a credential cannot be kept alive by turning the computer's clock back ----------

CLOCK_SLACK = 600   # ten minutes of drift is normal (sleep, time sync)


def _seen(root, held=None):
    """The latest time this computer is known to have reached: what it noted itself, and the server's own signed time."""
    seen = float((_read(root, "clock.json", {}) or {}).get("t") or 0)
    try:
        seen = max(seen, float(json.loads(_b64(str((held or {}).get("credential", "")).split(".")[1])).get("iat") or 0))
    except (ValueError, TypeError, IndexError, AttributeError):
        pass
    return seen


def _note_time(root, now, seen):
    if now > seen + 300:
        try:
            _write(root, "clock.json", {"t": now})
        except OSError:
            pass


def rolled_back(root, now=None):
    """Is the clock now well behind a time this computer already reached?"""
    now = time.time() if now is None else now
    return now < _seen(root, _read(root, "entitlement.json")) - CLOCK_SLACK


def _fetch_entitlement(root, acc):
    pin = _pinned(root, acc)
    data = call(root, "POST", "/v1/membership/entitlement")
    claims = check_credential(data.get("credential", ""), pin["key"], user_id=acc["user_id"], device_id=acc.get("device_id"),
                              region=pin.get("region"))
    if not claims:
        raise CloudError(502, "CREDENTIAL_INVALID", "会员凭证签名校验未通过，暂按免费版额度运行")
    _write(root, "entitlement.json", {"credential": data["credential"], "user_id": acc["user_id"]})
    return claims


def credential_state(root, acc=None, now=None):
    """(claims or None, why not): "" ok, "signed_out", "none" (no credential yet), "untrusted_key" (the pinned key is
    not one built in: pinned.json changed), "tampered", "mismatch", "expired", "clock" (turned back)."""
    acc = acc or account(root)
    if not acc:
        return None, "signed_out"
    held = _read(root, "entitlement.json")
    if not isinstance(held, dict) or not held.get("credential"):
        return None, "none"
    if held.get("user_id") != acc["user_id"]:
        return None, "mismatch"
    pin = _pinned(root, acc, fetch=False)
    if not pin:
        return None, "none"
    if not trust.trusted(pin.get("key"), acc["server"]):
        return None, "untrusted_key"
    real = now is None
    now = time.time() if real else now
    seen = _seen(root, held)
    if now < seen - CLOCK_SLACK:
        return None, "clock"
    why = credential_problem(held["credential"], pin["key"], user_id=acc["user_id"], device_id=acc.get("device_id"),
                             region=pin.get("region"), now=now)
    if why:
        return None, why
    if real:
        _note_time(root, now, seen)
    return json.loads(_b64(held["credential"].split(".")[1])), ""


def entitlement(root, acc=None, now=None):
    return credential_state(root, acc, now)[0]


def windows():
    """The Windows edition runs the same limits as anywhere (a paying member stays one) but shows nothing about plans."""
    return os.name == "nt"


def limits(root):
    """What this computer may read now: the signed credential's limits, else the free plan's."""
    acc = account(root)
    claims, why = credential_state(root, acc) if acc else (None, "signed_out")
    if not claims:
        return {**FREE, "source": "expired" if acc else "free", "reason": why}
    lim = claims["limits"]
    plan = canonical_plan(claims.get("plan", "free"))
    pro = plan != "free"
    return {"plan": plan, "name": PLAN_NAMES.get(plan, plan),
            "wechat_conversations": lim.get("wechat_conversations"), "monthly_meetings": lim.get("monthly_meetings"),
            "max_sources": lim.get("max_sources") if "max_sources" in lim else (None if pro else 2),
            "wechat_allowed": lim.get("wechat_allowed") if "wechat_allowed" in lim else pro,
            "monthly_auto_items": lim.get("monthly_auto_items") if "monthly_auto_items" in lim else (None if pro else 30),
            "source": "entitlement", "until": claims["exp"]}


# ---------- WeChat conversations ----------

def _chats(root):
    data = _read(root, "wechat.json", {}) or {}
    data.setdefault("chats", {})
    return data


def _month(now=None):
    return (now or datetime.now(TZ)).strftime("%Y-%m")


def _mark_unsynced(root):
    """A different account (or none): what was allowed is reported again under the new one."""
    with _guard(root):
        acc, data = account(root), _chats(root)
        uid = acc["user_id"] if acc else ""
        if data.get("user") != uid:
            data["user"], data["selection_required"] = uid, False
            for c in data["chats"].values():
                c["synced"] = False
            _write(root, "wechat.json", data)
        meetings = _read(root, "meetings.json", {}) or {}
        if meetings.get("_user") != uid:
            meetings["_user"] = uid
            for k, m in meetings.items():
                if isinstance(m, dict):
                    m["synced"] = False
            _write(root, "meetings.json", meetings)


def wechat_allow(root, chat_id, name=""):
    """May this conversation be read? Registers it against the quota the first time; held ones are not read."""
    chat_id = str(chat_id)
    if limits(root).get("wechat_allowed") is False:
        return False   # 微信仅 Pro 可用：免费版不读，已有数据和授权都不动
    with _guard(root):
        data = _chats(root)
        c = data["chats"].get(chat_id) or {"name": name, "allowed": False, "synced": False}
        if name:
            c["name"] = str(name)[:80]
        if data.get("selection_required"):
            data["chats"][chat_id] = {**c, "held": not c.get("allowed")}
            _write(root, "wechat.json", data)
            return False   # over the plan after a downgrade: nothing is read until the owner picks what to keep
        if c.get("allowed"):
            if c.get("name") != data["chats"].get(chat_id, {}).get("name"):
                data["chats"][chat_id] = c
                _write(root, "wechat.json", data)
            return True
        lim = limits(root)["wechat_conversations"]
        used = sum(1 for x in data["chats"].values() if x.get("allowed"))
        acc = account(root)
        if c.get("held") and lim is not None and used >= lim:
            return False   # already waiting for room: no need to ask the cloud every round
        verdict = None
        if acc:
            try:
                r = call(root, "POST", "/v1/quotas/wechat", {"conversation_hmac": digest(root, acc["user_id"], WECHAT_DOMAIN, chat_id)})
                verdict, c["synced"] = bool(r.get("allowed_to_read")), True
                data["server"] = {"used": r.get("used"), "limit": r.get("limit")}
            except CloudError as exc:
                if exc.code == "WECHAT_LIMIT":
                    verdict = False
                    quota = (exc.data or {}).get("quota") or {}
                    data["server"] = {"used": quota.get("used"), "limit": quota.get("limit")}
                    data["selection_required"] = bool(quota.get("selection_required"))
                elif not isinstance(exc, Unreachable):
                    verdict = None
        if verdict is None:   # not signed in, or the cloud cannot be reached: counted here, reported later
            verdict = lim is None or used < lim
            c["synced"] = False
        c.update(allowed=verdict, held=not verdict, **({"held_at": time.time()} if not verdict else {}))
        data["chats"][chat_id] = c
        _write(root, "wechat.json", data)
        return verdict


def wechat_choices(root):
    data, lim = _chats(root), limits(root)
    rows = [{"id": k, "name": v.get("name") or "未命名会话", "allowed": bool(v.get("allowed")), "held": bool(v.get("held"))}
            for k, v in data["chats"].items() if v.get("allowed") or v.get("held")]
    rows.sort(key=lambda r: (not r["allowed"], r["name"]))
    others = [h for h in data.get("other_hmacs") or []]
    return {"limit": lim["wechat_conversations"], "used": sum(r["allowed"] for r in rows) + len(others),
            "selection_required": bool(data.get("selection_required")), "chats": rows, "other": len(others)}


def wechat_choose(root, keep, drop_other=True):
    """Keep exactly these conversations (up to the limit); the rest are not read any more. Items already made stay."""
    keep = [str(k) for k in keep]
    lim = limits(root)["wechat_conversations"]
    if lim is not None and len(keep) > lim:
        raise CloudError(400, "TOO_MANY", f"当前最多保留 {lim} 个会话")
    acc = account(root)
    with _guard(root):
        data = _chats(root)
        chats = data["chats"]
        unknown = [k for k in keep if k not in chats]
        if unknown:
            raise CloudError(400, "UNKNOWN_CHAT", "列表已变化，请刷新后重选")
        if acc:   # remove first, so the kept ones fit
            gone = [k for k, v in chats.items() if v.get("allowed") and k not in keep]
            hmacs = [digest(root, acc["user_id"], WECHAT_DOMAIN, k) for k in gone] + (data.get("other_hmacs") or [] if drop_other else [])
            for h in hmacs:
                try:
                    call(root, "DELETE", f"/v1/quotas/wechat/{h}")
                except CloudError as exc:
                    if exc.status != 404:
                        raise
            if drop_other:
                data["other_hmacs"] = []
        for k, v in chats.items():
            if k not in keep and (v.get("allowed") or v.get("held")):
                v.update(allowed=False, held=True)
        data["selection_required"] = False
        _write(root, "wechat.json", data)
    for k in keep:
        with _guard(root):
            data = _chats(root)
            data["chats"][k].update(allowed=False, held=False)
            _write(root, "wechat.json", data)
        wechat_allow(root, k)
    return wechat_choices(root)


def _sync_wechat(root, acc):
    data = _chats(root)
    for k, v in list(data["chats"].items()):
        if v.get("allowed") and not v.get("synced"):
            try:
                call(root, "POST", "/v1/quotas/wechat", {"conversation_hmac": digest(root, acc["user_id"], WECHAT_DOMAIN, k)})
                v["synced"] = True
            except CloudError as exc:
                if exc.code != "WECHAT_LIMIT":
                    raise
                v.update(allowed=False, held=True, synced=False)
    mine = {digest(root, acc["user_id"], WECHAT_DOMAIN, k) for k, v in data["chats"].items() if v.get("allowed")}
    listed, after = [], ""
    while True:
        page = call(root, "GET", f"/v1/quotas/wechat?limit=500&after_id={after}")
        listed += [c["conversation_hmac"] for c in page.get("conversations") or []]
        if not page.get("has_more"):
            break
        after = page.get("next_after_id") or ""
    with _guard(root):
        fresh = _chats(root)
        for k, v in data["chats"].items():
            if k in fresh["chats"]:
                fresh["chats"][k].update(allowed=v.get("allowed"), held=v.get("held"), synced=v.get("synced"))
        fresh["selection_required"] = bool(page.get("selection_required"))
        fresh["other_hmacs"] = [h for h in listed if h not in mine]   # allowed on another computer of this account
        fresh["server"] = {"used": page.get("used"), "limit": page.get("limit")}
        _write(root, "wechat.json", fresh)
    return page


# ---------- meetings ----------

def meeting_allow(root, meeting_id, topic=""):
    """May this meeting be sorted out now? Claimed once per meeting; when the month's are used up it waits, not lost."""
    mid = str(meeting_id)
    with _guard(root):
        data = _read(root, "meetings.json", {}) or {}
        m = data.get(mid) if isinstance(data.get(mid), dict) else {}
        if m.get("state") in ("claimed", "local"):
            return True
        acc, verdict = account(root), None
        if acc:
            try:
                r = call(root, "POST", "/v1/quotas/meetings/claim", {"meeting_hmac": digest(root, acc["user_id"], MEETING_DOMAIN, mid)})
                m.update(state="claimed", month=r.get("claimed_month") or _month(), synced=True)
                verdict = True
            except CloudError as exc:
                if exc.code == "MEETING_LIMIT":
                    verdict = False
                elif not isinstance(exc, Unreachable):
                    verdict = False
        if verdict is None:
            lim, month = limits(root)["monthly_meetings"], _month()
            used = sum(1 for k, x in data.items() if isinstance(x, dict) and x.get("month") == month and x.get("state") in ("claimed", "local"))
            verdict = lim is None or used < lim
            if verdict:
                m.update(state="local", month=month, synced=False)
        if not verdict:
            m.update(state="waiting", since=m.get("since") or time.time())
        if topic:
            m["topic"] = str(topic)[:80]
        data[mid] = m
        _write(root, "meetings.json", data)
        return verdict


def _sync_meetings(root, acc):
    data = _read(root, "meetings.json", {}) or {}
    for mid, m in data.items():
        if isinstance(m, dict) and m.get("state") == "local" and not m.get("synced"):
            try:
                call(root, "POST", "/v1/quotas/meetings/claim", {"meeting_hmac": digest(root, acc["user_id"], MEETING_DOMAIN, mid)})
            except CloudError as exc:
                if exc.code != "MEETING_LIMIT":
                    raise   # already sorted out while offline: kept, nothing to undo
            m["synced"] = True
    with _guard(root):
        fresh = _read(root, "meetings.json", {}) or {}
        for mid, m in data.items():
            if isinstance(m, dict) and isinstance(fresh.get(mid), dict) and m.get("synced"):
                fresh[mid]["synced"] = True
        _write(root, "meetings.json", fresh)


def meetings_waiting(root):
    data = _read(root, "meetings.json", {}) or {}
    return [{"id": k, "topic": m.get("topic") or "会议"} for k, m in data.items() if isinstance(m, dict) and m.get("state") == "waiting"]


# ---------- sync with the cloud (background, about once a minute) ----------

def sync(root, full=True):
    """Heartbeat, a fresh membership credential when it runs low, what was counted offline, and what the page shows."""
    acc = account(root)
    if not acc:
        return None
    cache = _read(root, "cache.json", {}) or {}
    try:
        call(root, "POST", "/v1/devices/heartbeat")
        claims = entitlement(root, acc)
        if not claims or claims["exp"] - time.time() < 3 * 86400:
            try:
                _fetch_entitlement(root, acc)
            except CloudError as exc:
                if isinstance(exc, Unreachable):
                    raise
                cache["credential_error"] = exc.message
        _sync_meetings(root, acc)
        if full or not cache.get("membership"):
            _sync_wechat(root, acc)
            membership = call(root, "GET", "/v1/membership")
            held = entitlement(root, acc)
            if held and (held.get("plan") != membership.get("plan") or membership.get("limits") is not None and held.get("limits") != membership.get("limits")):
                _fetch_entitlement(root, acc)   # the plan changed (upgrade, early downgrade): new limits at once
            cache.update(identities=call(root, "GET", "/v1/account/identities").get("identities"), profile=call(root,"GET","/v1/account"), membership=membership,
                         devices=call(root, "GET", "/v1/devices").get("devices"),
                         meetings=call(root, "GET", "/v1/quotas/meetings"))
            cache.pop("credential_error", None) if entitlement(root, acc) else None
        cache.update(offline=False, at=time.time())
    except Unreachable:
        cache.update(offline=True, offline_since=cache.get("offline_since") if cache.get("offline") else time.time())
    except CloudError as exc:
        if not account(root):
            return None   # the sign-in ended (kicked out on another device): signed out here
        cache["error"] = exc.message
    else:
        cache.pop("error", None)
        cache.pop("offline_since", None)
    if account(root):
        _write(root, "cache.json", cache)
    return cache


# ---------- devices, phone sign-in ----------

def devices(root):
    data = call(root, "GET", "/v1/devices")
    return data.get("devices") or []


def rename_device(root, device_id, name):
    name = " ".join(str(name or "").split())[:80]
    if not name:
        raise CloudError(400, "NAME_REQUIRED", "请填写设备名称")
    return call(root, "PATCH", f"/v1/devices/{device_id}", {"name": name})


def remove_device(root, device_id):
    acc = account(root)
    out = call(root, "DELETE", f"/v1/devices/{device_id}")
    if acc and device_id == acc.get("device_id"):
        _signed_out(root, "这台电脑已下线")
        devices_ = _read(root, "devices.json", {}) or {}
        devices_.pop(acc["user_id"], None)
        _write(root, "devices.json", devices_)
    return out


def phone_qr(root):
    """A sign-in code for the phone. Holds no sign-in of this computer; the owner confirms the phone's code here."""
    data = call(root, "POST", "/v1/auth/qr/create")
    payload = json.dumps(data["qr_payload"], ensure_ascii=False, separators=(",", ":"))
    from .qrsvg import svg
    return {"id": data["id"], "status": data["status"], "expires_at": data["expires_at"], "svg": svg(payload, label="手机登录二维码")}


def phone_qr_status(root, qr_id):
    return call(root, "GET", f"/v1/auth/qr/{qr_id}")


def phone_qr_confirm(root, qr_id, code):
    return call(root, "POST", f"/v1/auth/qr/{qr_id}/confirm", {"confirmation_code": str(code)})


def phone_qr_cancel(root, qr_id):
    return call(root, "POST", f"/v1/auth/qr/{qr_id}/cancel")


# ---------- what the page shows (no network, no secrets) ----------

def _usage(root, lim):
    data = _chats(root)
    month = _month()
    meetings = _read(root, "meetings.json", {}) or {}
    used_m = sum(1 for k, m in meetings.items() if isinstance(m, dict) and m.get("month") == month and m.get("state") in ("claimed", "local"))
    used_w = sum(1 for v in data["chats"].values() if v.get("allowed")) + len(data.get("other_hmacs") or [])
    return {"wechat": {"used": used_w, "limit": lim["wechat_conversations"]},
            "meetings": {"used": used_m, "limit": lim["monthly_meetings"]}}


QUOTA_LABEL = {"wechat": ("微信会话", "超出后新的会话先不读，由你选择保留哪些。"),
               "meetings": ("本月整理会议", "用完后新会议会记下，等下月额度恢复再整理。")}


def quota_notices(root, now=None):
    """Usage at 80% of the plan: said once in 消息, per kind, plan and month. Returns what was said."""
    from . import inbox
    lim, said = limits(root), []
    usage = _usage(root, lim)
    cache = (_read(root, "cache.json", {}) or {}) if account(root) else {}
    server = ((cache.get("membership") or {}).get("usage") or {}) if not cache.get("offline") else {}
    usage["wechat"]["used"] = server.get("wechat_conversations", usage["wechat"]["used"])
    usage["meetings"]["used"] = server.get("monthly_meetings", usage["meetings"]["used"])
    month, plan = _month(now), lim.get("plan") or "free"
    name = PLAN_NAMES.get(plan, plan)
    for kind, (label, after) in QUOTA_LABEL.items():
        used, limit = usage[kind]["used"], usage[kind]["limit"]
        if not limit or used < limit * 0.8:
            continue
        unit = "个" if kind == "wechat" else "场"
        text = (f"{label}已用 {used} / {limit} {unit}，快到上限了\n{after}" if windows()
                else f"{label}已用 {used} / {limit} {unit}（{name}），快到上限了\n{after}可在「设置 → 我的会员」查看。")
        key = f"quota80:{kind}:{plan}:{month}"
        told = _read(root, "quota_told.json", []) or []
        if key in told:
            continue
        inbox.add(root, key, text, kind="system")
        _write(root, "quota_told.json", (told + [key])[-48:])
        said.append(kind)
    return said


def view(root, config):
    acc, cache = account(root), _read(root, "cache.json", {}) or {}
    lim = limits(root)
    data = _chats(root)
    held = [v for v in data["chats"].values() if v.get("held")]
    usage = _usage(root, lim)
    out = {"servers": {k: True for k in servers(config)}, "regions": REGIONS,
           "methods": {r: [{"provider": p, "name": METHOD_NAMES[p]} for p in ps] for r, ps in DESKTOP_METHODS.items()},
           "logged_in": bool(acc), "pending": bool(pending(root)), "limits": lim, "usage": usage,
           "wechat_held": len(held), "selection_required": bool(data.get("selection_required")),
           "meetings_waiting": len(meetings_waiting(root)), "notice": (_read(root, "notice.json") or {}).get("text", ""),
           "legal": legal(config)}
    if not acc:
        return out
    m = cache.get("membership") or {}
    sub = m.get("subscription") or {}
    ident = next((i for i in cache.get("identities") or [] if i.get("provider") == acc.get("provider")), {})
    credits = m.get("credits") or {}
    server_usage = m.get("usage") or {}
    if not cache.get("offline") and server_usage:
        usage["wechat"]["used"] = server_usage.get("wechat_conversations", usage["wechat"]["used"])
        usage["meetings"]["used"] = server_usage.get("monthly_meetings", usage["meetings"]["used"])
    days = trial_days = trial_end = None
    if sub.get("expires_at"):
        try:
            end = datetime.fromisoformat(sub["expires_at"].replace("Z", "+00:00"))
            days = max(0, math.ceil((end - datetime.now(timezone.utc)).total_seconds() / 86400))
            if sub.get("trial"):
                trial_end = end.isoformat()
                start = datetime.fromisoformat(sub["period_started_at"].replace("Z", "+00:00"))
                trial_days = max(0, math.ceil((end - start).total_seconds() / 86400))
        except (KeyError, TypeError, ValueError, AttributeError):
            pass  # older service responses can lack a period start
    out.update(deletion_at=(cache.get("profile") or {}).get("deletion_at"), region=acc.get("region"), provider=acc.get("provider"), provider_name=METHOD_NAMES.get(acc.get("provider"), ""),
               label=(f"{ident.get('subject')} · 测试账号 · 仅本机" if ident.get("tenant") == "dev-test"
                      else ident.get("email") or METHOD_NAMES.get(acc.get("provider"), "") + "账号"),
               test_account=ident.get("tenant") == "dev-test",
               user_tail=str(acc.get("user_id", ""))[-4:], device_id=acc.get("device_id"),
               plan=m.get("plan") or lim.get("plan"), plan_name=PLAN_NAMES.get(m.get("plan") or lim.get("plan"), ""),
               trial=bool(sub.get("trial")), days_left=days, trial_days=trial_days, trial_ends_at=trial_end, scheduled_plan=sub.get("scheduled_plan"),
               credits={"remaining": credits.get("remaining"), "limit": credits.get("limit"), "used": credits.get("active_used", credits.get("used"))},
               warnings=[w.get("message") for w in m.get("warnings") or [] if isinstance(w, dict)],
               devices=cache.get("devices") or [], offline=bool(cache.get("offline")), error=cache.get("error", ""),
               credential_error=cache.get("credential_error", ""), synced_at=cache.get("at"))
    return out

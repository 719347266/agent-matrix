"""邮箱一键授权：Gmail 用 Google 账号授权，Outlook / Hotmail / Microsoft 365 用微软账号授权，不用填密码或授权码。

The standard flow for desktop programs (OAuth 2.0 authorization code + PKCE, loopback redirect): the browser opens the
provider's own consent page, the owner clicks 「允许」, the provider sends them back to this computer
(REDIRECT on the local app), and the code is exchanged for tokens here. Mail is then read over IMAP with XOAUTH2 —
the same reader as every other mailbox, only the sign-in differs.

The tokens stay on this computer: state/mail_tokens.json (0600), never in the page and never in config.yaml.
Our app ids are not secrets (a desktop program cannot keep one); they only say which app asks. Until they are set
(mail_google_client_id / mail_microsoft_client_id in config, or the shipped defaults below) the button is not shown
and Gmail keeps the 应用专用密码 way.

    available(config)                         which providers can be used: {"google": bool, "microsoft": bool}
    start(root, config, provider)             the consent page to open, and a state to wait on
    finish(root, config, state, code)         back from the browser: tokens kept, {"address", "provider"}
    status(state)                             what became of one authorization (for the page to poll)
    access_token(root, config, address)       a fresh access token for IMAP (refreshed when it runs out)
    forget(root, address)                     tokens removed with the mailbox
"""
import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ..models import MatrixError

REDIRECT = "http://localhost:47865/oauth/mail"
# Shipped app ids (public by design for desktop programs); empty until registered. config.yaml overrides them.
DEFAULT_IDS = {"google": ("", ""), "microsoft": ("", "")}
PROVIDERS = {
    "google": {"name": "Google", "preset": "gmail", "host": "imap.gmail.com",
               "auth": "https://accounts.google.com/o/oauth2/v2/auth", "token": "https://oauth2.googleapis.com/token",
               "scope": "openid email https://mail.google.com/", "extra": {"access_type": "offline", "prompt": "consent"}},
    "microsoft": {"name": "微软", "preset": "outlook", "host": "outlook.office365.com",
                  "auth": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                  "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                  "scope": "openid email offline_access https://outlook.office.com/IMAP.AccessAsUser.All",
                  "extra": {"prompt": "select_account"}},
}
PENDING_MINUTES = 15
_LOCK = threading.Lock()
_PENDING = {}       # state → {"provider", "verifier", "at", "done"?, "error"?, "address"?}
_ACCESS = {}        # address → (access token, expires at)


def _ids(config, provider):
    cid = str(getattr(config, f"mail_{provider}_client_id", "") or "").strip()
    secret = str(getattr(config, f"mail_{provider}_client_secret", "") or "").strip()
    return (cid, secret) if cid else DEFAULT_IDS.get(provider, ("", ""))


def available(config):
    return {p: bool(_ids(config, p)[0]) for p in PROVIDERS}


def _tokens_path(root):
    return Path(root) / "state" / "mail_tokens.json"


def _load(root):
    try:
        data = json.loads(_tokens_path(root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(root, data):
    path = _tokens_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def has_tokens(root, address):
    return bool((_load(root).get(str(address or "").strip().lower()) or {}).get("refresh"))


def start(root, config, provider):
    """{"url", "state"}: the provider's consent page; the owner's browser opens it."""
    if provider not in PROVIDERS:
        raise MatrixError("不认识这个邮箱服务商。")
    cid, _ = _ids(config, provider)
    if not cid:
        raise MatrixError("这个邮箱的一键授权还没开通，请先用授权码方式接入。")
    p = PROVIDERS[provider]
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    with _LOCK:
        cutoff = time.monotonic() - PENDING_MINUTES * 60
        for k in [k for k, v in _PENDING.items() if v["at"] < cutoff]:
            _PENDING.pop(k, None)
        _PENDING[state] = {"provider": provider, "verifier": verifier, "at": time.monotonic()}
    query = {"client_id": cid, "response_type": "code", "redirect_uri": REDIRECT, "scope": p["scope"], "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", **p["extra"]}
    return {"url": p["auth"] + "?" + urllib.parse.urlencode(query), "state": state}


def _post(url, form):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", "replace"))
        except ValueError:
            body = {}
        code = str(body.get("error") or "")
        if code in ("invalid_grant", "interaction_required", "consent_required"):
            raise MatrixError("邮箱授权已失效，请重新点「授权」。") from None
        raise MatrixError(f"授权没有完成（{code or exc.code}），请再试一次。") from None
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        raise MatrixError("连不上邮箱服务商的授权服务：看看网络，国内连 Google 要开代理。") from None


def _email_of(id_token):
    """The address in the provider's id token (it came straight from their token endpoint over HTTPS)."""
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError, AttributeError):
        return ""
    return str(claims.get("email") or claims.get("preferred_username") or claims.get("upn") or "").strip().lower()


def finish(root, config, state, code):
    """Back from the browser with a code: exchange it, keep the tokens. {"address", "provider"}."""
    with _LOCK:
        pending = _PENDING.get(state)
    if not pending or pending.get("done"):
        raise MatrixError("这次授权已过期，请回到超级清单重新点「授权」。")
    provider, p = pending["provider"], PROVIDERS[pending["provider"]]
    cid, secret = _ids(config, provider)
    form = {"client_id": cid, "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
            "code_verifier": pending["verifier"]}
    if secret:
        form["client_secret"] = secret
    try:
        got = _post(p["token"], form)
        address = _email_of(got.get("id_token") or "")
        if not address or not got.get("refresh_token"):
            raise MatrixError("授权成功了，但没拿到邮箱地址或长期授权，请重新授权并勾选全部权限。")
        with _LOCK:
            data = _load(root)
            data[address] = {"provider": provider, "refresh": got["refresh_token"], "at": datetime.now().isoformat(timespec="seconds")}
            _save(root, data)
            _ACCESS[address] = (got.get("access_token") or "", time.time() + int(got.get("expires_in") or 0) - 120)
            _PENDING[state] = {**pending, "address": address}   # done once the mailbox is read and kept (complete / fail)
        return {"address": address, "provider": provider}
    except MatrixError as exc:
        with _LOCK:
            _PENDING[state] = {**pending, "done": True, "error": str(exc)}
        raise


def complete(state, address):
    with _LOCK:
        if state in _PENDING:
            _PENDING[state] = {**_PENDING[state], "done": True, "address": address}


def fail(state, error):
    with _LOCK:
        if state in _PENDING:
            _PENDING[state] = {**_PENDING[state], "done": True, "error": str(error)}


def status(state):
    with _LOCK:
        p = _PENDING.get(state)
    if not p:
        return {"state": "gone"}
    if not p.get("done"):
        return {"state": "waiting"}
    return {"state": "error", "error": p["error"]} if p.get("error") else {"state": "ok", "address": p["address"]}


def access_token(root, config, address):
    """A fresh access token for this mailbox; refreshed from the kept refresh token when it runs out."""
    address = str(address or "").strip().lower()
    token, until = _ACCESS.get(address, ("", 0))
    if token and until > time.time():
        return token
    with _LOCK:
        data = _load(root)
        entry = data.get(address) or {}
        if not entry.get("refresh"):
            raise MatrixError("这个邮箱还没授权，请点「授权」。")
        provider = entry.get("provider") if entry.get("provider") in PROVIDERS else "google"
        cid, secret = _ids(config, provider)
        if not cid:
            raise MatrixError("这个邮箱的一键授权已停用，请改用授权码方式接入。")
        form = {"client_id": cid, "grant_type": "refresh_token", "refresh_token": entry["refresh"]}
        if secret:
            form["client_secret"] = secret
        got = _post(PROVIDERS[provider]["token"], form)
        if got.get("refresh_token") and got["refresh_token"] != entry["refresh"]:   # Microsoft hands out a new one
            data[address] = {**entry, "refresh": got["refresh_token"]}
            try:
                _save(root, data)
            except OSError:   # a sandboxed process cannot write state/: this read still goes on with the new access token
                pass
        _ACCESS[address] = (got.get("access_token") or "", time.time() + int(got.get("expires_in") or 0) - 120)
    return _ACCESS[address][0]


def forget(root, address):
    address = str(address or "").strip().lower()
    with _LOCK:
        data = _load(root)
        if data.pop(address, None) is not None:
            _save(root, data)
        _ACCESS.pop(address, None)


def xoauth2(address, token):
    """The IMAP AUTHENTICATE XOAUTH2 answer."""
    return f"user={address}\x01auth=Bearer {token}\x01\x01".encode()

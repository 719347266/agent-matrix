"""Desktop-only OAuth and private state for the additional read-only sources."""

import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from urllib.parse import urlencode

from ..models import MatrixError
from .context_readers import LABELS, ZOHO_DOMAINS, exchange

_PENDING = {}
_LOCK = threading.Lock()


def store_path(root):
    return Path(root) / "state" / "cloud" / "context-accounts.json"


def load_store(root):
    try:
        return json.loads(store_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def write_private(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def app_keys(cfg, kind, dc=None):
    apps = cfg.context_oauth_apps or {}
    app = apps.get(f"zoho.{dc}", apps.get(kind, {})) if kind == "zoho" and dc else apps.get(kind, {})
    return (app.get("client_id") or "", app.get("client_secret") or "")


def protocol(kind, dc):
    if kind == "xiaoshouyi":
        return ("https://crm.xiaoshouyi.com/oauth/oauth2/authorize.action",
                "https://api.xiaoshouyi.com/oauth2/token.action", "", {})
    if kind == "google_workspace":
        return (
            "https://accounts.google.com/o/oauth2/v2/auth",
            "https://oauth2.googleapis.com/token",
            "https://www.googleapis.com/auth/calendar.events.readonly https://www.googleapis.com/auth/contacts.readonly "
            "https://www.googleapis.com/auth/drive.readonly",   # the owner's own Google Docs, read for how they write (owndocs)
            {"access_type": "offline", "prompt": "consent"},
        )
    if kind == "microsoft_workspace":
        base = "https://login.microsoftonline.com/common/oauth2/v2.0"
        return (base + "/authorize", base + "/token", "offline_access Calendars.Read Contacts.Read", {})
    if kind == "salesforce":
        base = "https://login.salesforce.com/services/oauth2"
        return (base + "/authorize", base + "/token", "api refresh_token", {})
    if kind == "hubspot":
        return (
            "https://app.hubspot.com/oauth/authorize",
            "https://api.hubapi.com/oauth/2026-03/token",
            "oauth crm.objects.contacts.read crm.objects.companies.read crm.objects.deals.read sales-email-read",
            {},
        )
    if kind == "zoho" and dc in ZOHO_DOMAINS:
        base = "https://accounts.zoho." + ZOHO_DOMAINS[dc] + "/oauth/v2"
        return (
            base + "/auth",
            base + "/token",
            ",".join(
                "ZohoCRM.modules." + m + ".READ"
                for m in ("contacts", "accounts", "deals", "tasks", "calls", "events")
            ),
            {"access_type": "offline", "prompt": "consent"},
        )
    raise MatrixError("请选择支持的授权方式和数据中心。")


def start(root, owner, cfg, kind, dc, port, revision=""):
    cid, secret = app_keys(cfg, kind, dc)
    if not cid or kind in {"hubspot", "zoho", "xiaoshouyi"} and not secret:
        raise MatrixError("请先配置此供应商的开发者应用。")
    auth, _, scope, extra = protocol(kind, dc)
    state = secrets.token_urlsafe(32)
    redirect = f"http://localhost:{port}/oauth/context"
    verifier = secrets.token_urlsafe(48)
    params = {
        "client_id": cid,
        "response_type": "code",
        "scope": scope,
        "redirect_uri": redirect,
        "state": state,
        **extra,
    }
    use_pkce = kind in {"google_workspace", "microsoft_workspace", "salesforce"}
    if use_pkce:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params.update(code_challenge=challenge, code_challenge_method="S256")
    if not scope:
        params.pop("scope")
    with _LOCK:
        now = time.monotonic()
        for k, v in list(_PENDING.items()):
            if v["until"] < now or (v["root"], v["owner"], v["kind"]) == (str(root), owner, kind):
                _PENDING.pop(k)
        _PENDING[state] = {
            "root": str(root),
            "owner": owner,
            "kind": kind,
            "revision": revision,
            "dc": dc,
            "redirect": redirect,
            "until": now + 600,
            "verifier": verifier if use_pkce else "",
        }
    return auth + "?" + urlencode(params)


def finish(root, owner, cfg, state, code):
    with _LOCK:
        p = _PENDING.pop(state, None)
    if not p or p["root"] != str(root) or p["owner"] != owner or p["until"] <= time.monotonic():
        raise MatrixError("授权已过期，请重新连接。")
    if not code:
        raise MatrixError("授权已取消。")
    kind = p["kind"]
    cid, secret = app_keys(cfg, kind, p["dc"])
    _, url, _, _ = protocol(kind, p["dc"])
    form = {"client_id": cid, "grant_type": "authorization_code", "code": code, "redirect_uri": p["redirect"]}
    if secret:
        form["client_secret"] = secret
    if p["verifier"]:
        form["code_verifier"] = p["verifier"]
    data = exchange(url, form=form)
    if not data.get("access_token") or not data.get("refresh_token"):
        raise MatrixError("未取得长期只读授权，请检查应用权限后重试。")
    return (
        kind,
        {
            "dc": p["dc"],
            "access_token": data["access_token"],
            "refresh_token": data["refresh_token"],
            "expires": time.time() + int(data.get("expires_in", 3600)) - 60,
            "instance": data.get("instance_url", ""),
            "scope": str(data.get("scope") or ""),   # what the owner granted (a Google connection may lack Drive: connect again)
            **({"redirect_uri":p["redirect"]} if kind == "xiaoshouyi" else {}),
        },
        p["revision"],
    )


def refresh(cfg, kind, creds):
    if not creds.get("refresh_token") or creds["expires"] > time.time():
        return creds
    _, url, _, _ = protocol(kind, creds.get("dc", "us"))
    cid, secret = app_keys(cfg, kind, creds.get("dc"))
    form = {"client_id": cid, "refresh_token": creds["refresh_token"], "grant_type": "refresh_token"}
    if kind == "xiaoshouyi":
        form["redirect_uri"] = creds["redirect_uri"]
    if secret:
        form["client_secret"] = secret
    data = exchange(url, form=form)
    if not data.get("access_token"):
        raise MatrixError("授权已失效，请重新连接。")
    return {
        **creds,
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token") or creds["refresh_token"],
        "expires": time.time() + int(data.get("expires_in", 3600)) - 60,
        "instance": data.get("instance_url") or creds.get("instance", ""),
    }


def enabled(root):
    if not root or not store_path(root).is_file():
        return []
    from .. import account_gate, cloudaccount

    account = cloudaccount.account(root)
    if not account:
        return []
    entries = load_store(root).get(account_gate.owner_key(account), {})
    return [k for k in LABELS if entries.get(k, {}).get("enabled")]

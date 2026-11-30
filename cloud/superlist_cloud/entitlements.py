import hashlib
from datetime import timedelta, UTC
import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, Depends, Request
from .db import get_db
from pydantic import BaseModel, ConfigDict, Field
from .models import Subscription, UsageReport, now
from .security import authenticate, bound
from .quota import usage, device_writable
from .common import iso, fail
from .billing import subscription_view, balance

router = APIRouter(tags=["会员权益"])


def signing_key(settings):
    if settings.entitlement_private_key:
        key = serialization.load_pem_private_key(
            settings.entitlement_private_key.replace("\\n", "\n").encode(),
            password=None,
        )
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("权益签名私钥必须是 Ed25519 格式")
        return key
    return Ed25519PrivateKey.from_private_bytes(
        hashlib.sha256(("dev-entitlement:" + settings.jwt_secret).encode()).digest()
    )


def key_id(key):
    return hashlib.sha256(
        key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
    ).hexdigest()[:16]


@router.get("/v1/membership")
def get_membership(request: Request, auth=Depends(authenticate), db=Depends(get_db)):
    subscription = db.get(Subscription, auth.user.id)
    return {
        "plan": auth.plan_name,
        "subscription": subscription_view(subscription),
        "credits": balance(db, auth.user.id, auth.plan, request.app.state.settings),
        "billing": request.app.state.plans["_billing"],
        "prices": {
            "monthly_cny": request.app.state.plans["pro"]["price_cny_monthly"],
            "yearly_cny": request.app.state.plans["pro"]["price_cny_yearly"],
        },
        **usage(db, auth.user, auth.plan),
    }


@router.get("/.well-known/entitlement-key")
def public_key(request: Request):
    key = request.app.state.signing_key
    return {
        "kid": key_id(key),
        "algorithm": "EdDSA",
        "region": request.app.state.settings.region,
        "public_key_pem": key.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode(),
    }


@router.post("/v1/membership/entitlement")
def entitlement(request: Request, auth=Depends(bound), db=Depends(get_db)):
    if auth.device.kind != "desktop":
        fail(403, "DESKTOP_REQUIRED", "离线权益凭证只发给已登记的电脑")
    if auth.user.deletion_at:
        fail(403, "ACCOUNT_CLOSING", "请先撤销账号注销，再领取离线权益凭证")
    device_writable(db, auth.user, auth.device, auth.plan)
    expires = now() + timedelta(days=7)
    subscription = db.get(Subscription, auth.user.id)
    if subscription.expires_at and subscription.expires_at > now():
        expires = min(expires, subscription.expires_at)
    if subscription.scheduled_at:
        expires = min(expires, subscription.scheduled_at)
    key = request.app.state.signing_key
    payload = {
        "sub": auth.user.id,
        "device_id": auth.device.id,
        "plan": auth.plan_name,
        "limits": auth.plan,
        "iss": f"superlist:{request.app.state.settings.region}",
        "aud": "superlist-desktop-entitlement",
        "iat": now().replace(tzinfo=UTC),
        "exp": expires.replace(tzinfo=UTC),
        "type": "entitlement",
    }
    return {
        "credential": jwt.encode(
            payload, key, algorithm="EdDSA", headers={"kid": key_id(key)}
        ),
        "expires_at": iso(expires),
    }


class UsageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    sources: int = Field(ge=0, le=100)
    auto_items: int = Field(ge=0, le=10_000_000)


@router.post("/v1/membership/usage")
def report_usage(body: UsageBody, auth=Depends(bound), db=Depends(get_db)):
    """桌面端补报本月计数：只有数字，没有内容；自动收进数只增不减，防止离线重放把它改小。"""
    row = db.get(UsageReport, (auth.user.id, body.month))
    if row is None:
        row = UsageReport(user_id=auth.user.id, month=body.month, sources=body.sources, auto_items=body.auto_items)
        db.add(row)
    else:
        row.sources, row.auto_items = body.sources, max(row.auto_items, body.auto_items)
        row.reported_at = now()
    plan = auth.plan
    max_sources, monthly = plan.get("max_sources"), plan.get("monthly_auto_items")
    # 服务端二次判断：按服务器上的方案核对电脑报来的数字，不信本机自己的结论
    over = {"sources": max_sources is not None and row.sources > max_sources,
            "auto_items": monthly is not None and row.auto_items >= monthly}
    return {"month": body.month, "sources": row.sources, "auto_items": row.auto_items, "plan": auth.plan_name, "over": over}

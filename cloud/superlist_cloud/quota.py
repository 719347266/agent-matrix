import json
from sqlalchemy import select, func
from .models import (
    Subscription,
    Device,
    WechatAllowance,
    MeetingClaim,
    LegacyMeetingCount,
    now,
)
from .billing import apply_due_subscription, credits_used, balance
from .common import fail


def load_plans(path):
    plans = json.loads(path.read_text())
    required = {
        "desktop_devices",
        "mobile_devices",
        "monthly_credits",
        "wechat_conversations",
        "monthly_meetings",
        "max_sources",
        "wechat_allowed",
        "monthly_auto_items",
        "features",
        "rank",
        "cloud_execution",
        "mobile_operations",
    }
    for name in ("free", "pro"):
        if not required <= plans[name].keys():
            raise ValueError(f"{name} 档位配置缺少字段")
        for field in (
            "desktop_devices",
            "mobile_devices",
            "monthly_credits",
            "wechat_conversations",
            "monthly_meetings",
            "max_sources",
            "monthly_auto_items",
        ):
            if plans[name][field] is not None and (
                type(plans[name][field]) is not int or plans[name][field] < 0
            ):
                raise ValueError(f"{name} 的 {field} 必须是非负整数或 null")
    if plans["_billing"]["mode"] not in {"tiered", "credits"}:
        raise ValueError("计费模式须为 tiered 或 credits")
    if plans["_billing"]["package_default_expiry"] not in {"calendar_month", "never"}:
        raise ValueError("点数包默认有效期须为 calendar_month 或 never")
    if any(
        type(cost) is not int or cost < 0
        for cost in plans["_billing"]["operation_costs"].values()
    ):
        raise ValueError("点数单价必须是非负整数")
    if type(plans["free"]["wechat_allowed"]) is not bool or type(plans["pro"]["wechat_allowed"]) is not bool:
        raise ValueError("wechat_allowed 必须是布尔值")
    # 旧档位并入 Pro：已有 basic / premium 订阅按 Pro 处理，到期为止；对外只有 free / pro
    for old in LEGACY_PLANS:
        plans[old] = plans["pro"]
    return plans


LEGACY_PLANS = {"basic": "pro", "premium": "pro"}


def canonical_plan(name):
    return LEGACY_PLANS.get(name, name)


def membership(db, user, plans):
    subscription = db.get(Subscription, user.id)
    if subscription:
        apply_due_subscription(subscription)
    key = (
        subscription.plan
        if subscription
        and (subscription.expires_at is None or subscription.expires_at > now())
        else "free"
    )
    key = canonical_plan(key)
    return key, plans[key]


def meetings_used(db, user_id, month):
    legacy = db.get(LegacyMeetingCount, (user_id, month))
    claims = db.scalar(
        select(func.count())
        .select_from(MeetingClaim)
        .where(MeetingClaim.user_id == user_id, MeetingClaim.month == month)
    )
    return claims + (legacy.used if legacy else 0)


def usage(db, user, plan):
    result = {}
    for kind in ("desktop", "mobile"):
        result[f"{kind}_devices"] = db.scalar(
            select(func.count())
            .select_from(Device)
            .where(
                Device.user_id == user.id,
                Device.kind == kind,
                Device.revoked_at.is_(None),
            )
        )
    from datetime import datetime, UTC
    from zoneinfo import ZoneInfo

    month = (
        datetime.now(UTC)
        .astimezone(ZoneInfo(db.info.get("billing_timezone", "UTC")))
        .strftime("%Y-%m")
    )
    result["monthly_credits"] = credits_used(db, user.id, month)
    result["wechat_conversations"] = db.scalar(
        select(func.count())
        .select_from(WechatAllowance)
        .where(WechatAllowance.user_id == user.id)
    )
    result["monthly_meetings"] = meetings_used(db, user.id, month)
    from types import SimpleNamespace

    credit_balance = balance(
        db,
        user.id,
        plan,
        SimpleNamespace(billing_timezone=db.info.get("billing_timezone", "UTC")),
    )
    warnings = []
    labels = {
        "desktop_devices": "电脑数量",
        "mobile_devices": "手机数量",
        "monthly_credits": "平台 AI 点数",
        "wechat_conversations": "微信会话数",
        "monthly_meetings": "本月会议场数",
    }
    for key, label in labels.items():
        limit = plan[key]
        used = result[key]
        if key == "monthly_credits":
            limit, used = credit_balance["limit"], credit_balance["active_used"]
        if limit is not None and (used > 0 or limit > 0) and used >= limit * 0.8:
            warnings.append(
                {
                    "resource": key,
                    "used": used,
                    "limit": limit,
                    "message": f"{label}已达到额度的 80%"
                    if used <= limit
                    else f"{label}已超出额度，已有数据仍可查看",
                }
            )
    return {"usage": result, "limits": plan, "warnings": warnings}


def active_devices(db, user_id, kind):
    return list(
        db.scalars(
            select(Device)
            .where(
                Device.user_id == user_id,
                Device.kind == kind,
                Device.revoked_at.is_(None),
            )
            .order_by(Device.created_at, Device.id)
        )
    )


def device_writable(db, user, device, plan):
    allowed = active_devices(db, user.id, device.kind)[: plan[f"{device.kind}_devices"]]
    if device.id not in {d.id for d in allowed}:
        fail(
            403,
            "DEVICE_READ_ONLY",
            "这台设备超出当前会员额度，暂时只能查看；请移除其他设备或调整会员档位",
        )


def mobile_permission(device, plan, operation):
    if (
        device.kind == "mobile"
        and "*" not in plan["mobile_operations"]
        and operation not in plan["mobile_operations"]
    ):
        fail(
            403,
            "PLAN_OPERATION",
            "当前会员不支持这项手机操作，请在电脑上操作或调整会员档位",
        )


def feature_permission(plan, feature):
    if not plan["features"].get(feature, False):
        fail(
            403,
            "FEATURE_DISABLED",
            "当前会员未开通这项操作，请调整会员档位；已有数据仍可查看",
        )

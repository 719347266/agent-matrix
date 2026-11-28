import json
from sqlalchemy import select, func, or_
from .models import (
    Subscription,
    Device,
    Record,
    Change,
    Attachment,
    WechatAllowance,
    MeetingClaim,
    now,
)
from .billing import apply_due_subscription, credits_used, balance
from .common import fail


def load_plans(path):
    plans = json.loads(path.read_text())
    required = {
        "storage_bytes",
        "desktop_devices",
        "mobile_devices",
        "sources",
        "history_days",
        "recovery_days",
        "monthly_credits",
        "wechat_conversations",
        "monthly_meetings",
        "features",
        "rank",
        "cloud_execution",
        "mobile_operations",
    }
    for name in ("free", "basic", "premium"):
        if not required <= plans[name].keys():
            raise ValueError(f"{name} 档位配置缺少字段")
        for field in (
            "storage_bytes",
            "desktop_devices",
            "mobile_devices",
            "sources",
            "history_days",
            "monthly_credits",
            "wechat_conversations",
            "monthly_meetings",
        ):
            if plans[name][field] is not None and (
                type(plans[name][field]) is not int or plans[name][field] < 0
            ):
                raise ValueError(f"{name} 的 {field} 必须是非负整数或 null")
        if (
            type(plans[name]["recovery_days"]) is not int
            or plans[name]["recovery_days"] < 1
        ):
            raise ValueError("误删恢复天数必须是正整数")
    if plans["_billing"]["mode"] not in {"tiered", "credits"}:
        raise ValueError("计费模式须为 tiered 或 credits")
    if plans["_billing"]["package_default_expiry"] not in {"calendar_month", "never"}:
        raise ValueError("点数包默认有效期须为 calendar_month 或 never")
    if any(
        type(cost) is not int or cost < 0
        for cost in plans["_billing"]["operation_costs"].values()
    ):
        raise ValueError("点数单价必须是非负整数")
    return plans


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
    return key, plans[key]


def storage_used(db, user_id):
    db.flush()
    records = db.scalar(
        select(func.coalesce(func.sum(Record.size_bytes), 0)).where(
            Record.user_id == user_id
        )
    )
    history = db.scalar(
        select(func.coalesce(func.sum(Change.size_bytes), 0)).where(
            Change.user_id == user_id
        )
    )
    attachments = db.scalar(
        select(func.coalesce(func.sum(Attachment.size_bytes), 0)).where(
            Attachment.user_id == user_id,
            or_(Attachment.state != "pending", Attachment.expires_at > now()),
        )
    )
    return {
        "records_bytes": int(records),
        "history_bytes": int(history),
        "attachments_bytes": int(attachments),
        "storage_bytes": int(records + history + attachments),
    }


def usage(db, user, plan):
    result = storage_used(db, user.id)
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
    sources = source_names(db, user.id)
    result["sources"] = len(sources)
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
    result["monthly_meetings"] = db.scalar(
        select(func.count())
        .select_from(MeetingClaim)
        .where(MeetingClaim.user_id == user.id, MeetingClaim.month == month)
    )
    from types import SimpleNamespace

    credit_balance = balance(
        db,
        user.id,
        plan,
        SimpleNamespace(billing_timezone=db.info.get("billing_timezone", "UTC")),
    )
    warnings = []
    labels = {
        "storage_bytes": "云端存储",
        "desktop_devices": "电脑数量",
        "mobile_devices": "手机数量",
        "sources": "来源数量",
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
                    else f"{label}已超出额度，已有数据仍可查看和导出",
                }
            )
    return {"usage": result, "limits": plan, "warnings": warnings}


def source_names(db, user_id):
    contents = db.scalars(
        select(Record.content).where(
            Record.user_id == user_id,
            Record.kind == "item",
            Record.deleted_at.is_(None),
        )
    )
    return sorted({v["source"] for v in contents if v.get("source")})


def ensure_storage(db, user, plan, additional):
    if (
        plan["storage_bytes"] is not None
        and additional > 0
        and storage_used(db, user.id)["storage_bytes"] + additional
        > plan["storage_bytes"]
    ):
        fail(
            409,
            "STORAGE_LIMIT",
            "云端存储额度不足，请先清理不再需要的数据或调整会员档位；本次内容请保留在待同步，已有数据不会删除",
        )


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
            "这台设备超出当前会员额度，暂时只能查看和导出；请移除其他设备或调整会员档位",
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


def record_read_only(db, user, record, plan):
    if plan["storage_bytes"] is None:
        return False
    sizes = storage_used(db, user.id)
    if sizes["storage_bytes"] <= plan["storage_bytes"]:
        return False
    available = max(
        0, plan["storage_bytes"] - sizes["history_bytes"] - sizes["attachments_bytes"]
    )
    total = 0
    for rid, size in db.execute(
        select(Record.id, Record.size_bytes)
        .where(Record.user_id == user.id)
        .order_by(Record.created_sequence, Record.id)
    ):
        total += size
        if rid == record.id:
            return total > available
    return False


def feature_permission(plan, feature):
    if not plan["features"].get(feature, False):
        fail(
            403,
            "FEATURE_DISABLED",
            "当前会员未开通这项操作，请调整会员档位；已有数据仍可查看和导出",
        )

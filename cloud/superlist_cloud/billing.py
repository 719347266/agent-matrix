"""无支付接入：管理员管理订阅，可信执行服务才可记账。"""

from calendar import monthrange
from datetime import datetime, UTC
from zoneinfo import ZoneInfo
from sqlalchemy import select, func, or_
from .models import CreditLedger, CreditGrant, CreditAllocation, now
from .common import fail, iso


def month_key(settings, instant=None):
    instant = instant or datetime.now(UTC)
    return instant.astimezone(ZoneInfo(settings.billing_timezone)).strftime("%Y-%m")


def shift_period(start, interval):
    months = 12 if interval == "yearly" else 1
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    return start.replace(
        year=year, month=month + 1, day=min(start.day, monthrange(year, month + 1)[1])
    )


def apply_due_subscription(subscription):
    if subscription.scheduled_at and subscription.scheduled_at <= now():
        effective = subscription.scheduled_at
        subscription.plan = subscription.scheduled_plan or "free"
        subscription.channel = subscription.pending_channel or subscription.channel
        subscription.trial = False
        subscription.billing_interval = (
            subscription.pending_interval or subscription.billing_interval
        )
        subscription.period_started_at = effective
        subscription.expires_at = subscription.pending_expires_at
        subscription.period_ends_at = subscription.pending_expires_at
        subscription.scheduled_plan = subscription.scheduled_at = None
        subscription.pending_expires_at = subscription.pending_interval = None
        subscription.pending_channel = None
        subscription.cancel_at_period_end = False


def change_subscription(
    subscription,
    plans,
    target,
    channel,
    interval,
    *,
    duration_days=None,
    permanent=False,
    trial=False,
    cancel=False,
    immediate=False,
):
    from datetime import timedelta

    apply_due_subscription(subscription)
    current = (
        subscription.plan
        if subscription.expires_at is None or subscription.expires_at > now()
        else "free"
    )
    downgrade = plans[target]["rank"] < plans[current]["rank"]
    # 管理员显式 --immediate 才能强制提前降档；正常取消/降级在周期末发生。
    boundary = subscription.period_ends_at or subscription.expires_at
    schedule = (downgrade or cancel) and not immediate and boundary and boundary > now()
    if (downgrade or cancel) and not immediate and boundary is None:
        fail(409, "NO_PERIOD_END", "长期订阅没有周期结束时间，请管理员明确指定立即调整")
    start = boundary if schedule else now()
    expires = (
        None
        if permanent or cancel or target == "free"
        else (
            start + timedelta(days=duration_days)
            if duration_days
            else shift_period(start, interval)
        )
    )
    if schedule:
        subscription.scheduled_plan = "free" if cancel else target
        subscription.scheduled_at, subscription.pending_expires_at = start, expires
        subscription.pending_interval, subscription.cancel_at_period_end = (
            interval,
            cancel,
        )
        subscription.pending_channel = channel
    else:
        subscription.plan, subscription.channel, subscription.trial = (
            target,
            channel,
            trial,
        )
        subscription.billing_interval = interval
        subscription.period_started_at, subscription.period_ends_at = start, expires
        subscription.expires_at = expires
        subscription.scheduled_plan = subscription.scheduled_at = None
        subscription.pending_expires_at = subscription.pending_interval = None
        subscription.pending_channel = None
        subscription.cancel_at_period_end = False
    return subscription_view(subscription)


def subscription_view(subscription):
    return {
        "plan": subscription.plan,
        "channel": subscription.channel,
        "trial": subscription.trial,
        "expires_at": iso(subscription.expires_at),
        "billing_interval": subscription.billing_interval,
        "period_started_at": iso(subscription.period_started_at),
        "period_ends_at": iso(subscription.period_ends_at),
        "scheduled_plan": subscription.scheduled_plan,
        "scheduled_at": iso(subscription.scheduled_at),
        "pending_channel": subscription.pending_channel,
        "pending_interval": subscription.pending_interval,
        "cancel_at_period_end": subscription.cancel_at_period_end,
    }


def credits_used(db, user_id, month):
    return int(
        db.scalar(
            select(func.coalesce(func.sum(CreditLedger.credits), 0)).where(
                CreditLedger.user_id == user_id, CreditLedger.month == month
            )
        )
    )


def active_grants(db, user_id):
    return list(
        db.scalars(
            select(CreditGrant)
            .where(
                CreditGrant.user_id == user_id,
                or_(CreditGrant.expires_at.is_(None), CreditGrant.expires_at > now()),
            )
            .order_by(
                CreditGrant.expires_at.asc().nullslast(),
                CreditGrant.created_at,
                CreditGrant.id,
            )
        )
    )


def balance(db, user_id, plan, settings):
    month = month_key(settings)
    used, monthly_limit = credits_used(db, user_id, month), plan["monthly_credits"]
    monthly_used = int(
        db.scalar(
            select(func.coalesce(func.sum(CreditLedger.monthly_credits), 0)).where(
                CreditLedger.user_id == user_id, CreditLedger.month == month
            )
        )
    )
    grants = active_grants(db, user_id)
    package_remaining = sum(g.remaining for g in grants)
    package_total = sum(g.credits for g in grants)
    monthly_remaining = (
        max(0, monthly_limit - monthly_used) if monthly_limit is not None else None
    )
    remaining = (
        monthly_remaining + package_remaining if monthly_remaining is not None else None
    )
    return {
        "month": month,
        "timezone": settings.billing_timezone,
        "used": used,
        "limit": monthly_limit + package_total if monthly_limit is not None else None,
        "remaining": remaining,
        "monthly_limit": monthly_limit,
        "monthly_used": monthly_used,
        "monthly_remaining": monthly_remaining,
        "package_remaining": package_remaining,
        "active_used": monthly_used + package_total - package_remaining,
        "resets": "每月 1 日重置档位月度点数，不结转；独立点数包按各自有效期生效",
    }


def grant_view(grant):
    return {
        "id": grant.id,
        "request_id": grant.request_id,
        "credits": grant.credits,
        "remaining": grant.remaining,
        "channel": grant.channel,
        "created_at": iso(grant.created_at),
        "expires_at": iso(grant.expires_at),
    }


def grant_credits(
    db,
    user,
    settings,
    plans,
    *,
    request_id,
    credits,
    channel,
    expires_at=None,
    permanent=False,
):
    if credits < 1 or credits > 1_000_000_000:
        fail(422, "GRANT_INVALID", "发放点数必须在 1 到 10 亿之间")
    existing = db.scalar(
        select(CreditGrant).where(
            CreditGrant.user_id == user.id, CreditGrant.request_id == request_id
        )
    )
    if existing:
        if (
            existing.credits != credits
            or existing.channel != channel
            or (expires_at is not None and existing.expires_at != expires_at)
        ):
            fail(409, "GRANT_REUSED", "这个发放编号已用于另一个点数包，请核对后重试")
        return {"grant": grant_view(existing), "replayed": True}
    if user.deletion_at:
        fail(403, "ACCOUNT_CLOSING", "账号正在注销，不能发放点数包")
    if (
        expires_at is None
        and not permanent
        and plans["_billing"]["package_default_expiry"] == "calendar_month"
    ):
        local = datetime.now(ZoneInfo(settings.billing_timezone))
        boundary = shift_period(
            local.replace(day=1, hour=0, minute=0, second=0, microsecond=0), "monthly"
        )
        expires_at = boundary.astimezone(UTC).replace(tzinfo=None)
    if expires_at and expires_at <= now():
        fail(422, "GRANT_EXPIRED", "点数包有效期必须晚于当前时间")
    grant = CreditGrant(
        user_id=user.id,
        request_id=request_id,
        credits=credits,
        remaining=credits,
        channel=channel,
        expires_at=expires_at,
    )
    db.add(grant)
    db.flush()
    return {"grant": grant_view(grant), "replayed": False}


def ledger_view(entry):
    return {
        "id": entry.id,
        "request_id": entry.request_id,
        "month": entry.month,
        "operation": entry.operation,
        "provider": entry.provider,
        "quantity": entry.quantity,
        "unit_price": entry.unit_price,
        "credits": entry.credits,
        "monthly_credits": entry.monthly_credits,
        "created_at": iso(entry.created_at),
    }


def debit(
    db, user, plan, plans, settings, *, request_id, operation, provider, quantity
):
    existing = db.scalar(
        select(CreditLedger).where(
            CreditLedger.user_id == user.id, CreditLedger.request_id == request_id
        )
    )
    if existing:
        if (existing.operation, existing.provider, existing.quantity) != (
            operation,
            provider,
            quantity,
        ):
            fail(
                409,
                "CREDIT_REQUEST_REUSED",
                "这个扣点编号已用于其他操作，请为新操作生成新的编号",
            )
        return {
            "entry": ledger_view(existing),
            "balance": balance(db, user.id, plan, settings),
            "replayed": True,
        }
    if user.deletion_at:
        fail(403, "ACCOUNT_CLOSING", "账号正在注销，暂时不能运行新的 AI 操作")
    prices = plans["_billing"]["operation_costs"]
    if operation not in prices:
        fail(422, "OPERATION_UNKNOWN", "尚未配置这类 AI 操作的点数，请联系管理员")
    if provider == "hosted" and not plan["features"].get("hosted_ai", False):
        fail(
            403,
            "FEATURE_DISABLED",
            "当前会员尚未开通平台 AI，请使用自带 AI 或调整会员档位",
        )
    unit_price = prices[operation] if provider == "hosted" else 0
    cost = unit_price * quantity
    current = balance(db, user.id, plan, settings)
    if cost and current["remaining"] is not None and cost > current["remaining"]:
        fail(
            409,
            "CREDITS_EXHAUSTED",
            "平台 AI 点数不足，请补充点数包或使用自带 AI；自带 AI 免费不限，电脑上的清单可照常使用",
            required=cost,
            balance=current,
        )
    monthly_cost = (
        cost
        if current["monthly_remaining"] is None
        else min(cost, current["monthly_remaining"])
    )
    entry = CreditLedger(
        user_id=user.id,
        request_id=request_id,
        operation=operation,
        provider=provider,
        quantity=quantity,
        unit_price=unit_price,
        credits=cost,
        monthly_credits=monthly_cost,
        month=current["month"],
    )
    db.add(entry)
    db.flush()
    outstanding = cost - monthly_cost
    for grant in active_grants(db, user.id):
        if outstanding <= 0:
            break
        consumed = min(grant.remaining, outstanding)
        if consumed:
            grant.remaining -= consumed
            outstanding -= consumed
            db.add(
                CreditAllocation(
                    ledger_id=entry.id,
                    grant_id=grant.id,
                    user_id=user.id,
                    credits=consumed,
                )
            )
    db.flush()
    return {
        "entry": ledger_view(entry),
        "balance": balance(db, user.id, plan, settings),
        "replayed": False,
    }

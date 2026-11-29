"""人工开通 / 撤销会员（服务器终端命令用，不是 HTTP 接口）。

只有免费和 Pro 两档。每次落库都追加一条 membership_ledger 记录，历史不可改。
查找账号按「账号 ID / 登录邮箱 / Apple 隐藏邮箱」，结果有歧义就列候选并拒绝，绝不猜。
"""
import calendar
import getpass
from datetime import datetime, timedelta, UTC

from sqlalchemy import select, func, or_

from .models import User, Subscription, LoginIdentity, MembershipLedger, UsageReport, now
from .quota import canonical_plan


class AdminError(Exception):
    pass


def actor():
    try:
        return getpass.getuser() + "@cli"
    except Exception:
        return "cli"


def add_months(moment, months):
    index = moment.month - 1 + months
    year, month = moment.year + index // 12, index % 12 + 1
    return moment.replace(year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1]))


def find_account(db, query):
    """Exactly one account, or AdminError listing the candidates. Never guesses."""
    query = str(query or "").strip()
    if not query:
        raise AdminError("请给出账号 ID 或登录邮箱")
    by_id = db.get(User, query)
    if by_id:
        return by_id
    lowered = query.lower()
    ids = set(
        db.scalars(select(User.id).where(func.lower(User.identity) == lowered))
    ) | set(
        db.scalars(select(LoginIdentity.user_id).where(func.lower(LoginIdentity.email) == lowered))
    )
    if not ids:
        raise AdminError(f"没有找到账号：{query}")
    if len(ids) > 1:
        rows = [describe(db, db.get(User, i)) for i in sorted(ids)]
        raise AdminError("匹配到多个账号，已拒绝执行，请改用账号 ID：\n" + "\n".join("  " + r for r in rows))
    return db.get(User, next(iter(ids)))


def describe(db, user):
    emails = sorted({i.email for i in db.scalars(select(LoginIdentity).where(LoginIdentity.user_id == user.id)) if i.email})
    return f"{user.id}  {user.identity}  登录邮箱：{'、'.join(emails) or '（无）'}"


def effective(subscription, at=None):
    """(plan, expires_at) as it stands now; legacy names count as pro."""
    at = at or now()
    if not subscription:
        return "free", None
    if subscription.expires_at is not None and subscription.expires_at <= at:
        return "free", subscription.expires_at
    return canonical_plan(subscription.plan), subscription.expires_at


def plan_grant(subscription, *, months=None, days=None, until=None, at=None):
    """What a grant would do: (start, new_expiry, interval). 已有未到期的 Pro 在到期日上顺延。"""
    at = at or now()
    given = [x for x in (months, days, until) if x is not None]
    if len(given) != 1:
        raise AdminError("请且只请指定 --months、--days、--until 之一")
    plan, expires = effective(subscription, at)
    live_pro = plan == "pro"
    if live_pro and expires is None:
        raise AdminError("该账号已是长期 Pro，无需顺延")
    base = expires if live_pro else at
    if until is not None:
        end = datetime(until.year, until.month, until.day, 23, 59, 59)
        if end <= at:
            raise AdminError("到期日必须晚于现在")
        if live_pro and end <= expires:
            raise AdminError("指定的到期日不晚于当前到期日，不会缩短；要提前结束请用 revoke")
        return (expires if live_pro else at), end, "yearly" if (end - base).days >= 360 else "monthly"
    if months is not None:
        if months <= 0:
            raise AdminError("--months 必须大于 0")
        return base, add_months(base, months), "yearly" if months >= 12 else "monthly"
    if days <= 0:
        raise AdminError("--days 必须大于 0")
    return base, base + timedelta(days=days), "yearly" if days >= 360 else "monthly"


def apply_grant(db, user, *, start, expiry, interval, note):
    sub = db.get(Subscription, user.id)
    if sub is None:
        sub = Subscription(user_id=user.id)
        db.add(sub)
    sub.plan, sub.channel, sub.trial = "pro", "admin", False
    sub.billing_interval = interval
    sub.period_started_at, sub.period_ends_at, sub.expires_at = (sub.period_started_at if effective(sub)[0] == "pro" and sub.expires_at else now()), expiry, expiry
    sub.scheduled_plan = sub.scheduled_at = None
    sub.pending_expires_at = sub.pending_interval = sub.pending_channel = None
    sub.cancel_at_period_end = False
    db.add(MembershipLedger(user_id=user.id, action="grant", plan="pro", starts_at=start, expires_at=expiry, note=note or "", actor=actor()))
    return sub


def apply_revoke(db, user, *, note):
    sub = db.get(Subscription, user.id)
    if sub is None:
        sub = Subscription(user_id=user.id)
        db.add(sub)
    sub.plan, sub.channel, sub.trial, sub.expires_at, sub.period_ends_at = "free", "admin", False, None, None
    sub.scheduled_plan = sub.scheduled_at = sub.pending_expires_at = sub.pending_interval = sub.pending_channel = None
    sub.cancel_at_period_end = False
    db.add(MembershipLedger(user_id=user.id, action="revoke", plan="free", starts_at=now(), expires_at=None, note=note or "", actor=actor()))
    return sub


def stamp(value):
    return value.strftime("%Y-%m-%d %H:%M") if value else "长期"


def show_lines(db, user, ledger_limit=10):
    plan, expires = effective(db.get(Subscription, user.id))
    month = datetime.now(UTC).strftime("%Y-%m")
    report = db.get(UsageReport, (user.id, month))
    lines = [f"账号 ID：{user.id}", f"登录标识：{user.identity}", f"当前档位：{'Pro' if plan == 'pro' else '免费'}"
             + (f"（到期 {stamp(expires)} UTC）" if plan == "pro" else ""),
             "已接入来源：" + (f"{report.sources} 种（客户端 {report.reported_at:%Y-%m-%d %H:%M} 补报）" if report else "尚未补报"),
             f"本月（{month}）自动收进：" + (f"{report.auto_items} 件" if report else "尚未补报"), "最近开通记录："]
    rows = list(db.scalars(select(MembershipLedger).where(MembershipLedger.user_id == user.id).order_by(MembershipLedger.id.desc()).limit(ledger_limit)))
    lines += [ledger_line(r) for r in rows] or ["  （无）"]
    return lines


def ledger_line(r):
    return (f"  #{r.id} {r.at:%Y-%m-%d %H:%M} {r.action} {r.plan} {stamp(r.starts_at) if r.starts_at else '-'} → "
            f"{stamp(r.expires_at) if r.action != 'revoke' else '-'} 备注：{r.note or '-'} 执行者：{r.actor or '-'}  账号 {r.user_id}")


def recent(db, limit=20):
    return [ledger_line(r) for r in db.scalars(select(MembershipLedger).order_by(MembershipLedger.id.desc()).limit(limit))]

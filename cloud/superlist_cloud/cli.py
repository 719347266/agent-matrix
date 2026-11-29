import argparse
import json
from sqlalchemy import select
from fastapi import HTTPException
from .config import Settings
from .db import make_engine, session_factory
from .models import User, Subscription
from .quota import load_plans, membership
from .billing import change_subscription, debit, grant_credits
from .maintenance import maintain


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="超级清单云端管理：只可在可信服务器终端执行"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    grant = sub.add_parser(
        "subscription", help="开通或调整会员，不执行收款；降级默认周期末生效"
    )
    grant.add_argument("--user-id", required=True)
    grant.add_argument("--plan", choices=["free", "pro", "basic", "premium"], required=True)
    grant.add_argument(
        "--channel",
        default="admin",
        choices=["admin", "website", "apple", "google", "wechat", "alipay", "trial"],
    )
    grant.add_argument("--interval", choices=["monthly", "yearly"], default="monthly")
    expiry = grant.add_mutually_exclusive_group()
    expiry.add_argument("--days", type=int)
    expiry.add_argument("--permanent", action="store_true")
    grant.add_argument("--trial", action="store_true")
    grant.add_argument("--cancel", action="store_true", help="周期结束转免费档")
    grant.add_argument(
        "--immediate", action="store_true", help="管理员显式强制立即降档或取消"
    )
    credits = sub.add_parser(
        "credits-debit", help="按配置扣点，自带 AI 记零点；相同请求编号不会重复扣费"
    )
    credits.add_argument("--user-id", required=True)
    credits.add_argument("--request-id", required=True)
    credits.add_argument("--operation", required=True)
    credits.add_argument("--provider", choices=["hosted", "byo"], default="hosted")
    credits.add_argument("--quantity", type=int, default=1)
    package = sub.add_parser("credits-grant", help="管理员发放独立点数包，不执行收款")
    package.add_argument("--user-id", required=True)
    package.add_argument("--request-id", required=True)
    package.add_argument("--credits", required=True, type=int)
    package.add_argument(
        "--channel",
        default="admin",
        choices=["admin", "website", "apple", "google", "wechat", "alipay", "trial"],
    )
    expiry = package.add_mutually_exclusive_group()
    expiry.add_argument("--expires-at", help="带时区的 ISO 到期时间")
    expiry.add_argument("--permanent", action="store_true")
    pro = sub.add_parser("grant", help="人工开通 Pro（收款在线下完成）；默认只演练，加 --yes 才落库")
    pro.add_argument("to", help="账号 ID、登录邮箱或 Apple 隐藏邮箱")
    pro.add_argument("--plan", choices=["pro"], default="pro")
    period = pro.add_mutually_exclusive_group(required=True)
    period.add_argument("--months", type=int, help="月付 1，年付 12")
    period.add_argument("--days", type=int)
    period.add_argument("--until", help="到期日 YYYY-MM-DD")
    pro.add_argument("--note", default="", help="收款金额 / 备注")
    pro.add_argument("--yes", action="store_true")
    rev = sub.add_parser("revoke", help="立即降为免费；默认只演练，加 --yes 才落库")
    rev.add_argument("to")
    rev.add_argument("--note", default="")
    rev.add_argument("--yes", action="store_true")
    shw = sub.add_parser("show", help="查看某账号的档位、到期、来源数、本月计数和最近 10 条开通记录")
    shw.add_argument("to")
    lst = sub.add_parser("list", help="最近开通记录")
    lst.add_argument("--limit", type=int, default=20)
    sub.add_parser("maintain", help="执行到期注销、过期中转和登录凭证清理")
    sub.add_parser(
        "generate-entitlement-key", help="向标准输出生成 Ed25519 私钥，须安全保存"
    )
    args = parser.parse_args(argv)
    if args.command == "generate-entitlement-key":
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization

        print(
            Ed25519PrivateKey.generate()
            .private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            .decode(),
            end="",
        )
        return
    settings = Settings()
    plans = load_plans(settings.plans_file)
    engine = make_engine(settings.database_url)
    sessions = session_factory(engine)
    try:
        if args.command in {"grant", "revoke", "show", "list"}:
            return membership_command(args, sessions, parser)
        if args.command == "maintain":
            from .apple_auth import AppleOAuth
            print(json.dumps(maintain(sessions, apple=AppleOAuth(settings)), ensure_ascii=False))
            return
        with sessions.begin() as db:
            user = db.scalar(
                select(User).where(User.id == args.user_id).with_for_update()
            )
            if not user:
                parser.error("账号不存在，请核对用户编号")
            if args.command == "subscription":
                if args.days is not None and args.days <= 0:
                    parser.error("开通天数必须大于 0")
                if args.cancel and args.plan != "free":
                    parser.error("取消订阅时请指定 --plan free")
                subscription = db.get(Subscription, user.id)
                result = change_subscription(
                    subscription,
                    plans,
                    args.plan,
                    args.channel,
                    args.interval,
                    duration_days=args.days,
                    permanent=args.permanent,
                    trial=args.trial,
                    cancel=args.cancel,
                    immediate=args.immediate,
                )
            elif args.command == "credits-grant":
                from datetime import UTC
                from pydantic import AwareDatetime, TypeAdapter
                from .schemas import Key

                TypeAdapter(Key).validate_python(args.request_id)
                expires_at = (
                    TypeAdapter(AwareDatetime)
                    .validate_python(args.expires_at)
                    .astimezone(UTC)
                    .replace(tzinfo=None)
                    if args.expires_at
                    else None
                )
                result = grant_credits(
                    db,
                    user,
                    settings,
                    plans,
                    request_id=args.request_id,
                    credits=args.credits,
                    channel=args.channel,
                    expires_at=expires_at,
                    permanent=args.permanent,
                )
            else:
                from .credit_routes import DebitRequest

                body = DebitRequest(
                    user_id=user.id,
                    request_id=args.request_id,
                    operation=args.operation,
                    provider=args.provider,
                    quantity=args.quantity,
                )
                _, plan = membership(db, user, plans)
                result = debit(
                    db,
                    user,
                    plan,
                    plans,
                    settings,
                    **body.model_dump(exclude={"user_id"}),
                )
        print(json.dumps(result, ensure_ascii=False))
    except HTTPException as error:
        parser.error(error.detail["message"])
    except ValueError:
        parser.error("参数格式不正确，请核对请求编号、数量和带时区的到期时间")
    finally:
        engine.dispose()


def membership_command(args, sessions, parser):
    from datetime import date
    from .membership_admin import (AdminError, find_account, effective, plan_grant, apply_grant, apply_revoke,
                                   show_lines, recent, stamp, describe)
    try:
        with sessions.begin() as db:
            if args.command == "list":
                print("\n".join(recent(db, args.limit)) or "（无记录）")
                return
            user = find_account(db, args.to)
            if args.command == "show":
                print("\n".join(show_lines(db, user)))
                return
            sub = db.get(Subscription, user.id)
            plan, expires = effective(sub)
            print("账号：" + describe(db, user))
            print(f"现在：{'Pro' if plan == 'pro' else '免费'}" + (f"，到期 {stamp(expires)} UTC" if plan == "pro" else ""))
            if args.command == "grant":
                until = date.fromisoformat(args.until) if args.until else None
                start, expiry, interval = plan_grant(sub, months=args.months, days=args.days, until=until)
                print(f"将变为：Pro，到期 {stamp(expiry)} UTC（{'在原到期日上顺延' if plan == 'pro' else '从现在起算'}），备注：{args.note or '-'}")
                if args.yes:
                    apply_grant(db, user, start=start, expiry=expiry, interval=interval, note=args.note)
            else:
                print(f"将变为：免费（立即），备注：{args.note or '-'}")
                if args.yes:
                    apply_revoke(db, user, note=args.note)
            if args.yes:
                print("已执行，并追加了一条开通记录。对方客户端下次同步会员（约 5 分钟内，需要电脑在运行）后生效。")
            else:
                print("这只是演练，没有改动任何数据。确认无误后加 --yes 再运行一次。")
    except AdminError as error:
        parser.exit(2, f"{error}\n")
    except ValueError as error:
        parser.exit(2, f"参数不正确：{error}\n")


if __name__ == "__main__":
    main()

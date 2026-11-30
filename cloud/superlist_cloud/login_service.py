"""账号与外部身份分离；只允许显式绑定，绝不按邮箱猜测同一人。"""

from datetime import timedelta
from sqlalchemy import select
from .models import LoginIdentity, User, Session, Subscription, now, uid
from .security import lock_bucket, issue_tokens
from .common import digest, fail, iso


def methods(settings):
    defaults = {
        "cn": ["apple", "dingtalk", "feishu", "wecom", "carrier", "qr"],
        "global": ["google", "apple", "qr"],
    }
    result = list(
        settings.enabled_login_methods
        if settings.enabled_login_methods is not None
        else defaults[settings.login_profile]
    )
    if settings.email_login_enabled:
        result.append("email")
    return result


def enabled(settings, provider):
    if provider not in methods(settings):
        fail(
            503,
            "LOGIN_DISABLED",
            "此部署未启用这个登录方式，请选择已启用的方式或联系管理员",
        )


def identity_view(identity):
    return {
        "id": identity.id,
        "provider": identity.provider,
        "tenant": identity.tenant,
        "subject": identity.subject,
        "email": identity.email,
        "email_private": identity.email_private,
        "email_forwarding": identity.email_forwarding,
        "created_at": iso(identity.created_at),
    }


def resolve_identity(db, verified, settings, binding_user_id=None):
    data = verified.data()
    key = digest(verified.provider + ":" + verified.tenant + ":" + verified.subject)
    lock_bucket(db, "login-identity:" + key)
    identity = db.scalar(
        select(LoginIdentity).where(
            LoginIdentity.provider == verified.provider,
            LoginIdentity.tenant == verified.tenant,
            LoginIdentity.subject == verified.subject,
        )
    )
    if identity and binding_user_id and identity.user_id != binding_user_id:
        fail(
            409,
            "IDENTITY_ALREADY_BOUND",
            "这个登录身份已绑定另一账号，请先登录原账号处理；为保护数据，不会自动合并两个账号",
        )
    user_id = binding_user_id or (identity.user_id if identity else None)
    user = (
        db.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if user_id
        else None
    )
    if binding_user_id and user and user.channel == "password":
        fail(403, "BINDING_DISABLED", "专用内测账号使用独立密码登录")
    if user_id and not user:
        fail(401, "ACCOUNT_UNAVAILABLE", "账号已失效，请重新登录")
    if not user:
        user = User(identity="account:" + uid(), channel=verified.provider)
        db.add(user)
        db.flush()
        expiry = (
            now() + timedelta(days=settings.trial_days) if settings.trial_days else None
        )
        db.add(
            Subscription(
                user_id=user.id,
                plan="pro" if settings.trial_days else "free",
                trial=bool(settings.trial_days),
                channel="trial" if settings.trial_days else "default",
                period_ends_at=expiry,
                expires_at=expiry,
            )
        )
    if user.deletion_at and (binding_user_id or user.deletion_at <= now()):
        fail(
            403,
            "ACCOUNT_CLOSING",
            "账号正在注销，无法绑定新身份；请在冷静期内撤销注销后重试",
        )
    if not identity:
        identity = LoginIdentity(user_id=user.id, **data)
        db.add(identity)
    elif verified.email:
        # Apple 后续不返回邮箱时保留首登邮箱；隐藏邮箱不和其它平台邮箱自动匹配。
        identity.email, identity.email_private = verified.email, verified.email_private
    db.flush()
    return user, identity


def new_login(db, user, settings, device_id=None):
    session = Session(
        user_id=user.id,
        device_id=device_id,
        refresh_hash="",
        absolute_expires_at=(
            now() + timedelta(days=settings.session_max_days)
            if settings.session_max_days
            else None
        ),
    )
    db.add(session)
    return {
        **issue_tokens(db, session, settings),
        "user_id": user.id,
        "deletion_at": iso(user.deletion_at),
    }

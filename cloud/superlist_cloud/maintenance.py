"""删除过期授权、暂存密文和冷静期已满的账号。"""

from datetime import timedelta
from sqlalchemy import delete, select
from .models import (
    User,
    OTP,
    RateBucket,
    Session,
    LoginIdentity,
    AuthFlow,
    QRLogin,
    TokenReplay,
    RelayEnvelope,
    RelayReceipt,
    RelayPair,
    McpClient,
    McpCode,
    McpGrant,
    McpRequest,
    McpToken,
    now,
)
from .common import digest


def maintain(sessions, apple=None):
    with sessions.begin() as db:
        current = now()
        # Abandoned Apple consent must not leave an unrecoverable provider grant.
        for flow in db.scalars(select(AuthFlow).where(AuthFlow.expires_at <= current, AuthFlow.apple_grant.is_not(None))):
            if apple is not None:
                try:
                    apple.revoke(flow.apple_grant)
                    flow.apple_grant = None
                except Exception:
                    pass  # Retry on the next maintenance run; ciphertext is never logged.
        db.flush()
        db.execute(delete(AuthFlow).where(AuthFlow.expires_at <= current,AuthFlow.apple_grant.is_(None)))
        for model in (
            RelayEnvelope,
            RelayReceipt,
            RelayPair,
            QRLogin,
            TokenReplay,
            OTP,
            Session,
        ):
            db.execute(delete(model).where(model.expires_at <= current))
        db.execute(
            delete(RateBucket).where(RateBucket.last_at < current - timedelta(days=2))
        )
        # 远程 MCP：过期的授权页、授权码和令牌；撤销满 30 天的授权；30 天没有任何授权的注册客户端。
        for model in (McpRequest, McpCode, McpToken):
            db.execute(delete(model).where(model.expires_at <= current))
        db.execute(delete(McpGrant).where(McpGrant.revoked_at < current - timedelta(days=30)))
        used = select(McpGrant.client_id).where(McpGrant.client_id.is_not(None))
        db.execute(delete(McpClient).where(McpClient.created_at < current - timedelta(days=30), McpClient.id.not_in(used)))
    with sessions.begin() as db:
        users = list(
            db.scalars(select(User).where(User.deletion_at <= now()).with_for_update())
        )
        for user in users:
            keys = ["login-account:" + user.id, "identity:" + digest(user.identity)]
            emails = [user.identity]
            for identity in db.scalars(
                select(LoginIdentity).where(LoginIdentity.user_id == user.id)
            ):
                keys.append(
                    "login-identity:"
                    + digest(
                        ":".join((identity.provider, identity.tenant, identity.subject))
                    )
                )
                if identity.provider == "email":
                    emails.append(identity.subject)
                    keys.append("identity:" + digest(identity.subject))
            from .models import Device

            keys.extend(
                prefix + device
                for device in db.scalars(
                    select(Device.id).where(Device.user_id == user.id)
                )
                for prefix in ("relay-send:", "pair-device:", "ban:device:")
            )
            db.execute(delete(RateBucket).where(RateBucket.key.in_(keys)))
            db.execute(delete(OTP).where(OTP.identity.in_(emails)))
            db.delete(user)
    return {"deleted_accounts": len(users)}

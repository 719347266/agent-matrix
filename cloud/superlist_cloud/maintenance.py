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
    now,
)
from .common import digest


def maintain(sessions):
    with sessions.begin() as db:
        current = now()
        for model in (
            RelayEnvelope,
            RelayReceipt,
            RelayPair,
            AuthFlow,
            QRLogin,
            TokenReplay,
            OTP,
            Session,
        ):
            db.execute(delete(model).where(model.expires_at <= current))
        db.execute(
            delete(RateBucket).where(RateBucket.last_at < current - timedelta(days=2))
        )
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

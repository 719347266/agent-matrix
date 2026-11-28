"""由管理员定时执行。只清理用户明确删除的内容、过期临时数据和合同约定的历史。"""

from datetime import timedelta
from sqlalchemy import select, delete
from .models import (
    User,
    Record,
    Change,
    Attachment,
    Command,
    OTP,
    RateBucket,
    Session,
    LoginIdentity,
    AuthFlow,
    QRLogin,
    TokenReplay,
    now,
)
from .quota import membership
from .common import digest, encoded
from .security import lock_bucket
from .sync_routes import record_view


def maintain(sessions, storage, plans):
    result = {
        "deleted_accounts": 0,
        "purged_attachments": 0,
        "purged_history": 0,
        "purged_records": 0,
    }
    with sessions() as db:
        identities = list(db.execute(select(User.id, User.identity)))
    for user_id, identity in identities:
        with sessions.begin() as db:
            lock_bucket(db, "identity:" + digest(identity))
            user = db.scalar(select(User).where(User.id == user_id).with_for_update())
            if not user:
                continue
            attachments = list(
                db.scalars(select(Attachment).where(Attachment.user_id == user.id))
            )
            if user.deletion_at and user.deletion_at <= now():
                # 必须全部对象删除成功后才删除数据库，失败下次可重试。
                for obj in attachments:
                    storage.delete(obj.object_key)
                emails = list(
                    db.scalars(
                        select(LoginIdentity.subject).where(
                            LoginIdentity.user_id == user.id,
                            LoginIdentity.provider == "email",
                        )
                    )
                )
                db.execute(delete(OTP).where(OTP.identity.in_([identity, *emails])))
                db.execute(
                    delete(RateBucket).where(
                        RateBucket.key == "identity:" + digest(identity)
                    )
                )
                db.delete(user)
                result["deleted_accounts"] += 1
                continue
            _, plan = membership(db, user, plans)
            for obj in attachments:
                if (obj.state == "pending" and obj.expires_at <= now()) or (
                    obj.deleted_at
                    and obj.deleted_at + timedelta(days=plan["recovery_days"]) <= now()
                ):
                    storage.delete(obj.object_key)
                    db.delete(obj)
                    result["purged_attachments"] += 1
                elif obj.expires_at <= now():
                    storage.delete_staging(obj.object_key)
            deleted = db.scalars(
                select(Record).where(
                    Record.user_id == user.id,
                    Record.deleted_at.is_not(None),
                    Record.deleted_at <= now() - timedelta(days=plan["recovery_days"]),
                )
            )
            for record in deleted:
                if record.content:
                    for previous in db.scalars(
                        select(Change).where(
                            Change.user_id == user.id, Change.record_id == record.id
                        )
                    ):
                        previous.snapshot = {
                            **previous.snapshot,
                            "content": {},
                            "purged": True,
                        }
                        previous.size_bytes = len(encoded(previous.snapshot))
                    record.content, record.size_bytes = {}, 2
                    record.version += 1
                    record.updated_at, record.device_id = now(), "cloud-maintenance"
                    user.sequence += 1
                    snapshot = record_view(record)
                    db.add(
                        Change(
                            user_id=user.id,
                            sequence=user.sequence,
                            record_id=record.id,
                            snapshot=snapshot,
                            size_bytes=len(encoded(snapshot)),
                        )
                    )
                    result["purged_records"] += 1
            if plan["history_days"] is not None:
                # 只删连续前缀，避免时间边界导致游标洞。
                oldest = now() - timedelta(days=plan["history_days"])
                changes = db.scalars(
                    select(Change)
                    .where(Change.user_id == user.id)
                    .order_by(Change.sequence)
                    .execution_options(yield_per=100)
                )
                for change in changes:
                    if change.created_at >= oldest:
                        break
                    user.min_cursor = max(user.min_cursor, change.sequence)
                    db.delete(change)
                    result["purged_history"] += 1
            commands = db.scalars(select(Command).where(Command.user_id == user.id))
            for cmd in commands:
                if cmd.status in {"queued", "running"} and cmd.expires_at <= now():
                    cmd.status, cmd.lease_hash = "expired", None
                if cmd.status not in {
                    "queued",
                    "running",
                } and cmd.expires_at < now() - timedelta(days=30):
                    db.delete(cmd)
    with sessions.begin() as db:
        db.execute(delete(AuthFlow).where(AuthFlow.expires_at < now()))
        db.execute(delete(QRLogin).where(QRLogin.expires_at < now()))
        db.execute(delete(TokenReplay).where(TokenReplay.expires_at < now()))
        db.execute(delete(OTP).where(OTP.expires_at < now() - timedelta(days=1)))
        db.execute(
            delete(RateBucket).where(RateBucket.last_at < now() - timedelta(days=2))
        )
        db.execute(
            delete(Session).where(Session.expires_at < now() - timedelta(days=1))
        )
    return result

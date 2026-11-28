"""滑动登录期限和可选的会话绝对到期日。"""

from datetime import datetime, UTC, timedelta
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    from superlist_cloud.config import Settings

    settings = Settings()
    current = datetime.now(UTC).replace(tzinfo=None)
    absolute = (
        current + timedelta(days=settings.session_max_days)
        if settings.session_max_days
        else None
    )
    window = current + timedelta(days=settings.refresh_days)
    expiry = min(window, absolute) if absolute else window
    op.add_column("sessions", sa.Column("absolute_expires_at", sa.DateTime()))
    db = op.get_bind()
    db.execute(
        sa.text(
            "UPDATE sessions SET absolute_expires_at=:absolute, refresh_expires_at=:expiry, expires_at=:expiry "
            "WHERE revoked_at IS NULL AND expires_at>:current AND refresh_expires_at>:current"
        ).bindparams(
            *(
                sa.bindparam(k, type_=sa.DateTime())
                for k in ("absolute", "expiry", "current")
            )
        ),
        {"absolute": absolute, "expiry": expiry, "current": current},
    )
    db.execute(
        sa.text(
            "UPDATE devices SET binding_expires_at=:expiry WHERE revoked_at IS NULL AND binding_expires_at>:current"
        ).bindparams(
            sa.bindparam("expiry", type_=sa.DateTime()),
            sa.bindparam("current", type_=sa.DateTime()),
        ),
        {
            "expiry": current + timedelta(days=settings.device_proof_days),
            "current": current,
        },
    )


def downgrade():
    # 老版本把 expires_at 解释为绝对上限，回退后要求重新登录，避免遗留长期凭证。
    op.execute(
        "UPDATE sessions SET revoked_at=CURRENT_TIMESTAMP WHERE revoked_at IS NULL"
    )
    op.execute("UPDATE devices SET binding_expires_at=NULL")
    op.drop_column("sessions", "absolute_expires_at")

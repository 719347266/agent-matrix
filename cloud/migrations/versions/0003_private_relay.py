"""移除业务数据，建立仅存指纹、密文的设备中转。

Revision ID: 0003
Revises: 0002
"""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "legacy_meeting_counts",
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("month", sa.String(7), primary_key=True),
        sa.Column("used", sa.BigInteger(), nullable=False),
    )
    op.execute(
        "INSERT INTO legacy_meeting_counts (user_id, month, used) SELECT user_id, month, count(*) FROM meeting_claims GROUP BY user_id, month"
    )
    for name in (
        "changes",
        "mutations",
        "records",
        "attachments",
        "commands",
        "wechat_allowances",
        "meeting_claims",
    ):
        op.drop_table(name)
    # SQLite 使用原生 DROP COLUMN，避免重建 users 触发对子表的级联删除。
    op.drop_column("users", "sequence")
    op.drop_column("users", "min_cursor")
    op.add_column("devices", sa.Column("binding_expires_at", sa.DateTime()))
    op.add_column("sessions", sa.Column("refresh_expires_at", sa.DateTime()))
    # 旧设备证明及刷新凭证未限定滚动期限；切换时要求重新登录。
    # 已登记设备保留一天重新登录、轮换原恢复凭证的窗口。
    from datetime import datetime, UTC, timedelta

    db = op.get_bind()
    db.execute(
        sa.text(
            "UPDATE devices SET binding_expires_at=:expiry WHERE revoked_at IS NULL"
        ),
        {"expiry": datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1)},
    )
    op.execute(
        "UPDATE sessions SET revoked_at = CURRENT_TIMESTAMP WHERE revoked_at IS NULL"
    )

    def device(name, **kw):
        return sa.Column(
            name, sa.String(36), sa.ForeignKey("devices.id", ondelete="CASCADE"), **kw
        )

    def user(**kw):
        return sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            **kw,
        )

    op.create_table(
        "wechat_allowances",
        user(primary_key=True),
        sa.Column("conversation_hmac", sa.String(64), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("length(conversation_hmac) = 64"),
    )
    op.create_table(
        "meeting_claims",
        sa.Column("id", sa.String(36), primary_key=True),
        user(nullable=False, index=True),
        sa.Column("meeting_hmac", sa.String(64), nullable=False),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "meeting_hmac"),
        sa.CheckConstraint("length(meeting_hmac) = 64"),
    )
    op.create_table(
        "relay_pairs",
        sa.Column("id", sa.String(36), primary_key=True),
        device("desktop_id", nullable=False, index=True),
        device("mobile_id", index=True),
        sa.Column("desktop_fp", sa.String(64), nullable=False),
        sa.Column("mobile_fp", sa.String(64)),
        sa.Column("offer_hash", sa.String(64)),
        sa.Column("expires_at", sa.DateTime(), index=True),
    )

    def message_key():
        return [
            sa.Column(
                "pair_id",
                sa.String(36),
                sa.ForeignKey("relay_pairs.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            device("sender_id", primary_key=True),
            sa.Column("message_id", sa.String(36), primary_key=True),
        ]

    op.create_table(
        "relay_envelopes",
        *message_key(),
        device("recipient_id", nullable=False, index=True),
        sa.Column("sent_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), index=True, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "relay_receipts",
        *message_key(),
        sa.Column("expires_at", sa.DateTime(), index=True, nullable=False),
    )


def downgrade():
    raise RuntimeError(
        "0003 已永久删除旧业务表，不能降级还原；请使用隔离的迁移前备份。"
    )

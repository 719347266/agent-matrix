"""两档会员（免费 / Pro）：旧 basic、premium 并入 Pro，并新增只追加的开通记录表。

迁移幂等：已是 pro 的行不动；每个被并入的账号写一条 action=migrate 的记录，便于回溯。
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "membership_ledger",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("actor", sa.String(64), nullable=False, server_default=""),
    )
    op.create_index("ix_membership_ledger_user_id", "membership_ledger", ["user_id"])
    op.create_table(
        "usage_reports",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("month", sa.String(7), primary_key=True),
        sa.Column("sources", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("auto_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reported_at", sa.DateTime(), nullable=False),
    )
    op.execute(
        "INSERT INTO membership_ledger (at, user_id, action, plan, starts_at, expires_at, note, actor) "
        "SELECT CURRENT_TIMESTAMP, user_id, 'migrate', 'pro', period_started_at, expires_at, "
        "'旧档位 ' || plan || ' 并入 Pro，到期日不变', 'migration-0006' "
        "FROM subscriptions WHERE plan IN ('basic', 'premium')"
    )
    op.execute("UPDATE subscriptions SET plan = 'pro' WHERE plan IN ('basic', 'premium')")
    op.execute("UPDATE subscriptions SET scheduled_plan = 'pro' WHERE scheduled_plan IN ('basic', 'premium')")
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        for ev in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER membership_ledger_no_{ev.lower()} BEFORE {ev} ON membership_ledger "
                "BEGIN SELECT RAISE(ABORT, '开通记录只追加，不能修改或删除'); END"
            )
    elif dialect == "postgresql":
        op.execute(
            "CREATE FUNCTION membership_ledger_guard() RETURNS trigger AS $$ BEGIN "
            "RAISE EXCEPTION '开通记录只追加，不能修改或删除'; END; $$ LANGUAGE plpgsql"
        )
        op.execute(
            "CREATE TRIGGER membership_ledger_append_only BEFORE UPDATE OR DELETE ON membership_ledger "
            "FOR EACH ROW EXECUTE FUNCTION membership_ledger_guard()"
        )


def downgrade():
    # 记录表是审计历史，回滚时保留；仅把档位名保持为 pro（旧代码读不到 pro，需先回滚代码前人工处理）
    pass

"""Pin Apple flows and retain encrypted credentials for revocation."""
from alembic import op
import sqlalchemy as sa
revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("login_identities",sa.Column("email_forwarding",sa.Boolean(),nullable=False,server_default=sa.true()))
    for name, kind in [("client_id",sa.String(254)),("mode",sa.String(16)),("error",sa.String(40)),("apple_grant",sa.Text())]:
        op.add_column("auth_flows",sa.Column(name,kind,nullable=True))
    op.create_table("apple_grants",sa.Column("id",sa.String(36),primary_key=True),sa.Column("user_id",sa.String(36),sa.ForeignKey("users.id",ondelete="CASCADE"),nullable=False),sa.Column("client_id",sa.String(254),nullable=False),sa.Column("token",sa.Text(),nullable=False))
    op.create_index("ix_apple_grants_user_id","apple_grants",["user_id"])

def downgrade():
    with op.batch_alter_table("login_identities") as batch:
        batch.drop_column("email_forwarding")
    op.drop_table("apple_grants")
    with op.batch_alter_table("auth_flows") as batch:
        for name in ("client_id","mode","error","apple_grant"):
            batch.drop_column(name)

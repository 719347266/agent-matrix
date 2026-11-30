"""One explicitly provisioned password account for product acceptance."""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dedicated_login",
        sa.Column("slot", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("salt", sa.LargeBinary, nullable=False),
        sa.Column("verifier", sa.LargeBinary, nullable=True),
        sa.CheckConstraint("slot = 1"),
    )


def downgrade():
    op.drop_table("dedicated_login")

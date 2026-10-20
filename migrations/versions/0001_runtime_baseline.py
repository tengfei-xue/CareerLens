"""Infrastructure baseline only; no identity or user business tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_runtime_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "infrastructure_checks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("status IN ('retry','failed','succeeded')", name="ck_check_status"),
        sa.CheckConstraint("attempts > 0", name="ck_check_attempts"),
    )


def downgrade():
    op.drop_table("infrastructure_checks")
    # The extension may be shared by future tables; never drop it implicitly.

"""Append-only workspace management authorization decisions."""

from pathlib import Path

from alembic import op

revision = "0034_admin_access_audit"
down_revision = "0033_preparation_schedules"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Removing access audit requires an explicit reviewed retention plan")

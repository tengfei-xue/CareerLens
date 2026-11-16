"""Persist private long-term preparation schedules, separate from execution budgets."""

from pathlib import Path

from alembic import op

revision = "0033_preparation_schedules"
down_revision = "0032_user_preferences"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Preparation schedules require an explicit reviewed recovery plan")

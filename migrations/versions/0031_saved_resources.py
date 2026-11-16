"""Persist personal bookmarks and notes independently from immutable sources."""

from pathlib import Path

from alembic import op

revision = "0031_saved_resources"
down_revision = "0030_interview_preparation_plans"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Personal resources require an explicit reviewed recovery plan")

"""Persist version-bound interview preparation drafts."""

from pathlib import Path

from alembic import op

revision = "0030_interview_preparation_plans"
down_revision = "0029_role_archive"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Interview preparation plans require an explicit reviewed recovery plan")

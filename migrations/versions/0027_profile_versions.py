"""Persist workspace-scoped, versioned personal background facts."""

from pathlib import Path

from alembic import op

revision = "0027_profile_versions"
down_revision = "0026_research_delivery"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Personal profile history requires an explicit reviewed recovery plan")

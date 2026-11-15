"""Retain archived roles as immutable versions."""

from pathlib import Path

from alembic import op

revision = "0029_role_archive"
down_revision = "0028_role_versions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Archived role history requires a reviewed recovery plan")

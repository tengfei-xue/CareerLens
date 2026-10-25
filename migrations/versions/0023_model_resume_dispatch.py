"""Fence model recovery messages and atomically append idempotent dispatches."""

from pathlib import Path

from alembic import op

revision = "0023_model_resume_dispatch"
down_revision = "0022_checkpoint_model_owner"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Removing recovery dispatch history requires an explicit recovery plan")

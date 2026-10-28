"""Converge STARTED model sends under pause/cancel into reconciling."""

from pathlib import Path

from alembic import op

revision = "0024_model_started_control"
down_revision = "0023_model_resume_dispatch"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Restoring the STARTED/control convergence gap requires an explicit plan")

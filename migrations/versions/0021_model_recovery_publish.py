"""Add restricted v2 report publication and recovery state checks."""

from pathlib import Path

from alembic import op

revision = "0021_model_recovery_publish"
down_revision = "0020_model_graph_adapter"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Model publication requires an explicit recovery plan")

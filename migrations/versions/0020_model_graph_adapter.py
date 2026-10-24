"""Add v2 model evidence seals and dispatch the v2 operation adapter."""

from pathlib import Path

from alembic import op

revision = "0020_model_graph_adapter"
down_revision = "0019_model_ledger_set_checks"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Model graph adapter requires an explicit recovery plan")

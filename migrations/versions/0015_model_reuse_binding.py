"""Reject incomplete model reuse bindings without changing historical obligations."""

from pathlib import Path

from alembic import op

revision = "0015_model_reuse_binding"
down_revision = "0014_model_coordinator_repair"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Model obligations require an explicit recovery plan")

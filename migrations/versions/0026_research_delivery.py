"""Append-only delivery epochs for explicit non-model research-v1 recovery."""

from pathlib import Path

from alembic import op

revision = "0026_research_delivery"
down_revision = "0025_model_network_consent"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Delivery history cannot be collapsed into an earlier outbox schema")

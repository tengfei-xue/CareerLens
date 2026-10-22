"""R1b durable model operation coordinator; 0012 remains frozen."""

from pathlib import Path

from alembic import op

revision = "0013_model_operation_coordinator"
down_revision = "0012_model_operation_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        Path(__file__).with_name("0013_model_operation_coordinator.sql").read_text(encoding="utf-8")
    )


def downgrade():
    raise RuntimeError("Removing durable model coordination requires an explicit recovery plan")

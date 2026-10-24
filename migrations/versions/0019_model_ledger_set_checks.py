"""Collect ledger consistency inputs once while preserving all deferred checks."""

from pathlib import Path

from alembic import op

revision = "0019_model_ledger_set_checks"
down_revision = "0018_model_consent_windows"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Model ledger consistency requires an explicit recovery plan")

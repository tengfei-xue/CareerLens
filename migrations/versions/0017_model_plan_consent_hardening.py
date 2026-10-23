"""Harden profile-plan-v2 consent validation, locking and integrity."""

from pathlib import Path

from alembic import op

revision = "0017_model_consent_hardening"
down_revision = "0016_model_plan_consent"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Model consent history requires an explicit recovery plan")

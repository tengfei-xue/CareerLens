"""Restore exact account containment for profile-plan-v2 consent windows."""

from pathlib import Path

from alembic import op

revision = "0018_model_consent_windows"
down_revision = "0017_model_consent_hardening"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Model consent history requires an explicit recovery plan")

"""Restrict model-run checkpoints to the task owner within each workspace."""

from pathlib import Path

from alembic import op

revision = "0022_checkpoint_model_owner"
down_revision = "0021_model_recovery_publish"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Removing model checkpoint isolation requires an explicit recovery plan")

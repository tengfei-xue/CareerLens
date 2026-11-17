"""Keep resume readiness valid in the migration session with temporary policies."""

from pathlib import Path

from alembic import op

revision = "0036_audit_upgrade_session"
down_revision = "0035_audit_policy_roles"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Audit readiness normalization is forward-only")

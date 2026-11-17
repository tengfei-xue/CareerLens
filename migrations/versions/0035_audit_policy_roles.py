"""Portable audit policy readiness across PostgreSQL role OID changes."""

from pathlib import Path

from alembic import op

revision = "0035_audit_policy_roles"
down_revision = "0034_admin_access_audit"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Audit readiness normalization is forward-only")

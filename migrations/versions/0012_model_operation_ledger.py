"""Model ledger schema and fail-closed R1a security; no send/finish coordinator."""

from pathlib import Path

from alembic import op

revision = "0012_model_operation_ledger"
down_revision = "0011_source_integrity"
branch_labels = None
depends_on = None


def upgrade():
    # Versioned SQL is frozen with this migration, never imported from live ORM metadata.
    for suffix in ("functions", "tables", "guards"):
        op.execute(Path(__file__).with_name(f"0012_{suffix}.sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Removing model obligations requires an explicit recovery plan")

"""Pin exact object manifests without rewriting historical source versions."""

from alembic import op

revision = "0011_source_integrity"
down_revision = "0010_checkpoint_delete_fence"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    LOCK TABLE source_versions IN ACCESS EXCLUSIVE MODE;
    ALTER TABLE source_versions
        ADD COLUMN storage_format text NOT NULL DEFAULT 'legacy-v1',
        ADD COLUMN manifest_sha256 varchar(64),
        ADD CONSTRAINT ck_source_versions_storage CHECK (
            (storage_format = 'legacy-v1' AND manifest_sha256 IS NULL) OR
            (storage_format = 'sha256-v1' AND manifest_sha256 IS NOT NULL
                AND manifest_sha256 ~ '^[0-9a-f]{64}$'));
    """)


def downgrade():
    raise RuntimeError("Removing object integrity anchors requires an explicit recovery plan")

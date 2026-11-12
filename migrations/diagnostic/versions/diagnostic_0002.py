"""Bind snapshots and job identity to the individual owner as well as workspace."""

from alembic import op

revision = "diagnostic_0002"
down_revision = "diagnostic_0001"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE cr_diagnostic.sessions DROP CONSTRAINT sessions_workspace_id_current_snapshot_digest_fkey;
    ALTER TABLE cr_diagnostic.reviews DROP CONSTRAINT reviews_workspace_id_snapshot_digest_fkey;
    ALTER TABLE cr_diagnostic.results DROP CONSTRAINT results_workspace_id_snapshot_digest_fkey;
    ALTER TABLE cr_diagnostic.input_snapshots DROP CONSTRAINT input_snapshots_pkey;
    ALTER TABLE cr_diagnostic.input_snapshots ADD PRIMARY KEY (workspace_id,owner_id,snapshot_digest);
    ALTER TABLE cr_diagnostic.sessions DROP CONSTRAINT sessions_workspace_id_job_id_key;
    ALTER TABLE cr_diagnostic.sessions ADD UNIQUE (workspace_id,owner_id,job_id);
    ALTER TABLE cr_diagnostic.sessions ADD FOREIGN KEY (workspace_id,owner_id,current_snapshot_digest)
        REFERENCES cr_diagnostic.input_snapshots(workspace_id,owner_id,snapshot_digest);
    ALTER TABLE cr_diagnostic.reviews ADD FOREIGN KEY (workspace_id,owner_id,snapshot_digest)
        REFERENCES cr_diagnostic.input_snapshots(workspace_id,owner_id,snapshot_digest);
    ALTER TABLE cr_diagnostic.results ADD FOREIGN KEY (workspace_id,owner_id,snapshot_digest)
        REFERENCES cr_diagnostic.input_snapshots(workspace_id,owner_id,snapshot_digest);
    """)


def downgrade():
    raise RuntimeError("Owner isolation cannot be removed")

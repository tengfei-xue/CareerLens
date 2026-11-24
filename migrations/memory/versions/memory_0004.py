"""Remember dismissed suggestions without retaining their text."""

from alembic import op

revision = "memory_0004"
down_revision = "memory_0003"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE cr_memory.suggestion_dismissals (
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            suggestion_id uuid NOT NULL,
            profile_revision integer NOT NULL,
            PRIMARY KEY (workspace_id,owner_id,suggestion_id),
            FOREIGN KEY (workspace_id,owner_id,profile_revision)
                REFERENCES public.profile_versions(workspace_id,owner_id,revision)
                ON DELETE CASCADE
        );
        CREATE INDEX ix_memory_dismissal_profile
            ON cr_memory.suggestion_dismissals(workspace_id,owner_id,profile_revision);
        ALTER TABLE cr_memory.suggestion_dismissals ENABLE ROW LEVEL SECURITY;
        ALTER TABLE cr_memory.suggestion_dismissals FORCE ROW LEVEL SECURITY;
        CREATE POLICY memory_dismissal_owner ON cr_memory.suggestion_dismissals TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        GRANT SELECT,INSERT ON cr_memory.suggestion_dismissals TO cr_app;
    """)


def downgrade():
    raise RuntimeError("Removing Memory review history requires a reviewed recovery plan")

"""Allow the private core erasure executor to scrub owned Memory content."""

from alembic import op

revision = "memory_0003"
down_revision = "memory_0002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        GRANT USAGE ON SCHEMA cr_memory TO cr_personal_data_executor;
        GRANT SELECT,UPDATE ON cr_memory.facts TO cr_personal_data_executor;
        DROP POLICY IF EXISTS personal_erasure_memory ON cr_memory.facts;
        CREATE POLICY personal_erasure_memory ON cr_memory.facts
            TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
    """)


def downgrade():
    raise RuntimeError("Removing Memory erasure requires a reviewed recovery plan")

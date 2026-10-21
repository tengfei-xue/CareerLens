"""Fence LangGraph checkpoint deletion by the active research run lease."""

from alembic import op

revision = "0010_checkpoint_delete_fence"
down_revision = "0009_research_checkpoint_fencing"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE FUNCTION cr_guard_research_checkpoint_delete() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
    DECLARE
        workspace uuid := nullif(current_setting('cr.workspace_id',true),'')::uuid;
        run_id uuid;
        owner text := nullif(current_setting('cr.run_owner',true),'');
        token integer := nullif(current_setting('cr.fencing_token',true),'')::integer;
    BEGIN
        IF OLD.thread_id !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
           OR workspace IS NULL OR owner IS NULL OR token IS NULL THEN
            RAISE EXCEPTION 'research checkpoint lease context required' USING ERRCODE='42501';
        END IF;
        run_id := OLD.thread_id::uuid;
        IF OLD.workspace_id <> workspace OR NOT EXISTS (
            SELECT 1 FROM research_runs r
            JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
            WHERE r.workspace_id=workspace AND r.id=run_id AND r.status='running'
              AND r.lease_owner=owner AND r.fencing_token=token AND r.lease_until>now()
              AND t.current_run_id=r.id
        ) THEN
            RAISE EXCEPTION 'research checkpoint lease lost' USING ERRCODE='42501';
        END IF;
        RETURN OLD;
    END $$;
    REVOKE ALL ON FUNCTION cr_guard_research_checkpoint_delete() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION cr_guard_research_checkpoint_delete() TO cr_app;
    CREATE TRIGGER checkpoints_research_delete_fence BEFORE DELETE ON checkpoints
        FOR EACH ROW EXECUTE FUNCTION cr_guard_research_checkpoint_delete();
    CREATE TRIGGER checkpoint_blobs_research_delete_fence BEFORE DELETE ON checkpoint_blobs
        FOR EACH ROW EXECUTE FUNCTION cr_guard_research_checkpoint_delete();
    CREATE TRIGGER checkpoint_writes_research_delete_fence BEFORE DELETE ON checkpoint_writes
        FOR EACH ROW EXECUTE FUNCTION cr_guard_research_checkpoint_delete();
    """)


def downgrade():
    raise RuntimeError("Removing checkpoint deletion fencing requires an explicit recovery plan")

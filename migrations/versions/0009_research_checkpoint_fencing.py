"""Fence every LangGraph checkpoint write by the active research run lease."""

from alembic import op

revision = "0009_research_checkpoint_fencing"
down_revision = "0008_research_outbox_lease"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE FUNCTION cr_guard_research_checkpoint() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
    DECLARE
        workspace uuid := nullif(current_setting('cr.workspace_id',true),'')::uuid;
        run_id uuid;
        owner text := nullif(current_setting('cr.run_owner',true),'');
        token integer := nullif(current_setting('cr.fencing_token',true),'')::integer;
    BEGIN
        IF NEW.thread_id !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
           OR workspace IS NULL OR owner IS NULL OR token IS NULL THEN
            RAISE EXCEPTION 'research checkpoint lease context required' USING ERRCODE='42501';
        END IF;
        run_id := NEW.thread_id::uuid;
        IF NOT EXISTS (
            SELECT 1 FROM research_runs r
            JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
            WHERE r.workspace_id=workspace AND r.id=run_id AND r.status='running'
              AND r.lease_owner=owner AND r.fencing_token=token AND r.lease_until>now()
              AND t.current_run_id=r.id
        ) THEN
            RAISE EXCEPTION 'research checkpoint lease lost' USING ERRCODE='42501';
        END IF;
        RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION cr_guard_research_checkpoint() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION cr_guard_research_checkpoint() TO cr_app;
    CREATE TRIGGER checkpoints_research_fence BEFORE INSERT OR UPDATE ON checkpoints
        FOR EACH ROW EXECUTE FUNCTION cr_guard_research_checkpoint();
    CREATE TRIGGER checkpoint_blobs_research_fence BEFORE INSERT OR UPDATE ON checkpoint_blobs
        FOR EACH ROW EXECUTE FUNCTION cr_guard_research_checkpoint();
    CREATE TRIGGER checkpoint_writes_research_fence BEFORE INSERT OR UPDATE ON checkpoint_writes
        FOR EACH ROW EXECUTE FUNCTION cr_guard_research_checkpoint();
    """)


def downgrade():
    raise RuntimeError("Removing checkpoint fencing requires an explicit recovery plan")

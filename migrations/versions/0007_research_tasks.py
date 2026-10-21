"""Add workspace research runs, durable delivery, reports and LangGraph checkpoints."""

from alembic import op

revision = "0007_research_tasks"
down_revision = "0006_chunk_embeddings"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE research_tasks (
        workspace_id uuid NOT NULL REFERENCES workspaces(id), id uuid NOT NULL,
        owner_id uuid NOT NULL, task_type varchar(32) NOT NULL DEFAULT 'source_research',
        goal text NOT NULL, status varchar(24) NOT NULL DEFAULT 'queued', current_run_id uuid,
        version integer NOT NULL DEFAULT 1, cancel_requested boolean NOT NULL DEFAULT false,
        pause_requested boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT pk_research_tasks PRIMARY KEY (workspace_id,id),
        CONSTRAINT uq_research_tasks_workspace_id UNIQUE (workspace_id,id),
        CONSTRAINT fk_research_tasks_owner FOREIGN KEY (workspace_id,owner_id)
            REFERENCES memberships(workspace_id,user_id),
        CONSTRAINT ck_research_tasks_type CHECK (task_type='source_research'),
        CONSTRAINT ck_research_tasks_goal CHECK (btrim(goal)<>'' AND char_length(goal)<=4000),
        CONSTRAINT ck_research_tasks_status CHECK (status IN
            ('queued','running','waiting_user','paused','retry_wait','reconciling','succeeded','partial','failed','cancelled')),
        CONSTRAINT ck_research_tasks_version CHECK (version>0)
    );
    CREATE INDEX ix_research_tasks_workspace_status ON research_tasks(workspace_id,status,created_at);

    CREATE TABLE research_runs (
        workspace_id uuid NOT NULL, id uuid NOT NULL, task_id uuid NOT NULL,
        parent_run_id uuid, generation integer NOT NULL, status varchar(24) NOT NULL DEFAULT 'queued',
        graph_version text NOT NULL, input_snapshot jsonb NOT NULL, budget jsonb NOT NULL,
        lease_owner text, lease_until timestamptz, fencing_token integer NOT NULL DEFAULT 0,
        started_at timestamptz, finished_at timestamptz, error_code text,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT pk_research_runs PRIMARY KEY (workspace_id,id),
        CONSTRAINT uq_research_runs_workspace_id UNIQUE (workspace_id,id),
        CONSTRAINT uq_research_runs_task_id UNIQUE (workspace_id,task_id,id),
        CONSTRAINT uq_research_runs_generation UNIQUE (workspace_id,task_id,generation),
        CONSTRAINT fk_research_runs_task FOREIGN KEY (workspace_id,task_id)
            REFERENCES research_tasks(workspace_id,id),
        CONSTRAINT fk_research_runs_parent FOREIGN KEY (workspace_id,task_id,parent_run_id)
            REFERENCES research_runs(workspace_id,task_id,id),
        CONSTRAINT ck_research_runs_generation CHECK (generation>0 AND fencing_token>=0),
        CONSTRAINT ck_research_runs_status CHECK (status IN
            ('queued','running','waiting_user','paused','retry_wait','reconciling','succeeded','partial','failed','cancelled')),
        CONSTRAINT ck_research_runs_input CHECK (jsonb_typeof(input_snapshot)='object'),
        CONSTRAINT ck_research_runs_budget CHECK (jsonb_typeof(budget)='object'),
        CONSTRAINT ck_research_runs_graph_version CHECK (btrim(graph_version)<>''),
        CONSTRAINT ck_research_runs_lease CHECK
            ((status='running' AND lease_owner IS NOT NULL AND lease_until IS NOT NULL) OR status<>'running')
    );
    ALTER TABLE research_tasks ADD CONSTRAINT fk_research_tasks_current_run
        FOREIGN KEY (workspace_id,id,current_run_id)
        REFERENCES research_runs(workspace_id,task_id,id) DEFERRABLE INITIALLY DEFERRED;
    CREATE INDEX ix_research_runs_lease ON research_runs(status,lease_until);

    CREATE TABLE research_task_events (
        workspace_id uuid NOT NULL, task_id uuid NOT NULL, seq bigint NOT NULL, run_id uuid,
        event_type text NOT NULL, payload jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT pk_research_task_events PRIMARY KEY (workspace_id,task_id,seq),
        CONSTRAINT fk_research_events_task FOREIGN KEY (workspace_id,task_id)
            REFERENCES research_tasks(workspace_id,id),
        CONSTRAINT fk_research_events_run FOREIGN KEY (workspace_id,task_id,run_id)
            REFERENCES research_runs(workspace_id,task_id,id),
        CONSTRAINT ck_research_events_values CHECK (seq>0 AND btrim(event_type)<>''),
        CONSTRAINT ck_research_events_payload CHECK (jsonb_typeof(payload)='object')
    );

    CREATE TABLE research_outbox_events (
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL, task_id uuid NOT NULL, run_id uuid NOT NULL,
        event_type text NOT NULL DEFAULT 'research.run', payload jsonb NOT NULL,
        attempts integer NOT NULL DEFAULT 0, created_at timestamptz NOT NULL DEFAULT now(),
        published_at timestamptz, next_attempt_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_research_outbox_run UNIQUE(workspace_id,run_id,event_type),
        CONSTRAINT fk_research_outbox_run FOREIGN KEY (workspace_id,task_id,run_id)
            REFERENCES research_runs(workspace_id,task_id,id),
        CONSTRAINT ck_research_outbox CHECK (attempts>=0 AND btrim(event_type)<>''),
        CONSTRAINT ck_research_outbox_payload CHECK (jsonb_typeof(payload)='object')
    );
    CREATE INDEX ix_research_outbox_pending ON research_outbox_events(published_at,next_attempt_at);

    CREATE TABLE research_reports (
        workspace_id uuid NOT NULL REFERENCES workspaces(id), id uuid NOT NULL, task_id uuid NOT NULL,
        run_id uuid NOT NULL, revision integer NOT NULL, schema_version text NOT NULL,
        body_json jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT pk_research_reports PRIMARY KEY (workspace_id,id),
        CONSTRAINT uq_research_reports_workspace_id UNIQUE(workspace_id,id),
        CONSTRAINT uq_research_report_revision UNIQUE(workspace_id,task_id,revision),
        CONSTRAINT uq_research_report_run UNIQUE(workspace_id,run_id),
        CONSTRAINT fk_research_reports_run FOREIGN KEY (workspace_id,task_id,run_id)
            REFERENCES research_runs(workspace_id,task_id,id),
        CONSTRAINT ck_research_reports_revision CHECK (revision>0 AND btrim(schema_version)<>''),
        CONSTRAINT ck_research_reports_body CHECK (jsonb_typeof(body_json)='object')
    );
    CREATE TABLE research_claims (
        workspace_id uuid NOT NULL, report_id uuid NOT NULL, id uuid NOT NULL,
        claim_type varchar(16) NOT NULL, text text NOT NULL, review_status varchar(16) NOT NULL,
        CONSTRAINT pk_research_claims PRIMARY KEY(workspace_id,report_id,id),
        CONSTRAINT fk_research_claims_report FOREIGN KEY(workspace_id,report_id)
            REFERENCES research_reports(workspace_id,id),
        CONSTRAINT ck_research_claim_type CHECK(claim_type IN ('fact','inference','unknown')),
        CONSTRAINT ck_research_claim_review CHECK(review_status IN ('verified','unverified','unknown')),
        CONSTRAINT ck_research_claim_text CHECK(btrim(text)<>'')
    );
    CREATE TABLE research_citations (
        workspace_id uuid NOT NULL, report_id uuid NOT NULL, claim_id uuid NOT NULL,
        ordinal integer NOT NULL, source_id uuid NOT NULL, source_version_id uuid NOT NULL,
        chunk_id uuid NOT NULL, quote text NOT NULL, locator_json jsonb NOT NULL,
        CONSTRAINT pk_research_citations PRIMARY KEY
            (workspace_id,report_id,claim_id,ordinal,source_id,source_version_id,chunk_id),
        CONSTRAINT fk_research_citations_claim FOREIGN KEY(workspace_id,report_id,claim_id)
            REFERENCES research_claims(workspace_id,report_id,id),
        CONSTRAINT fk_research_citations_version FOREIGN KEY(workspace_id,source_id,source_version_id)
            REFERENCES source_versions(workspace_id,source_id,id),
        CONSTRAINT fk_research_citations_chunk FOREIGN KEY(workspace_id,source_version_id,chunk_id)
            REFERENCES chunks(workspace_id,source_version_id,id),
        CONSTRAINT ck_research_citations_quote CHECK(ordinal>=0 AND btrim(quote)<>''),
        CONSTRAINT ck_research_citations_locator CHECK(jsonb_typeof(locator_json)='object')
    );

    CREATE FUNCTION cr_research_immutable() RETURNS trigger LANGUAGE plpgsql
        SET search_path=pg_catalog,public AS $$ BEGIN
            RAISE EXCEPTION 'research history is immutable' USING ERRCODE='23514';
        END $$;
    CREATE TRIGGER research_task_events_immutable BEFORE UPDATE OR DELETE ON research_task_events
        FOR EACH ROW EXECUTE FUNCTION cr_research_immutable();
    CREATE TRIGGER research_reports_immutable BEFORE UPDATE OR DELETE ON research_reports
        FOR EACH ROW EXECUTE FUNCTION cr_research_immutable();
    CREATE TRIGGER research_claims_immutable BEFORE UPDATE OR DELETE ON research_claims
        FOR EACH ROW EXECUTE FUNCTION cr_research_immutable();
    CREATE TRIGGER research_citations_immutable BEFORE UPDATE OR DELETE ON research_citations
        FOR EACH ROW EXECUTE FUNCTION cr_research_immutable();
    REVOKE ALL ON FUNCTION cr_research_immutable() FROM PUBLIC;

    -- Pinned langgraph-checkpoint-postgres schema. The application only gets DML
    -- access through WorkspaceContext; schema changes remain migration-owned.
    CREATE TABLE checkpoint_migrations (v integer PRIMARY KEY);
    INSERT INTO checkpoint_migrations(v) SELECT generate_series(0,9);
    CREATE TABLE checkpoints (
        thread_id text NOT NULL, checkpoint_ns text NOT NULL DEFAULT '', checkpoint_id text NOT NULL,
        parent_checkpoint_id text, type text, checkpoint jsonb NOT NULL, metadata jsonb NOT NULL DEFAULT '{}',
        PRIMARY KEY(thread_id,checkpoint_ns,checkpoint_id)
    );
    CREATE TABLE checkpoint_blobs (
        thread_id text NOT NULL, checkpoint_ns text NOT NULL DEFAULT '', channel text NOT NULL,
        version text NOT NULL, type text NOT NULL, blob bytea,
        PRIMARY KEY(thread_id,checkpoint_ns,channel,version)
    );
    CREATE TABLE checkpoint_writes (
        thread_id text NOT NULL, checkpoint_ns text NOT NULL DEFAULT '', checkpoint_id text NOT NULL,
        task_id text NOT NULL, idx integer NOT NULL, channel text NOT NULL, type text, blob bytea NOT NULL,
        task_path text NOT NULL DEFAULT '',
        PRIMARY KEY(thread_id,checkpoint_ns,checkpoint_id,task_id,idx)
    );
    ALTER TABLE checkpoints ADD COLUMN workspace_id uuid NOT NULL DEFAULT cr_workspace_id()
        REFERENCES workspaces(id);
    ALTER TABLE checkpoint_blobs ADD COLUMN workspace_id uuid NOT NULL DEFAULT cr_workspace_id()
        REFERENCES workspaces(id);
    ALTER TABLE checkpoint_writes ADD COLUMN workspace_id uuid NOT NULL DEFAULT cr_workspace_id()
        REFERENCES workspaces(id);
    CREATE INDEX checkpoints_thread_id_idx ON checkpoints(thread_id);
    CREATE INDEX checkpoint_blobs_thread_id_idx ON checkpoint_blobs(thread_id);
    CREATE INDEX checkpoint_writes_thread_id_idx ON checkpoint_writes(thread_id);
    """)

    for table in (
        "research_tasks",
        "research_runs",
        "research_task_events",
        "research_outbox_events",
        "research_reports",
        "research_claims",
        "research_citations",
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        predicate = (
            "workspace_id=cr_workspace_id() AND EXISTS "
            "(SELECT 1 FROM workspaces w WHERE w.id=cr_workspace_id())"
        )
        op.execute(
            f"CREATE POLICY {table}_workspace ON {table} TO cr_app "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )

    op.execute("""
    GRANT SELECT,INSERT,UPDATE ON research_tasks,research_runs,research_outbox_events TO cr_app;
    GRANT SELECT,INSERT ON research_task_events,research_reports,research_claims,research_citations TO cr_app;
    GRANT SELECT,INSERT,UPDATE,DELETE ON checkpoints,checkpoint_blobs,checkpoint_writes TO cr_app;
    GRANT SELECT ON checkpoint_migrations TO cr_app;
    """)


def downgrade():
    raise RuntimeError("Removing persisted research history requires an explicit recovery plan")

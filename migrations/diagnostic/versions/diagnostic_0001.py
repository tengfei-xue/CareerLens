"""Immutable persistence for the minimum single-job diagnostic slice."""

from alembic import op

revision = "diagnostic_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        REVOKE ALL ON SCHEMA cr_diagnostic FROM PUBLIC;
        GRANT USAGE ON SCHEMA cr_diagnostic TO cr_app;

        CREATE TABLE cr_diagnostic.input_snapshots (
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            snapshot_digest varchar(64) NOT NULL,
            job_id text NOT NULL,
            body_json jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, snapshot_digest),
            CONSTRAINT fk_diagnostic_snapshot_owner FOREIGN KEY (workspace_id, owner_id)
                REFERENCES public.memberships(workspace_id, user_id),
            CONSTRAINT ck_diagnostic_snapshot_digest CHECK (snapshot_digest ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_diagnostic_snapshot_job CHECK (btrim(job_id) <> '' AND char_length(job_id) <= 64),
            CONSTRAINT ck_diagnostic_snapshot_body CHECK (jsonb_typeof(body_json)='object')
        );

        CREATE TABLE cr_diagnostic.sessions (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            owner_id uuid NOT NULL,
            job_id text NOT NULL,
            current_snapshot_digest varchar(64) NOT NULL,
            current_review_revision integer NOT NULL,
            review_state text NOT NULL,
            current_result_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, job_id),
            FOREIGN KEY (workspace_id, owner_id) REFERENCES public.memberships(workspace_id, user_id),
            FOREIGN KEY (workspace_id, current_snapshot_digest)
                REFERENCES cr_diagnostic.input_snapshots(workspace_id, snapshot_digest),
            CONSTRAINT ck_diagnostic_session_job CHECK (btrim(job_id) <> '' AND char_length(job_id) <= 64),
            CONSTRAINT ck_diagnostic_session_revision CHECK (current_review_revision > 0),
            CONSTRAINT ck_diagnostic_session_state CHECK (review_state IN ('draft','reviewed','confirmed','executed'))
        );

        CREATE TABLE cr_diagnostic.reviews (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            session_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            snapshot_digest varchar(64) NOT NULL,
            revision integer NOT NULL,
            state text NOT NULL,
            review_digest varchar(64) NOT NULL,
            confirmed_digest varchar(64),
            body_json jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, session_id, revision),
            FOREIGN KEY (workspace_id, session_id) REFERENCES cr_diagnostic.sessions(workspace_id, id),
            FOREIGN KEY (workspace_id, owner_id) REFERENCES public.memberships(workspace_id, user_id),
            FOREIGN KEY (workspace_id, snapshot_digest)
                REFERENCES cr_diagnostic.input_snapshots(workspace_id, snapshot_digest),
            CONSTRAINT ck_diagnostic_review_state CHECK (state IN ('draft','reviewed','confirmed')),
            CONSTRAINT ck_diagnostic_review_digest CHECK (review_digest ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_diagnostic_confirmed_digest CHECK (
                confirmed_digest IS NULL OR confirmed_digest ~ '^[0-9a-f]{64}$'
            ),
            CONSTRAINT ck_diagnostic_review_body CHECK (jsonb_typeof(body_json)='object')
        );

        CREATE TABLE cr_diagnostic.results (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            session_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            snapshot_digest varchar(64) NOT NULL,
            review_revision integer NOT NULL,
            body_json jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, session_id, review_revision),
            FOREIGN KEY (workspace_id, session_id) REFERENCES cr_diagnostic.sessions(workspace_id, id),
            FOREIGN KEY (workspace_id, owner_id) REFERENCES public.memberships(workspace_id, user_id),
            FOREIGN KEY (workspace_id, snapshot_digest)
                REFERENCES cr_diagnostic.input_snapshots(workspace_id, snapshot_digest),
            CONSTRAINT ck_diagnostic_result_body CHECK (jsonb_typeof(body_json)='object')
        );

        ALTER TABLE cr_diagnostic.sessions
            ADD CONSTRAINT fk_diagnostic_session_result FOREIGN KEY (workspace_id, current_result_id)
            REFERENCES cr_diagnostic.results(workspace_id, id);

        CREATE TABLE cr_diagnostic.events (
            workspace_id uuid NOT NULL,
            id uuid NOT NULL,
            session_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            event_type text NOT NULL,
            payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, id),
            FOREIGN KEY (workspace_id, session_id) REFERENCES cr_diagnostic.sessions(workspace_id, id),
            FOREIGN KEY (workspace_id, owner_id) REFERENCES public.memberships(workspace_id, user_id),
            CONSTRAINT ck_diagnostic_event_type CHECK (event_type IN ('draft','reviewed','confirmed','executed','input_replaced')),
            CONSTRAINT ck_diagnostic_event_payload CHECK (jsonb_typeof(payload)='object')
        );

        CREATE OR REPLACE FUNCTION cr_diagnostic.immutable_result_guard() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog,cr_diagnostic AS $$
        BEGIN
            RAISE EXCEPTION 'diagnostic result history is immutable' USING ERRCODE='23514';
        END $$;
        REVOKE ALL ON FUNCTION cr_diagnostic.immutable_result_guard() FROM PUBLIC;
        CREATE TRIGGER diagnostic_result_immutable
            BEFORE UPDATE OR DELETE ON cr_diagnostic.results
            FOR EACH ROW EXECUTE FUNCTION cr_diagnostic.immutable_result_guard();

        CREATE INDEX ix_diagnostic_events_session
            ON cr_diagnostic.events(workspace_id, session_id, created_at, id);
        CREATE INDEX ix_diagnostic_results_session
            ON cr_diagnostic.results(workspace_id, session_id, created_at, id);

        ALTER TABLE cr_diagnostic.input_snapshots ENABLE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.input_snapshots FORCE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.sessions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.sessions FORCE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.reviews ENABLE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.reviews FORCE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.results ENABLE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.results FORCE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE cr_diagnostic.events FORCE ROW LEVEL SECURITY;

        CREATE POLICY diagnostic_snapshot_owner ON cr_diagnostic.input_snapshots TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY diagnostic_session_owner ON cr_diagnostic.sessions TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY diagnostic_review_owner ON cr_diagnostic.reviews TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY diagnostic_result_owner ON cr_diagnostic.results TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY diagnostic_event_owner ON cr_diagnostic.events TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());

        GRANT SELECT, INSERT ON cr_diagnostic.input_snapshots TO cr_app;
        GRANT SELECT, INSERT, UPDATE ON cr_diagnostic.sessions TO cr_app;
        GRANT SELECT, INSERT, UPDATE ON cr_diagnostic.reviews TO cr_app;
        GRANT SELECT, INSERT ON cr_diagnostic.results TO cr_app;
        GRANT SELECT, INSERT ON cr_diagnostic.events TO cr_app;
        GRANT SELECT ON cr_diagnostic.alembic_version TO cr_app;
        """
    )


def downgrade():
    raise RuntimeError(
        "Diagnostic history is immutable; removal requires an explicit recovery plan"
    )

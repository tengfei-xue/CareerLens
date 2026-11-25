"""Bind private sources and their immutable descendants to one workspace member."""

import re

from alembic import op
from sqlalchemy import text

revision = "0067_source_library_ownership"
down_revision = "0066_self_report_questions"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Source ownership requires the intact previous contract")
    op.execute("ALTER TABLE public.sources ADD COLUMN owner_id uuid")

    connection.execute(
        text("""
        WITH unique_owners AS (
            SELECT s.workspace_id,s.id AS source_id,(array_agg(DISTINCT m.user_id))[1] AS owner_id
            FROM public.sources s
            JOIN public.memberships m ON m.workspace_id=s.workspace_id
            WHERE s.access_scope='private' AND s.owner_id IS NULL
            GROUP BY s.workspace_id,s.id
            HAVING count(DISTINCT m.user_id)=1
        )
        UPDATE public.sources s SET owner_id=o.owner_id
        FROM unique_owners o
        WHERE s.workspace_id=o.workspace_id AND s.id=o.source_id
          AND s.access_scope='private' AND s.owner_id IS NULL
        """)
    )

    unresolved = connection.scalar(
        text(
            "SELECT count(*) FROM public.sources WHERE access_scope='private' AND owner_id IS NULL"
        )
    )
    if unresolved:
        raise RuntimeError(
            "Source ownership migration refused: private sources need a unique existing owner"
        )

    op.execute("""
        ALTER TABLE public.sources
            ALTER COLUMN owner_id SET DEFAULT public.cr_actor_id();
        ALTER TABLE public.sources
            ADD CONSTRAINT fk_sources_owner FOREIGN KEY (workspace_id,owner_id)
                REFERENCES public.memberships(workspace_id,user_id);
        ALTER TABLE public.sources
            ADD CONSTRAINT ck_sources_private_owner
                CHECK (access_scope='workspace' OR owner_id IS NOT NULL);
        CREATE INDEX ix_sources_workspace_owner ON public.sources(workspace_id,owner_id);

        CREATE FUNCTION public.cr_immutable_source_owner() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.owner_id IS DISTINCT FROM OLD.owner_id
                   OR NEW.access_scope IS DISTINCT FROM OLD.access_scope THEN
                    RAISE EXCEPTION 'source ownership and visibility are immutable' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END $$;
        CREATE TRIGGER sources_owner_immutable BEFORE UPDATE ON public.sources
            FOR EACH ROW EXECUTE FUNCTION public.cr_immutable_source_owner();

        DROP POLICY sources_workspace ON public.sources;
        DROP POLICY source_versions_workspace ON public.source_versions;
        DROP POLICY chunks_workspace ON public.chunks;

        CREATE POLICY sources_owner_scope ON public.sources FOR ALL TO cr_app
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=cr_workspace_id())
                AND (access_scope='workspace' OR owner_id=cr_actor_id())
            )
            WITH CHECK (
                workspace_id=cr_workspace_id()
                AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=cr_workspace_id())
                AND (access_scope='workspace' OR owner_id=cr_actor_id())
            );

        CREATE POLICY source_versions_owner_scope ON public.source_versions FOR ALL TO cr_app
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.sources s
                    WHERE s.workspace_id=source_versions.workspace_id
                      AND s.id=source_versions.source_id
                )
            )
            WITH CHECK (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.sources s
                    WHERE s.workspace_id=source_versions.workspace_id
                      AND s.id=source_versions.source_id
                )
            );

        CREATE POLICY chunks_owner_scope ON public.chunks FOR ALL TO cr_app
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.source_versions v
                    WHERE v.workspace_id=chunks.workspace_id
                      AND v.id=chunks.source_version_id
                )
            )
            WITH CHECK (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.source_versions v
                    WHERE v.workspace_id=chunks.workspace_id
                      AND v.id=chunks.source_version_id
                )
            );

        DROP POLICY model_executor_source ON public.sources;
        DROP POLICY model_executor_version ON public.source_versions;
        DROP POLICY model_executor_chunk ON public.chunks;
        DROP POLICY model_executor_lock_sources ON public.sources;
        DROP POLICY model_executor_lock_source_versions ON public.source_versions;
        DROP POLICY model_executor_lock_chunks ON public.chunks;
        CREATE POLICY model_executor_source_owner_scope ON public.sources FOR SELECT TO cr_model_ledger_executor
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=cr_workspace_id())
                AND (access_scope='workspace' OR owner_id=cr_actor_id())
            );
        CREATE POLICY model_executor_version_owner_scope ON public.source_versions FOR SELECT TO cr_model_ledger_executor
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.sources s
                    WHERE s.workspace_id=source_versions.workspace_id
                      AND s.id=source_versions.source_id
                )
            );
        CREATE POLICY model_executor_chunk_owner_scope ON public.chunks FOR SELECT TO cr_model_ledger_executor
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.source_versions v
                    WHERE v.workspace_id=chunks.workspace_id
                      AND v.id=chunks.source_version_id
                )
            );
        CREATE POLICY model_executor_lock_sources ON public.sources FOR UPDATE TO cr_model_ledger_executor
            USING (
                workspace_id=cr_workspace_id()
                AND (access_scope='workspace' OR owner_id=cr_actor_id())
            )
            WITH CHECK (
                workspace_id=cr_workspace_id()
                AND (access_scope='workspace' OR owner_id=cr_actor_id())
            );
        CREATE POLICY model_executor_lock_source_versions ON public.source_versions FOR UPDATE TO cr_model_ledger_executor
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.sources s
                    WHERE s.workspace_id=source_versions.workspace_id
                      AND s.id=source_versions.source_id
                )
            )
            WITH CHECK (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.sources s
                    WHERE s.workspace_id=source_versions.workspace_id
                      AND s.id=source_versions.source_id
                )
            );
        CREATE POLICY model_executor_lock_chunks ON public.chunks FOR UPDATE TO cr_model_ledger_executor
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.source_versions v
                    WHERE v.workspace_id=chunks.workspace_id
                      AND v.id=chunks.source_version_id
                )
            )
            WITH CHECK (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.source_versions v
                    WHERE v.workspace_id=chunks.workspace_id
                      AND v.id=chunks.source_version_id
                )
            );

        ALTER POLICY model_publish_source ON public.sources
            USING (workspace_id=cr_workspace_id() AND (access_scope='workspace' OR owner_id=cr_actor_id()));
        ALTER POLICY model_publish_source_lock ON public.sources
            USING (workspace_id=cr_workspace_id() AND (access_scope='workspace' OR owner_id=cr_actor_id()))
            WITH CHECK (workspace_id=cr_workspace_id() AND (access_scope='workspace' OR owner_id=cr_actor_id()));
        ALTER POLICY model_publish_version ON public.source_versions USING (
            workspace_id=cr_workspace_id() AND EXISTS (
                SELECT 1 FROM public.sources s
                WHERE s.workspace_id=source_versions.workspace_id AND s.id=source_versions.source_id
            )
        );
        ALTER POLICY model_publish_version_lock ON public.source_versions USING (
            workspace_id=cr_workspace_id() AND EXISTS (
                SELECT 1 FROM public.sources s
                WHERE s.workspace_id=source_versions.workspace_id AND s.id=source_versions.source_id
            )
        ) WITH CHECK (
            workspace_id=cr_workspace_id() AND EXISTS (
                SELECT 1 FROM public.sources s
                WHERE s.workspace_id=source_versions.workspace_id AND s.id=source_versions.source_id
            )
        );
        ALTER POLICY model_publish_chunk ON public.chunks USING (
            workspace_id=cr_workspace_id() AND EXISTS (
                SELECT 1 FROM public.source_versions v
                WHERE v.workspace_id=chunks.workspace_id AND v.id=chunks.source_version_id
            )
        );
        ALTER POLICY model_publish_chunk_lock ON public.chunks USING (
            workspace_id=cr_workspace_id() AND EXISTS (
                SELECT 1 FROM public.source_versions v
                WHERE v.workspace_id=chunks.workspace_id AND v.id=chunks.source_version_id
            )
        ) WITH CHECK (
            workspace_id=cr_workspace_id() AND EXISTS (
                SELECT 1 FROM public.source_versions v
                WHERE v.workspace_id=chunks.workspace_id AND v.id=chunks.source_version_id
            )
        );

        DROP POLICY chunk_embeddings_workspace ON public.chunk_embeddings;
        CREATE POLICY chunk_embeddings_owner_scope ON public.chunk_embeddings FOR ALL TO cr_app
            USING (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.source_versions v
                    WHERE v.workspace_id=chunk_embeddings.workspace_id
                      AND v.id=chunk_embeddings.source_version_id
                )
            )
            WITH CHECK (
                workspace_id=cr_workspace_id()
                AND EXISTS (
                    SELECT 1 FROM public.source_versions v
                    WHERE v.workspace_id=chunk_embeddings.workspace_id
                      AND v.id=chunk_embeddings.source_version_id
                )
            );

        ALTER TABLE public.sources DROP CONSTRAINT uq_sources_uri;
        CREATE UNIQUE INDEX uq_sources_workspace_uri
            ON public.sources(workspace_id,canonical_uri)
            WHERE access_scope='workspace' AND canonical_uri IS NOT NULL;
        CREATE UNIQUE INDEX uq_sources_private_owner_uri
            ON public.sources(workspace_id,owner_id,canonical_uri)
            WHERE access_scope='private' AND canonical_uri IS NOT NULL;
    """)

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )

    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    consent = consent.replace(down_revision, revision)
    readiness_gate = """IF NOT EXISTS (
            SELECT 1 FROM pg_attribute
            WHERE attrelid='public.sources'::regclass AND attname='owner_id'
              AND NOT attisdropped
        ) OR NOT EXISTS (
            SELECT 1 FROM pg_policy
            WHERE polrelid='public.sources'::regclass
              AND polname='sources_owner_scope'
        ) OR NOT EXISTS (
            SELECT 1 FROM pg_policy
            WHERE polrelid='public.chunk_embeddings'::regclass
              AND polname='chunk_embeddings_owner_scope'
        ) THEN RETURN false; END IF;
        RETURN public.cr_model_resume_ready();"""
    ready_return = "RETURN public.cr_model_resume_ready();"
    if consent.count(ready_return) != 1:
        raise RuntimeError("Unexpected consent readiness body")
    connection.exec_driver_sql(
        consent.replace(ready_return, readiness_gate), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Removing source ownership boundaries requires a reviewed recovery plan")

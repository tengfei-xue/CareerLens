"""Let the dispatcher discover workspaces that have pending work.

OIDC auto-provisioning creates a new workspace per subject, but the dispatcher
only scanned the server-owned target list. A new account could confirm a plan
and then wait forever because no dispatcher context ever saw its outbox.

Expose a read-only, security-definer listing of workspace/actor pairs that
currently have unpublished outbox events or runnable/expired runs. The function
is owned by a dedicated NOLOGIN role with BYPASSRLS and only column-level
SELECT grants; it never returns task content.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0089_dispatch_targets"
down_revision = "0088_reasoning_output_ceiling"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Dispatch target discovery requires the 0088 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Dispatch target discovery requires the intact previous contract")

    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_dispatch_reader') THEN
                CREATE ROLE cr_dispatch_reader NOLOGIN NOINHERIT;
            END IF;
        END $$;
        """
    )
    op.execute(
        "ALTER ROLE cr_dispatch_reader NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
        "NOCREATEROLE NOREPLICATION BYPASSRLS"
    )
    op.execute("GRANT USAGE ON SCHEMA public TO cr_dispatch_reader")
    op.execute(
        "GRANT SELECT (workspace_id,task_id,published_at) "
        "ON public.research_outbox_events TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (workspace_id,id,owner_id) "
        "ON public.research_tasks TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (workspace_id,task_id,status,lease_until) "
        "ON public.research_runs TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (workspace_id,owner_id,status,lease_until) "
        "ON public.job_discovery_runs TO cr_dispatch_reader"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.cr_dispatch_targets(max_targets integer DEFAULT 200)
        RETURNS TABLE(workspace_id uuid,actor_id uuid)
        LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp
        AS $$
        BEGIN
            IF session_user<>'cr_app' THEN
                RAISE EXCEPTION 'dispatch target listing denied' USING ERRCODE='42501';
            END IF;
            RETURN QUERY
            SELECT pending.workspace_id,pending.actor_id
            FROM (
                SELECT o.workspace_id,t.owner_id AS actor_id
                FROM public.research_outbox_events o
                JOIN public.research_tasks t
                  ON t.workspace_id=o.workspace_id AND t.id=o.task_id
                WHERE o.published_at IS NULL
                UNION
                SELECT r.workspace_id,t.owner_id
                FROM public.research_runs r
                JOIN public.research_tasks t
                  ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                WHERE r.status IN ('queued','reconciling')
                   OR (r.status='running' AND r.lease_until<=transaction_timestamp())
                UNION
                SELECT d.workspace_id,d.owner_id
                FROM public.job_discovery_runs d
                WHERE d.status='queued'
                   OR (d.status='running' AND d.lease_until<=transaction_timestamp())
            ) pending
            ORDER BY pending.workspace_id,pending.actor_id
            LIMIT greatest(1,least(coalesce(max_targets,200),1000));
        END $$;
        """
    )
    op.execute("ALTER FUNCTION public.cr_dispatch_targets(integer) OWNER TO cr_dispatch_reader")
    op.execute("REVOKE ALL ON FUNCTION public.cr_dispatch_targets(integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.cr_dispatch_targets(integer) TO cr_app")

    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        connection.exec_driver_sql(
            consent_ready.replace(down_revision, revision),
            execution_options={"no_parameters": True},
        )
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Dispatch target discovery requires an explicit reviewed recovery plan")

"""Discover all dispatcher work without configured account identities."""

import re

from alembic import op
from sqlalchemy import text

revision = "0111_dispatcher_work_discovery"
down_revision = "0110_remove_oidc_identity"
branch_labels = None
depends_on = None


def _advance_model_readiness(connection) -> None:
    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        consent_ready = consent_ready.replace(down_revision, revision)
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(consent_ready, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match.group(1), execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def upgrade():
    op.execute(
        "GRANT SELECT (workspace_id,owner_id,learning_auto_enabled) "
        "ON public.user_preferences TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (workspace_id,owner_id,next_due_at) "
        "ON public.learning_refreshes TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (workspace_id,id,run_id,status) "
        "ON public.tool_operations TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (workspace_id,operation_id,attempt_no,network_deadline) "
        "ON public.tool_attempts TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (workspace_id,id,owner_id,status) "
        "ON public.research_tasks TO cr_dispatch_reader"
    )
    op.execute(
        "GRANT SELECT (id) ON public.research_runs TO cr_dispatch_reader"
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
                UNION
                SELECT t.workspace_id,t.owner_id
                FROM public.tool_operations o
                JOIN public.tool_attempts a
                  ON a.workspace_id=o.workspace_id
                 AND a.operation_id=o.id
                 AND a.attempt_no=1
                JOIN public.research_runs r
                  ON r.workspace_id=o.workspace_id
                 AND r.id=o.run_id
                JOIN public.research_tasks t
                  ON t.workspace_id=r.workspace_id
                 AND t.id=r.task_id
                WHERE o.status='STARTED'
                  AND r.status IN ('failed','cancelled','paused')
                  AND t.status IN ('failed','cancelled','paused')
                  AND a.network_deadline<=clock_timestamp()
                UNION
                SELECT p.workspace_id,p.owner_id
                FROM public.user_preferences p
                LEFT JOIN public.learning_refreshes l
                  ON l.workspace_id=p.workspace_id
                 AND l.owner_id=p.owner_id
                WHERE p.learning_auto_enabled
                  AND (l.next_due_at IS NULL OR l.next_due_at<=transaction_timestamp())
            ) pending
            ORDER BY pending.workspace_id,pending.actor_id
            LIMIT greatest(1,least(coalesce(max_targets,200),1000));
        END $$;
        """
    )
    _advance_model_readiness(op.get_bind())


def downgrade():
    raise RuntimeError(
        "Removing dispatcher work discovery requires an explicit reviewed recovery plan"
    )

"""Discover terminal runs whose initial Outbox message can be retired."""

import re

from alembic import op
from sqlalchemy import text

revision = "0115_dispatcher_orphaned_targets"
down_revision = "0114_dispatcher_bounded_pages"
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
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current != down_revision:
        raise RuntimeError("Orphaned dispatcher targets require the 0114 revision")

    connection.exec_driver_sql(
        """
        GRANT SELECT (id,event_type,delivery_no,resume_no)
            ON public.research_outbox_events TO cr_dispatch_reader;
        GRANT SELECT (workspace_id,run_id)
            ON public.research_reports TO cr_dispatch_reader;

        CREATE OR REPLACE VIEW public.cr_dispatch_pending_targets AS
            SELECT o.workspace_id,t.owner_id AS actor_id
            FROM public.research_outbox_events o
            JOIN public.research_tasks t
              ON t.workspace_id=o.workspace_id AND t.id=o.task_id
            WHERE o.published_at IS NULL
              AND o.next_attempt_at<=transaction_timestamp()
              AND (o.claim_until IS NULL OR o.claim_until<transaction_timestamp())
              AND t.status IN ('queued','running','retry_wait')
              AND NOT t.pause_requested AND NOT t.cancel_requested
            UNION
            SELECT r.workspace_id,t.owner_id
            FROM public.research_runs r
            JOIN public.research_tasks t
              ON t.workspace_id=r.workspace_id AND t.id=r.task_id
            WHERE r.status='reconciling'
               OR (r.status='queued' AND EXISTS (
                    SELECT 1
                    FROM public.research_outbox_events published
                    WHERE published.workspace_id=r.workspace_id
                      AND published.run_id=r.id
                      AND published.published_at IS NOT NULL
               ))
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
              ON r.workspace_id=o.workspace_id AND r.id=o.run_id
            JOIN public.research_tasks t
              ON t.workspace_id=r.workspace_id AND t.id=r.task_id
            WHERE o.status='STARTED'
              AND r.status IN ('failed','cancelled','paused')
              AND t.status IN ('failed','cancelled','paused')
              AND a.network_deadline<=clock_timestamp()
            UNION
            SELECT p.workspace_id,p.owner_id
            FROM public.user_preferences p
            LEFT JOIN public.learning_refreshes l
              ON l.workspace_id=p.workspace_id AND l.owner_id=p.owner_id
            WHERE p.learning_auto_enabled
              AND (l.next_due_at IS NULL OR l.next_due_at<=transaction_timestamp())
            UNION
            SELECT o.workspace_id,t.owner_id
            FROM public.research_outbox_events o
            JOIN public.research_tasks t
              ON t.workspace_id=o.workspace_id AND t.id=o.task_id
            JOIN public.research_runs r
              ON r.workspace_id=o.workspace_id AND r.id=o.run_id
            WHERE o.event_type='research.run'
              AND o.delivery_no=0 AND o.resume_no=0
              AND o.published_at IS NULL
              AND (o.claim_until IS NULL OR o.claim_until<transaction_timestamp())
              AND t.status IN ('failed','cancelled')
              AND r.status IN ('failed','cancelled')
              AND NOT EXISTS (
                  SELECT 1 FROM public.research_reports report
                  WHERE report.workspace_id=o.workspace_id
                    AND report.run_id=o.run_id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM public.research_outbox_events newer
                  WHERE newer.workspace_id=o.workspace_id
                    AND newer.run_id=o.run_id
                    AND newer.id<>o.id
                    AND (newer.delivery_no>0 OR newer.resume_no>0)
              );
        ALTER VIEW public.cr_dispatch_pending_targets OWNER TO cr_dispatch_reader;
        REVOKE ALL ON public.cr_dispatch_pending_targets FROM PUBLIC;
        """,
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Orphaned dispatcher target removal requires an explicit recovery plan")

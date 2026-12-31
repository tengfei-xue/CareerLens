"""Persist dispatcher discovery cursors and expose only currently actionable work."""

import re

from alembic import op
from sqlalchemy import text

revision = "0113_dispatcher_fair_cursor"
down_revision = "0112_local_auth_recovery_keys"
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
        raise RuntimeError("Dispatcher fairness migration requires the 0112 revision")

    connection.exec_driver_sql(
        """
        GRANT SELECT (
            workspace_id,task_id,run_id,published_at,next_attempt_at,claim_until
        ) ON public.research_outbox_events TO cr_dispatch_reader;
        GRANT SELECT (
            workspace_id,id,owner_id,status,pause_requested,cancel_requested
        ) ON public.research_tasks TO cr_dispatch_reader;

        CREATE TABLE public.dispatcher_work_cursor (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            workspace_id uuid,
            actor_id uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK ((workspace_id IS NULL)=(actor_id IS NULL))
        );
        INSERT INTO public.dispatcher_work_cursor(singleton) VALUES(true);
        ALTER TABLE public.dispatcher_work_cursor ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.dispatcher_work_cursor FORCE ROW LEVEL SECURITY;
        CREATE POLICY dispatcher_work_cursor_reader
            ON public.dispatcher_work_cursor FOR ALL TO cr_dispatch_reader
            USING (true) WITH CHECK (true);
        REVOKE ALL ON public.dispatcher_work_cursor FROM PUBLIC;
        GRANT SELECT,UPDATE ON public.dispatcher_work_cursor TO cr_dispatch_reader;

        CREATE VIEW public.cr_dispatch_pending_targets AS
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
              AND (l.next_due_at IS NULL OR l.next_due_at<=transaction_timestamp());
        ALTER VIEW public.cr_dispatch_pending_targets OWNER TO cr_dispatch_reader;
        REVOKE ALL ON public.cr_dispatch_pending_targets FROM PUBLIC;

        CREATE FUNCTION public.cr_dispatch_targets_next(max_targets integer DEFAULT 200)
        RETURNS TABLE(workspace_id uuid,actor_id uuid)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp
        SET lock_timeout='2s' SET statement_timeout='3s' AS $function$
        DECLARE
            target_cap integer:=greatest(1,least(coalesce(max_targets,200),1000));
            cursor_workspace uuid;
            cursor_actor uuid;
            last_workspace uuid;
            last_actor uuid;
            emitted integer:=0;
            target record;
        BEGIN
            IF session_user<>'cr_app' THEN
                RAISE EXCEPTION 'dispatch target listing denied' USING ERRCODE='42501';
            END IF;
            PERFORM pg_advisory_xact_lock(
                hashtextextended('cr-dispatch-target-cursor',0)
            );
            SELECT c.workspace_id,c.actor_id
              INTO cursor_workspace,cursor_actor
              FROM public.dispatcher_work_cursor c
              WHERE c.singleton
              FOR UPDATE;

            FOR target IN
                SELECT p.workspace_id,p.actor_id
                FROM public.cr_dispatch_pending_targets p
                WHERE cursor_workspace IS NULL
                   OR (p.workspace_id,p.actor_id)>(cursor_workspace,cursor_actor)
                ORDER BY p.workspace_id,p.actor_id
            LOOP
                workspace_id:=target.workspace_id;
                actor_id:=target.actor_id;
                last_workspace:=target.workspace_id;
                last_actor:=target.actor_id;
                emitted:=emitted+1;
                RETURN NEXT;
                EXIT WHEN emitted>=target_cap;
            END LOOP;

            IF emitted<target_cap AND cursor_workspace IS NOT NULL THEN
                FOR target IN
                    SELECT p.workspace_id,p.actor_id
                    FROM public.cr_dispatch_pending_targets p
                    WHERE (p.workspace_id,p.actor_id)<=(cursor_workspace,cursor_actor)
                    ORDER BY p.workspace_id,p.actor_id
                LOOP
                    workspace_id:=target.workspace_id;
                    actor_id:=target.actor_id;
                    last_workspace:=target.workspace_id;
                    last_actor:=target.actor_id;
                    emitted:=emitted+1;
                    RETURN NEXT;
                    EXIT WHEN emitted>=target_cap;
                END LOOP;
            END IF;

            IF emitted>0 THEN
                UPDATE public.dispatcher_work_cursor
                   SET workspace_id=last_workspace,actor_id=last_actor,updated_at=now()
                 WHERE singleton;
            END IF;
        END $function$;
        ALTER FUNCTION public.cr_dispatch_targets_next(integer)
            OWNER TO cr_dispatch_reader;
        REVOKE ALL ON FUNCTION public.cr_dispatch_targets_next(integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_dispatch_targets_next(integer) TO cr_app;

        CREATE OR REPLACE FUNCTION public.cr_dispatch_targets(max_targets integer DEFAULT 200)
        RETURNS TABLE(workspace_id uuid,actor_id uuid)
        LANGUAGE sql VOLATILE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp
        AS $function$
            SELECT workspace_id,actor_id
            FROM public.cr_dispatch_targets_next(max_targets);
        $function$;
        ALTER FUNCTION public.cr_dispatch_targets(integer) OWNER TO cr_dispatch_reader;
        REVOKE ALL ON FUNCTION public.cr_dispatch_targets(integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_dispatch_targets(integer) TO cr_app;
        """,
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Dispatcher cursor removal requires an explicit recovery plan")

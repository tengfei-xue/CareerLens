"""Bound each dispatcher cursor page before sorting pending targets."""

import re

from alembic import op
from sqlalchemy import text

revision = "0114_dispatcher_bounded_pages"
down_revision = "0113_dispatcher_fair_cursor"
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
        raise RuntimeError("Bounded dispatcher pages require the 0113 revision")

    connection.exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION public.cr_dispatch_targets_next(max_targets integer DEFAULT 200)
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
                LIMIT target_cap
            LOOP
                workspace_id:=target.workspace_id;
                actor_id:=target.actor_id;
                last_workspace:=target.workspace_id;
                last_actor:=target.actor_id;
                emitted:=emitted+1;
                RETURN NEXT;
            END LOOP;

            IF emitted<target_cap AND cursor_workspace IS NOT NULL THEN
                FOR target IN
                    SELECT p.workspace_id,p.actor_id
                    FROM public.cr_dispatch_pending_targets p
                    WHERE (p.workspace_id,p.actor_id)<=(cursor_workspace,cursor_actor)
                    ORDER BY p.workspace_id,p.actor_id
                    LIMIT greatest(1,target_cap-emitted)
                LOOP
                    workspace_id:=target.workspace_id;
                    actor_id:=target.actor_id;
                    last_workspace:=target.workspace_id;
                    last_actor:=target.actor_id;
                    emitted:=emitted+1;
                    RETURN NEXT;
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
        """,
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Bounded dispatcher page removal requires an explicit recovery plan")

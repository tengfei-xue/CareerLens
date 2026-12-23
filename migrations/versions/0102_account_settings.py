"""Account profile, privacy-safe history clearing, and full account deletion."""

import re

from alembic import op
from sqlalchemy import text

revision = "0102_account_settings"
down_revision = "0101_preparation_preferences"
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
    if current not in {down_revision, revision}:
        raise RuntimeError("Account settings require the 0101 revision")

    connection.exec_driver_sql(
        """
        CREATE TABLE public.user_account_settings (
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            display_name text,
            avatar_bytes bytea,
            avatar_content_type varchar(32),
            avatar_sha256 varchar(64),
            email text,
            pending_email text,
            email_code_sha256 varchar(64),
            email_code_expires_at timestamptz,
            revision integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(workspace_id,owner_id),
            CONSTRAINT fk_user_account_settings_owner
                FOREIGN KEY(workspace_id,owner_id)
                REFERENCES public.memberships(workspace_id,user_id),
            CONSTRAINT ck_user_account_settings_display_name
                CHECK (display_name IS NULL OR length(display_name) BETWEEN 1 AND 80),
            CONSTRAINT ck_user_account_settings_avatar
                CHECK (
                    (avatar_bytes IS NULL AND avatar_content_type IS NULL AND avatar_sha256 IS NULL)
                    OR (
                        octet_length(avatar_bytes) BETWEEN 1 AND 2097152
                        AND avatar_content_type IN ('image/jpeg','image/png','image/webp')
                        AND avatar_sha256 ~ '^[0-9a-f]{64}$'
                    )
                ),
            CONSTRAINT ck_user_account_settings_email
                CHECK (
                    (email IS NULL OR length(email) BETWEEN 3 AND 254)
                    AND (pending_email IS NULL OR length(pending_email) BETWEEN 3 AND 254)
                    AND (
                        (pending_email IS NULL AND email_code_sha256 IS NULL
                            AND email_code_expires_at IS NULL)
                        OR (
                            pending_email IS NOT NULL
                            AND email_code_sha256 ~ '^[0-9a-f]{64}$'
                            AND email_code_expires_at IS NOT NULL
                        )
                    )
                ),
            CONSTRAINT ck_user_account_settings_revision
                CHECK (revision BETWEEN 1 AND 1000000000)
        );
        ALTER TABLE public.user_account_settings ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.user_account_settings FORCE ROW LEVEL SECURITY;
        CREATE POLICY account_settings_owner ON public.user_account_settings TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY account_settings_erasure_read ON public.user_account_settings
            FOR SELECT TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY account_settings_erasure ON public.user_account_settings
            FOR DELETE TO cr_personal_data_executor
            USING (
                workspace_id=public.cr_workspace_id()
                AND owner_id=public.cr_actor_id()
                AND public.cr_personal_deletion_authorized()
            );
        GRANT SELECT,INSERT,UPDATE,DELETE ON public.user_account_settings TO cr_app;
        GRANT SELECT,DELETE ON public.user_account_settings TO cr_personal_data_executor;
        REVOKE ALL ON public.user_account_settings FROM PUBLIC;
        CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.user_account_settings FOR EACH STATEMENT
            EXECUTE FUNCTION public.cr_personal_data_write_guard();

        -- The account-deletion routine runs as the personal-data executor. These
        -- policies expose only the current actor's own identity rows, including
        -- memberships in other workspaces that must also be erased.
        GRANT UPDATE(status) ON public.users TO cr_personal_data_executor;
        GRANT UPDATE(status) ON public.memberships TO cr_personal_data_executor;
        CREATE POLICY account_delete_memberships ON public.memberships
            FOR SELECT TO cr_personal_data_executor
            USING (user_id=public.cr_actor_id() AND status='active');
        CREATE POLICY account_delete_membership_update ON public.memberships
            FOR UPDATE TO cr_personal_data_executor
            USING (user_id=public.cr_actor_id())
            WITH CHECK (user_id=public.cr_actor_id() AND status='revoked');
        CREATE POLICY account_delete_user_update ON public.users
            FOR UPDATE TO cr_personal_data_executor
            USING (id=public.cr_actor_id())
            WITH CHECK (id=public.cr_actor_id() AND status='deleted');

        CREATE FUNCTION public.cr_clear_research_history() RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on
        SET lock_timeout='2s' SET statement_timeout='12s' AS $function$
        DECLARE
            w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id();
            request_key uuid:=gen_random_uuid(); cutoff timestamptz;
            tasks uuid[]; runs uuid[]; operations uuid[]; reports uuid[]; seals uuid[];
            task_count integer; report_count integer; draft_count integer; schedule_count integer;
        BEGIN
            IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL
               OR NOT EXISTS (
                   SELECT 1 FROM public.memberships
                   WHERE workspace_id=w AND user_id=actor AND status='active'
               ) THEN
                RAISE EXCEPTION 'account history access denied' USING ERRCODE='42501';
            END IF;
            INSERT INTO public.personal_data_fences(workspace_id,owner_id)
                VALUES(w,actor) ON CONFLICT DO NOTHING;
            SELECT last_erased_at INTO cutoff FROM public.personal_data_fences
                WHERE workspace_id=w AND owner_id=actor FOR UPDATE;
            SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO tasks
                FROM public.research_tasks WHERE workspace_id=w AND owner_id=actor;
            SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO runs
                FROM public.research_runs WHERE workspace_id=w AND task_id=ANY(tasks);
            SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO operations
                FROM public.tool_operations WHERE workspace_id=w AND task_id=ANY(tasks);
            SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO reports
                FROM public.research_reports WHERE workspace_id=w AND task_id=ANY(tasks);
            SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO seals
                FROM public.model_run_evidence_seals WHERE workspace_id=w AND task_id=ANY(tasks);
            IF EXISTS (SELECT 1 FROM public.research_tasks WHERE workspace_id=w AND id=ANY(tasks)
                AND status NOT IN ('succeeded','partial','failed','cancelled')) THEN
                RAISE EXCEPTION 'tasks_must_stop' USING ERRCODE='P0409';
            END IF;
            IF EXISTS (SELECT 1 FROM public.tool_attempts
                WHERE workspace_id=w AND operation_id=ANY(operations) AND status='STARTED') THEN
                RAISE EXCEPTION 'model_request_in_flight' USING ERRCODE='P0409';
            END IF;
            IF EXISTS (SELECT 1 FROM public.usage_ledger
                WHERE workspace_id=w AND operation_id=ANY(operations)
                  AND (cost_status<>'RECONCILED' OR held_cost_micro<>0)) THEN
                RAISE EXCEPTION 'model_usage_requires_reconciliation' USING ERRCODE='P0409';
            END IF;
            IF EXISTS (SELECT 1 FROM public.research_runs
                WHERE workspace_id=w AND id=ANY(runs) AND lease_until>clock_timestamp())
               OR EXISTS (SELECT 1 FROM public.research_outbox_events
                WHERE workspace_id=w AND task_id=ANY(tasks)
                  AND claim_until>clock_timestamp()) THEN
                RAISE EXCEPTION 'background_work_must_finish' USING ERRCODE='P0409';
            END IF;
            SELECT count(*) INTO task_count FROM public.research_tasks
                WHERE workspace_id=w AND owner_id=actor;
            SELECT count(*) INTO report_count FROM public.research_reports
                WHERE workspace_id=w AND id=ANY(reports);
            SELECT count(*) INTO draft_count FROM public.interview_preparation_plans
                WHERE workspace_id=w AND owner_id=actor;
            SELECT count(*) INTO schedule_count FROM public.preparation_schedules
                WHERE workspace_id=w AND owner_id=actor;
            INSERT INTO public.personal_deletion_receipts(
                workspace_id,owner_id,request_id,state
            ) VALUES(w,actor,request_key,'started');

            DELETE FROM public.model_report_publications
                WHERE workspace_id=w AND task_id=ANY(tasks);
            DELETE FROM public.research_citations WHERE workspace_id=w AND report_id=ANY(reports);
            DELETE FROM public.research_claims WHERE workspace_id=w AND report_id=ANY(reports);
            DELETE FROM public.research_reports WHERE workspace_id=w AND id=ANY(reports);
            DELETE FROM public.model_run_evidence_seal_items
                WHERE workspace_id=w AND seal_id=ANY(seals);
            DELETE FROM public.model_run_evidence_seals WHERE workspace_id=w AND id=ANY(seals);
            DELETE FROM public.tool_operation_evidence
                WHERE workspace_id=w AND operation_id=ANY(operations);
            DELETE FROM public.tool_attempts WHERE workspace_id=w AND operation_id=ANY(operations);
            DELETE FROM public.usage_ledger WHERE workspace_id=w AND operation_id=ANY(operations);
            DELETE FROM public.approvals WHERE workspace_id=w AND operation_id=ANY(operations);
            DELETE FROM public.tool_operations WHERE workspace_id=w AND id=ANY(operations);
            DELETE FROM public.model_run_consents WHERE workspace_id=w AND task_id=ANY(tasks);
            DELETE FROM public.model_run_budgets WHERE workspace_id=w AND task_id=ANY(tasks);
            DELETE FROM public.research_outbox_events WHERE workspace_id=w AND task_id=ANY(tasks);
            DELETE FROM public.research_task_events WHERE workspace_id=w AND task_id=ANY(tasks);
            DELETE FROM public.task_user_questions WHERE workspace_id=w AND owner_id=actor;
            DELETE FROM public.checkpoint_writes
                WHERE workspace_id=w AND thread_id IN (SELECT unnest(runs)::text);
            DELETE FROM public.checkpoint_blobs
                WHERE workspace_id=w AND thread_id IN (SELECT unnest(runs)::text);
            DELETE FROM public.checkpoints
                WHERE workspace_id=w AND thread_id IN (SELECT unnest(runs)::text);
            DELETE FROM public.research_runs WHERE workspace_id=w AND id=ANY(runs);
            DELETE FROM public.research_tasks WHERE workspace_id=w AND id=ANY(tasks);
            DELETE FROM public.interview_preparation_plans
                WHERE workspace_id=w AND owner_id=actor;
            DELETE FROM public.preparation_schedules WHERE workspace_id=w AND owner_id=actor;
            cutoff:=clock_timestamp();
            UPDATE public.personal_data_fences SET last_erased_at=cutoff
                WHERE workspace_id=w AND owner_id=actor;
            UPDATE public.personal_deletion_receipts SET state='completed',completed_at=cutoff
                WHERE workspace_id=w AND owner_id=actor AND request_id=request_key;
            RETURN jsonb_build_object(
                'state','completed','tasks',task_count,'reports',report_count,
                'preparation_drafts',draft_count,'schedules',schedule_count
            );
        END
        $function$;
        ALTER FUNCTION public.cr_clear_research_history() OWNER TO cr_personal_data_executor;
        REVOKE ALL ON FUNCTION public.cr_clear_research_history() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_clear_research_history() TO cr_app;

        CREATE FUNCTION public.cr_delete_account() RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on
        SET lock_timeout='2s' SET statement_timeout='60s' AS $function$
        DECLARE
            actor uuid:=public.cr_actor_id(); current_workspace uuid:=public.cr_workspace_id();
            membership record; erased integer:=0;
        BEGIN
            IF session_user<>'cr_app' OR actor IS NULL OR current_workspace IS NULL
               OR NOT EXISTS (
                   SELECT 1 FROM public.memberships
                   WHERE workspace_id=current_workspace AND user_id=actor AND status='active'
               ) THEN
                RAISE EXCEPTION 'account deletion access denied' USING ERRCODE='42501';
            END IF;
            FOR membership IN
                SELECT workspace_id FROM public.memberships
                WHERE user_id=actor AND status='active' ORDER BY workspace_id
            LOOP
                PERFORM set_config('cr.workspace_id',membership.workspace_id::text,true);
                PERFORM public.cr_erase_personal_data(gen_random_uuid());
                erased:=erased+1;
            END LOOP;
            PERFORM set_config('cr.workspace_id',current_workspace::text,true);
            UPDATE public.users SET status='deleted' WHERE id=actor AND status='active';
            UPDATE public.memberships SET status='revoked'
                WHERE user_id=actor AND status='active';
            RETURN jsonb_build_object('state','deleted','workspaces_erased',erased);
        END
        $function$;
        ALTER FUNCTION public.cr_delete_account() OWNER TO cr_personal_data_executor;
        REVOKE ALL ON FUNCTION public.cr_delete_account() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_delete_account() TO cr_app;
        """,
        execution_options={"no_parameters": True},
    )

    erasure = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    match = re.search(r"FOREACH tab IN ARRAY ARRAY\[(.*?)\] LOOP", erasure, re.DOTALL)
    if match is None or "user_account_settings" in match.group(1):
        raise RuntimeError("Unexpected personal erasure table list")
    marker = "'saved_resources','user_model_credentials','user_model_provider_settings'"
    if erasure.count(marker) != 1:
        raise RuntimeError("Unexpected personal erasure ordering contract")
    connection.exec_driver_sql(
        erasure.replace(
            marker,
            "'saved_resources','user_model_credentials','user_model_provider_settings',"
            "'user_account_settings'",
        ),
        execution_options={"no_parameters": True},
    )
    personal_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_personal_data_ready()'::regprocedure)")
    )
    previous_count = "AND (SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=4"
    current_count = "AND (SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=6"
    if personal_ready.count(previous_count) != 1:
        raise RuntimeError("Unexpected personal data readiness function count")
    connection.exec_driver_sql(
        personal_ready.replace(previous_count, current_count),
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Account settings require an explicit reviewed recovery plan")

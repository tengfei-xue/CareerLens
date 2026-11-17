-- Only the private executor can create a same-transaction authorization.
CREATE POLICY personal_deletion_executor ON public.personal_deletion_receipts
    TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT,INSERT ON personal_deletion_receipts TO cr_personal_data_executor;
GRANT UPDATE(state,completed_at) ON personal_deletion_receipts TO cr_personal_data_executor;
GRANT EXECUTE ON FUNCTION cr_personal_deletion_authorized() TO cr_personal_data_executor;
GRANT EXECUTE ON FUNCTION cr_personal_deletion_authorized() TO cr_app;
GRANT EXECUTE ON FUNCTION cr_personal_deletion_authorized() TO PUBLIC;
DO $guard_owners$
DECLARE role_name text;
BEGIN
    FOR role_name IN
        SELECT DISTINCT owner_role.rolname
        FROM pg_proc guard_proc
        JOIN pg_roles owner_role ON owner_role.oid=guard_proc.proowner
        WHERE guard_proc.oid IN (
            'public.cr_model_r1a_guard()'::regprocedure,
            'public.cr_model_history_guard()'::regprocedure,
            'public.cr_model_consent_immutable()'::regprocedure,
            'public.cr_model_decision_event_guard()'::regprocedure,
            'public.cr_model_outbox_guard()'::regprocedure,
            'public.cr_research_immutable()'::regprocedure,
            'public.cr_model_report_publication_immutable()'::regprocedure,
            'public.cr_guard_research_checkpoint_delete()'::regprocedure,
            'public.cr_research_outbox_delivery_guard()'::regprocedure
        )
    LOOP
        EXECUTE format('GRANT EXECUTE ON FUNCTION public.cr_personal_deletion_authorized() TO %I',role_name);
    END LOOP;
END $guard_owners$;
CREATE OR REPLACE FUNCTION public.cr_personal_deletion_authorized() RETURNS boolean
LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,public AS $$
SELECT session_user='cr_app' AND current_user='cr_personal_data_executor'
   AND EXISTS (SELECT 1 FROM public.personal_deletion_receipts r
       WHERE r.workspace_id=public.cr_workspace_id() AND r.owner_id=public.cr_actor_id()
         AND r.state='started' AND r.authorization_xid=pg_current_xact_id()::text)
$$;

-- Read across this workspace to detect shared/cross-owner accounting references.
-- DELETE policies below are separate and always scoped to the current actor.
DO $policies$
DECLARE tab text; predicate text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['profile_versions','role_versions','interview_preparation_plans',
        'saved_resources','user_preferences','preparation_schedules','research_tasks','research_runs',
        'research_task_events','research_outbox_events','research_reports','research_claims',
        'research_citations','checkpoints','checkpoint_blobs','checkpoint_writes',
        'model_budget_accounts','model_run_budgets','tool_operations','tool_operation_evidence',
        'tool_attempts','approvals','usage_ledger','model_run_consents','model_run_evidence_seals',
        'model_run_evidence_seal_items','model_report_publications'] LOOP
        EXECUTE format('GRANT SELECT,DELETE ON public.%I TO cr_personal_data_executor',tab);
        EXECUTE format('CREATE POLICY personal_erasure_read ON public.%I FOR SELECT
            TO cr_personal_data_executor USING (workspace_id=cr_workspace_id())',tab);
        IF tab IN ('profile_versions','role_versions','interview_preparation_plans',
            'saved_resources','user_preferences','preparation_schedules','research_tasks') THEN
            predicate:='owner_id=cr_actor_id()';
        ELSIF tab='model_budget_accounts' THEN
            predicate:='owner_actor_id=cr_actor_id()';
        ELSIF tab IN ('checkpoints','checkpoint_blobs','checkpoint_writes') THEN
            predicate:='thread_id IN (SELECT r.id::text FROM public.research_runs r
                JOIN public.research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                WHERE t.workspace_id=cr_workspace_id() AND t.owner_id=cr_actor_id())';
        ELSIF tab IN ('research_claims','research_citations') THEN
            predicate:='report_id IN (SELECT r.id FROM public.research_reports r
                JOIN public.research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                WHERE t.workspace_id=cr_workspace_id() AND t.owner_id=cr_actor_id())';
        ELSIF tab='model_run_evidence_seal_items' THEN
            predicate:='seal_id IN (SELECT s.id FROM public.model_run_evidence_seals s
                JOIN public.research_tasks t ON t.workspace_id=s.workspace_id AND t.id=s.task_id
                WHERE t.workspace_id=cr_workspace_id() AND t.owner_id=cr_actor_id())';
        ELSIF tab IN ('tool_operation_evidence','tool_attempts','approvals','usage_ledger') THEN
            predicate:='operation_id IN (SELECT o.id FROM public.tool_operations o
                JOIN public.research_tasks t ON t.workspace_id=o.workspace_id AND t.id=o.task_id
                WHERE t.workspace_id=cr_workspace_id() AND t.owner_id=cr_actor_id())';
        ELSE
            predicate:='task_id IN (SELECT t.id FROM public.research_tasks t
                WHERE t.workspace_id=cr_workspace_id() AND t.owner_id=cr_actor_id())';
        END IF;
        EXECUTE format('CREATE POLICY personal_erasure_delete ON public.%I FOR DELETE
            TO cr_personal_data_executor USING (workspace_id=cr_workspace_id()
            AND public.cr_personal_deletion_authorized() AND (%s))',tab,predicate);
    END LOOP;
END $policies$;

CREATE FUNCTION public.cr_erase_personal_data(request_key uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on
SET lock_timeout='2s' SET statement_timeout='10s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id();
    receipt public.personal_deletion_receipts%ROWTYPE; cutoff timestamptz;
    tasks uuid[]; runs uuid[]; operations uuid[]; reports uuid[]; seals uuid[];
    accounts uuid[]; tab text;
BEGIN
    IF session_user<>'cr_app' OR request_key IS NULL OR w IS NULL OR actor IS NULL
       OR NOT EXISTS (SELECT 1 FROM public.workspaces WHERE id=w) THEN
        RAISE EXCEPTION 'personal deletion access denied' USING ERRCODE='42501';
    END IF;
    INSERT INTO public.personal_data_fences(workspace_id,owner_id) VALUES(w,actor)
        ON CONFLICT DO NOTHING;
    -- No shared lock has been acquired by the dedicated application entrypoint.
    SELECT last_erased_at INTO cutoff FROM public.personal_data_fences
        WHERE workspace_id=w AND owner_id=actor FOR UPDATE;
    SELECT * INTO receipt FROM public.personal_deletion_receipts
        WHERE workspace_id=w AND owner_id=actor AND request_id=request_key;
    IF FOUND THEN
        IF receipt.state<>'completed' THEN
            RAISE EXCEPTION 'personal deletion request incomplete' USING ERRCODE='55000';
        END IF;
        RETURN jsonb_build_object('request_id',receipt.request_id,'state',receipt.state,
            'requested_at',receipt.requested_at,'completed_at',receipt.completed_at);
    END IF;
    IF cutoff>=transaction_timestamp() THEN
        RAISE EXCEPTION 'personal data transaction is stale' USING ERRCODE='40001';
    END IF;
    SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO tasks FROM public.research_tasks
        WHERE workspace_id=w AND owner_id=actor;
    SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO runs FROM public.research_runs
        WHERE workspace_id=w AND task_id=ANY(tasks);
    SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO operations FROM public.tool_operations
        WHERE workspace_id=w AND task_id=ANY(tasks);
    SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO reports FROM public.research_reports
        WHERE workspace_id=w AND task_id=ANY(tasks);
    SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO seals FROM public.model_run_evidence_seals
        WHERE workspace_id=w AND task_id=ANY(tasks);
    SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO accounts FROM public.model_budget_accounts
        WHERE workspace_id=w AND owner_actor_id=actor;
    IF EXISTS (SELECT 1 FROM public.research_tasks WHERE workspace_id=w AND id=ANY(tasks)
        AND status NOT IN ('succeeded','partial','failed','cancelled')) THEN
        RAISE EXCEPTION 'tasks_must_stop' USING ERRCODE='P0409';
    END IF;
    IF EXISTS (SELECT 1 FROM public.tool_attempts WHERE workspace_id=w AND operation_id=ANY(operations)
        AND status='STARTED') THEN
        RAISE EXCEPTION 'model_request_in_flight' USING ERRCODE='P0409';
    END IF;
    IF EXISTS (SELECT 1 FROM public.usage_ledger WHERE workspace_id=w AND operation_id=ANY(operations)
        AND (cost_status<>'RECONCILED' OR held_cost_micro<>0)) THEN
        RAISE EXCEPTION 'model_usage_requires_reconciliation' USING ERRCODE='P0409';
    END IF;
    IF EXISTS (SELECT 1 FROM public.profile_versions WHERE workspace_id=w AND owner_id=actor
        AND source_version_id IS NOT NULL) THEN
        RAISE EXCEPTION 'linked_sources_require_ownership_review' USING ERRCODE='P0409';
    END IF;
    IF EXISTS (SELECT 1 FROM public.research_runs WHERE workspace_id=w AND id=ANY(runs)
        AND lease_until>clock_timestamp()) OR EXISTS (SELECT 1 FROM public.research_outbox_events
        WHERE workspace_id=w AND task_id=ANY(tasks) AND claim_until>clock_timestamp()) THEN
        RAISE EXCEPTION 'background_work_must_finish' USING ERRCODE='P0409';
    END IF;
    -- Fail closed on cross-owner authorization/account references. Never cascade
    -- into another member's ledger, even if maintenance created an inconsistent row.
    IF EXISTS (SELECT 1 FROM public.model_run_budgets WHERE workspace_id=w
        AND ((task_id=ANY(tasks) AND (account_id<>ALL(accounts) OR authorized_by<>actor))
          OR (account_id=ANY(accounts) AND task_id<>ALL(tasks))))
       OR EXISTS (SELECT 1 FROM public.tool_operations WHERE workspace_id=w
        AND ((task_id=ANY(tasks) AND account_id<>ALL(accounts))
          OR (account_id=ANY(accounts) AND task_id<>ALL(tasks))))
       OR EXISTS (SELECT 1 FROM public.usage_ledger WHERE workspace_id=w AND account_id=ANY(accounts)
            AND operation_id<>ALL(operations))
       OR EXISTS (SELECT 1 FROM public.model_budget_accounts WHERE workspace_id=w
            AND id=ANY(accounts) AND authorized_by<>actor)
       OR EXISTS (SELECT 1 FROM public.approvals WHERE workspace_id=w AND operation_id=ANY(operations)
            AND actor_id<>actor)
       OR EXISTS (SELECT 1 FROM public.model_run_consents WHERE workspace_id=w AND task_id=ANY(tasks)
            AND confirmed_by<>actor)
       OR EXISTS (SELECT 1 FROM public.research_outbox_events WHERE workspace_id=w AND task_id=ANY(tasks)
            AND resume_actor_id IS NOT NULL AND resume_actor_id<>actor) THEN
        RAISE EXCEPTION 'linked_records_require_ownership_review' USING ERRCODE='P0409';
    END IF;
    IF to_regclass('cr_memory.facts') IS NOT NULL AND NOT
        has_table_privilege(current_user,'cr_memory.facts','UPDATE') THEN
        RAISE EXCEPTION 'personal deletion memory schema not ready' USING ERRCODE='55000';
    END IF;
    INSERT INTO public.personal_deletion_receipts(workspace_id,owner_id,request_id,state)
        VALUES(w,actor,request_key,'started');
    DELETE FROM public.model_report_publications WHERE workspace_id=w AND task_id=ANY(tasks);
    DELETE FROM public.research_citations WHERE workspace_id=w AND report_id=ANY(reports);
    DELETE FROM public.research_claims WHERE workspace_id=w AND report_id=ANY(reports);
    DELETE FROM public.research_reports WHERE workspace_id=w AND id=ANY(reports);
    DELETE FROM public.model_run_evidence_seal_items WHERE workspace_id=w AND seal_id=ANY(seals);
    DELETE FROM public.model_run_evidence_seals WHERE workspace_id=w AND id=ANY(seals);
    DELETE FROM public.tool_operation_evidence WHERE workspace_id=w AND operation_id=ANY(operations);
    DELETE FROM public.tool_attempts WHERE workspace_id=w AND operation_id=ANY(operations);
    DELETE FROM public.usage_ledger WHERE workspace_id=w AND operation_id=ANY(operations);
    DELETE FROM public.approvals WHERE workspace_id=w AND operation_id=ANY(operations);
    DELETE FROM public.tool_operations WHERE workspace_id=w AND id=ANY(operations);
    DELETE FROM public.model_run_consents WHERE workspace_id=w AND task_id=ANY(tasks);
    DELETE FROM public.model_run_budgets WHERE workspace_id=w AND task_id=ANY(tasks);
    DELETE FROM public.research_outbox_events WHERE workspace_id=w AND task_id=ANY(tasks);
    DELETE FROM public.research_task_events WHERE workspace_id=w AND task_id=ANY(tasks);
    DELETE FROM public.checkpoint_writes WHERE workspace_id=w AND thread_id IN (SELECT unnest(runs)::text);
    DELETE FROM public.checkpoint_blobs WHERE workspace_id=w AND thread_id IN (SELECT unnest(runs)::text);
    DELETE FROM public.checkpoints WHERE workspace_id=w AND thread_id IN (SELECT unnest(runs)::text);
    DELETE FROM public.research_runs WHERE workspace_id=w AND id=ANY(runs);
    DELETE FROM public.research_tasks WHERE workspace_id=w AND id=ANY(tasks);
    DELETE FROM public.model_budget_accounts WHERE workspace_id=w AND id=ANY(accounts);
    FOREACH tab IN ARRAY ARRAY['interview_preparation_plans','role_versions','profile_versions',
        'saved_resources','user_preferences','preparation_schedules'] LOOP
        EXECUTE format('DELETE FROM public.%I WHERE workspace_id=$1 AND owner_id=$2',tab) USING w,actor;
    END LOOP;
    IF to_regclass('cr_memory.facts') IS NOT NULL THEN
        EXECUTE 'UPDATE cr_memory.facts SET statement=NULL,excerpt=NULL,provenance_kind=NULL,
            evidence_status=NULL,confirmed_by=NULL,confirmed_at=NULL,expires_at=NULL,
            status=''deleted'',deleted_at=clock_timestamp(),revision=revision+1
            WHERE workspace_id=$1 AND owner_id=$2 AND status<>''deleted''' USING w,actor;
    END IF;
    cutoff:=clock_timestamp();
    UPDATE public.personal_data_fences SET last_erased_at=cutoff WHERE workspace_id=w AND owner_id=actor;
    UPDATE public.personal_deletion_receipts SET state='completed',completed_at=cutoff
        WHERE workspace_id=w AND owner_id=actor AND request_id=request_key RETURNING * INTO receipt;
    RETURN jsonb_build_object('request_id',receipt.request_id,'state',receipt.state,
        'requested_at',receipt.requested_at,'completed_at',receipt.completed_at);
END $$;
ALTER FUNCTION public.cr_erase_personal_data(uuid) OWNER TO cr_personal_data_executor;
REVOKE ALL ON FUNCTION public.cr_erase_personal_data(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_erase_personal_data(uuid) TO cr_app;

-- Optional Memory can predate this core upgrade. New installations receive the
-- identical grants through their own append-only migration.
DO $memory$
BEGIN
    IF to_regclass('cr_memory.facts') IS NOT NULL THEN
        EXECUTE 'GRANT USAGE ON SCHEMA cr_memory TO cr_personal_data_executor';
        EXECUTE 'GRANT SELECT,UPDATE ON cr_memory.facts TO cr_personal_data_executor';
        EXECUTE 'CREATE POLICY personal_erasure_memory ON cr_memory.facts
            TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())';
    END IF;
END $memory$;

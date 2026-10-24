-- Keep the existing workspace and lease/fence guards, adding task-owner isolation
-- for model runs. Legacy deterministic checkpoints retain workspace visibility.
CREATE FUNCTION public.cr_model_checkpoint_access(workspace_key uuid, thread_key text)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
    SELECT workspace_key=public.cr_workspace_id() AND NOT EXISTS (
        SELECT 1 FROM public.research_runs r
        JOIN public.research_tasks t
          ON t.workspace_id=r.workspace_id AND t.id=r.task_id
        WHERE r.workspace_id=workspace_key AND r.id::text=thread_key
          AND (r.model_ledger_required OR t.model_ledger_required
               OR r.graph_version='research-model-v2'
               OR r.input_snapshot->>'schema_version'='profile-plan-v2')
          AND t.owner_id IS DISTINCT FROM public.cr_actor_id()
    )
$$;
REVOKE ALL ON FUNCTION public.cr_model_checkpoint_access(uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_checkpoint_access(uuid,text) TO cr_app;

CREATE POLICY checkpoints_model_owner ON public.checkpoints
AS RESTRICTIVE FOR ALL TO cr_app
USING (public.cr_model_checkpoint_access(workspace_id,thread_id))
WITH CHECK (public.cr_model_checkpoint_access(workspace_id,thread_id));

CREATE POLICY checkpoint_blobs_model_owner ON public.checkpoint_blobs
AS RESTRICTIVE FOR ALL TO cr_app
USING (public.cr_model_checkpoint_access(workspace_id,thread_id))
WITH CHECK (public.cr_model_checkpoint_access(workspace_id,thread_id));

CREATE POLICY checkpoint_writes_model_owner ON public.checkpoint_writes
AS RESTRICTIVE FOR ALL TO cr_app
USING (public.cr_model_checkpoint_access(workspace_id,thread_id))
WITH CHECK (public.cr_model_checkpoint_access(workspace_id,thread_id));


CREATE OR REPLACE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure; publish_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0022_checkpoint_model_owner' THEN RETURN false; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE rolname='cr_model_consent_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE rolname='cr_model_publish_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    ) OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_app') THEN RETURN false; END IF;
    IF to_regclass('public.model_run_consents') IS NULL
       OR to_regclass('public.model_run_evidence_seals') IS NULL
       OR to_regclass('public.model_run_evidence_seal_items') IS NULL
       OR to_regclass('public.model_report_publications') IS NULL THEN RETURN false; END IF;
    confirm_function:=to_regprocedure('public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)');
    publish_function:=to_regprocedure(
        'public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)');
    IF confirm_function IS NULL OR publish_function IS NULL OR NOT EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
        WHERE p.oid=confirm_function AND p.prosecdef AND r.rolname='cr_model_consent_executor'
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
        WHERE p.oid=publish_function AND p.prosecdef
          AND r.rolname='cr_model_publish_executor'
    ) THEN RETURN false; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_run_consents'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_run_evidence_seals'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_run_evidence_seal_items'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_report_publications'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) THEN RETURN false; END IF;
    IF has_table_privilege('cr_model_consent_executor','model_run_consents','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','UPDATE')
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','DELETE')
       OR has_table_privilege('cr_model_consent_executor','model_run_budgets','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_budgets','UPDATE')
       OR has_column_privilege('cr_model_consent_executor','model_run_budgets','run_id','UPDATE') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','research_task_events','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','research_outbox_events','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','tool_attempts','INSERT')
       OR has_table_privilege('cr_model_consent_executor','usage_ledger','INSERT')
       OR has_table_privilege('cr_model_consent_executor','approvals','INSERT')
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','UPDATE')
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','DELETE')
       OR has_table_privilege('cr_model_publish_executor','research_reports','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','research_reports','UPDATE')
       OR has_table_privilege('cr_model_publish_executor','research_claims','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','research_citations','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','tool_attempts','INSERT')
       OR has_table_privilege('cr_model_publish_executor','usage_ledger','INSERT')
       OR has_table_privilege('cr_app','model_run_consents','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seals','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seal_items','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_report_publications','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seals','INSERT')
       OR has_table_privilege('cr_app','model_run_evidence_seal_items','INSERT')
       OR has_table_privilege('cr_app','model_report_publications','INSERT')
       OR has_function_privilege('cr_app',confirm_function,'EXECUTE') IS NOT TRUE
       OR has_function_privilege('cr_app',publish_function,'EXECUTE') IS NOT TRUE THEN
        RETURN false;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_proc p
        WHERE p.oid=to_regprocedure('public.cr_model_checkpoint_access(uuid,text)')
          AND NOT p.prosecdef
          AND has_function_privilege('cr_app',p.oid,'EXECUTE')
    ) OR (SELECT count(*) FROM pg_policy p
        WHERE p.polrelid IN ('public.checkpoints'::regclass,
            'public.checkpoint_blobs'::regclass,'public.checkpoint_writes'::regclass)
          AND p.polname IN ('checkpoints_model_owner','checkpoint_blobs_model_owner',
              'checkpoint_writes_model_owner')
          AND NOT p.polpermissive AND p.polcmd='*'
          AND p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='cr_app')]
          AND pg_get_expr(p.polqual,p.polrelid) IN (
              'cr_model_checkpoint_access(workspace_id, thread_id)',
              'public.cr_model_checkpoint_access(workspace_id, thread_id)')
          AND pg_get_expr(p.polwithcheck,p.polrelid) IN (
              'cr_model_checkpoint_access(workspace_id, thread_id)',
              'public.cr_model_checkpoint_access(workspace_id, thread_id)'))<>3 THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

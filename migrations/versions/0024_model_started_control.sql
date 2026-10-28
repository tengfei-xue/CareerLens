-- S3-G1-C-STARTED-CONTROL-0024
--
-- P1: a STARTED model send plus a pause/cancel request left run/task running
-- forever, although the operation, attempt and usage were already UNKNOWN.
-- Once the external result is unknown, the control request cannot produce a
-- known stop: the run and its task must converge to the authoritative
-- reconciling outcome with the hold retained and no publication.
--
-- Scope: the restricted UNKNOWN writer (control flags no longer suppress
-- convergence), a guard that stops cr_app forging reconciling directly, and the
-- readiness fingerprint that pins both. No Celery, model, MinIO or Web change.

DO $$ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
        WHERE p.oid='public.cr_model_unknown_operation(uuid,text,integer,text)'::regprocedure
          AND p.prosecdef AND r.rolname='cr_model_ledger_executor'
    ) THEN
        RAISE EXCEPTION 'model unknown executor required' USING ERRCODE='42501';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_unknown_operation(operation_key uuid,lease_owner text,lease_fence integer,error_value text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); o record; r record; t record; at record; current_valid boolean; expired_or_stopped boolean;
BEGIN
 o:=public.cr_model_lock_operation(operation_key);
 SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=o.run_id;
 SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id AND owner_id=public.cr_actor_id();
 SELECT * INTO at FROM public.tool_attempts WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
 IF o.status='UNKNOWN' THEN RETURN true; END IF;
 current_valid:=r.status='running' AND r.lease_owner IS NOT DISTINCT FROM lease_owner AND r.fencing_token=lease_fence
   AND at.owner IS NOT DISTINCT FROM lease_owner AND at.fencing_token=lease_fence AND r.lease_until>clock_timestamp();
 expired_or_stopped:=at.network_deadline<=clock_timestamp() AND (r.lease_until IS NULL OR r.lease_until<=clock_timestamp()
   OR r.lease_owner IS DISTINCT FROM at.owner OR r.fencing_token<>at.fencing_token OR r.status<>'running' OR t.cancel_requested OR t.pause_requested);
 IF o.status<>'STARTED' OR t.id IS NULL OR NOT coalesce(current_valid OR expired_or_stopped,false) THEN
   RAISE EXCEPTION 'model unknown denied' USING ERRCODE='42501';
 END IF;
 UPDATE public.usage_ledger SET cost_status='UNKNOWN',version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND operation_id=o.id;
 UPDATE public.tool_attempts SET status='UNKNOWN',ended_at=clock_timestamp(),error_code=left(error_value,64) WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
 UPDATE public.tool_operations SET status='UNKNOWN',error_code=left(error_value,64),version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND id=o.id;
 UPDATE public.model_budget_accounts SET blocked=true,version=version+1 WHERE workspace_id=w AND id=o.account_id;
 UPDATE public.model_run_budgets SET blocked=true,version=version+1 WHERE workspace_id=w AND run_id=o.run_id;
 -- A recorded pause/cancel cannot convert a STARTED send into a known stop. The
 -- UNKNOWN outcome owns run/task convergence; the flags stay as audited intent.
 IF t.current_run_id=o.run_id AND r.status='running' THEN
   UPDATE public.research_runs SET status='reconciling',lease_owner=NULL,lease_until=NULL,error_code='model_result_unknown' WHERE workspace_id=w AND id=o.run_id;
   UPDATE public.research_tasks SET status='reconciling',version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND id=o.task_id;
 END IF;
 RETURN true;
END $$;

ALTER FUNCTION public.cr_model_unknown_operation(uuid,text,integer,text)
    OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_unknown_operation(uuid,text,integer,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_unknown_operation(uuid,text,integer,text) TO cr_app;

-- Reconciling is the authoritative UNKNOWN projection, never a client label.
-- Only the restricted UNKNOWN writer (owned by cr_model_ledger_executor) may
-- move a run or task into it; cr_app keeps its other status writes.
CREATE OR REPLACE FUNCTION public.cr_model_reconciling_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
    IF NEW.status='reconciling' AND OLD.status IS DISTINCT FROM 'reconciling'
       AND current_user='cr_app' THEN
        RAISE EXCEPTION 'reconciling outcome requires ledger executor' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.cr_model_reconciling_guard() FROM PUBLIC;
CREATE TRIGGER model_reconciling_run_guard BEFORE UPDATE ON public.research_runs
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_reconciling_guard();
CREATE TRIGGER model_reconciling_task_guard BEFORE UPDATE ON public.research_tasks
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_reconciling_guard();

-- The guard function and triggers join the pinned CR contract, so recompute the
-- readiness fingerprint over the installed catalog and reinstall the checker.

DO $$ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_proc p
        WHERE p.oid='public.cr_model_reconciling_guard()'::regprocedure
          AND NOT p.prosecdef
          AND NOT has_function_privilege('cr_app',p.oid,'EXECUTE')
    ) OR (SELECT count(*) FROM pg_trigger t
        WHERE t.tgname IN ('model_reconciling_run_guard','model_reconciling_task_guard')
          AND NOT t.tgisinternal AND t.tgenabled='O')<>2
    OR NOT has_function_privilege('cr_app',
        'public.cr_model_unknown_operation(uuid,text,integer,text)','EXECUTE') THEN
        RAISE EXCEPTION 'STARTED control guards unavailable' USING ERRCODE='42501';
    END IF;
END $$;

-- Pin the installed CR contract, not unrelated auxiliary triggers. In particular,
-- owner-installed fault/delay probes must reach the real atomicity validators.
-- Removing/replacing/disabling any CR trigger still changes this fingerprint.
DO $install$ DECLARE expected text; definition text; BEGIN
    SELECT (SELECT md5(coalesce(jsonb_agg(v ORDER BY k),'[]'::jsonb)::text) FROM (
    SELECT 'relation:'||c.oid::regclass::text k,
        jsonb_build_array(c.oid::regclass::text,c.relowner::regrole::text,c.relrowsecurity,
                          c.relforcerowsecurity,c.relacl::text) v FROM pg_class c WHERE c.oid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'column:'||a.attrelid::regclass::text||':'||a.attnum,
        jsonb_build_array(a.attname,a.atttypid::regtype::text,a.attnotnull,a.attacl::text,
            pg_get_expr(d.adbin,d.adrelid)) FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass) AND a.attnum>0 AND NOT a.attisdropped
    UNION ALL SELECT 'policy:'||p.polrelid::regclass::text||':'||p.polname,
        jsonb_build_array(p.polname,p.polcmd,p.polpermissive,
            (SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_roles r WHERE r.oid=ANY(p.polroles)),
            pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid))
        FROM pg_policy p WHERE p.polrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'constraint:'||c.conrelid::regclass::text||':'||c.conname,
        jsonb_build_array(c.conname,pg_get_constraintdef(c.oid),c.convalidated)
        FROM pg_constraint c WHERE c.conrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'index:'||i.indexrelid::regclass::text,
        jsonb_build_array(pg_get_indexdef(i.indexrelid),i.indisvalid,i.indisready)
        FROM pg_index i WHERE i.indrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'trigger:'||t.tgrelid::regclass::text||':'||t.tgname,
        jsonb_build_array(pg_get_triggerdef(t.oid),t.tgenabled)
        FROM pg_trigger t WHERE t.tgrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass) AND NOT t.tgisinternal
        AND t.tgfoid IN (SELECT oid FROM pg_proc WHERE proname LIKE 'cr_%' AND pronamespace='public'::regnamespace)
    UNION ALL SELECT 'function:'||p.oid::regprocedure::text,
        jsonb_build_array(pg_get_functiondef(p.oid),p.proowner::regrole::text,p.proacl::text)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
          AND p.proname LIKE 'cr_%' AND p.proname NOT IN ('cr_model_resume_ready','cr_model_consent_ready')
) manifest) INTO expected;
    definition:='CREATE OR REPLACE FUNCTION public.cr_model_resume_ready() RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $ready$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles r WHERE rolname=''cr_model_resume_executor''
        AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
        AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
        AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE has_schema_privilege(r.oid,oid,''CREATE''))
        AND NOT has_database_privilege(r.oid,current_database(),''CREATE'')
        AND (SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=1) THEN RETURN false; END IF;
    RETURN (SELECT md5(coalesce(jsonb_agg(v ORDER BY k),''[]''::jsonb)::text) FROM (
    SELECT ''relation:''||c.oid::regclass::text k,
        jsonb_build_array(c.oid::regclass::text,c.relowner::regrole::text,c.relrowsecurity,
                          c.relforcerowsecurity,c.relacl::text) v FROM pg_class c WHERE c.oid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''column:''||a.attrelid::regclass::text||'':''||a.attnum,
        jsonb_build_array(a.attname,a.atttypid::regtype::text,a.attnotnull,a.attacl::text,
            pg_get_expr(d.adbin,d.adrelid)) FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass) AND a.attnum>0 AND NOT a.attisdropped
    UNION ALL SELECT ''policy:''||p.polrelid::regclass::text||'':''||p.polname,
        jsonb_build_array(p.polname,p.polcmd,p.polpermissive,
            (SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_roles r WHERE r.oid=ANY(p.polroles)),
            pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid))
        FROM pg_policy p WHERE p.polrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''constraint:''||c.conrelid::regclass::text||'':''||c.conname,
        jsonb_build_array(c.conname,pg_get_constraintdef(c.oid),c.convalidated)
        FROM pg_constraint c WHERE c.conrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''index:''||i.indexrelid::regclass::text,
        jsonb_build_array(pg_get_indexdef(i.indexrelid),i.indisvalid,i.indisready)
        FROM pg_index i WHERE i.indrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''trigger:''||t.tgrelid::regclass::text||'':''||t.tgname,
        jsonb_build_array(pg_get_triggerdef(t.oid),t.tgenabled)
        FROM pg_trigger t WHERE t.tgrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass) AND NOT t.tgisinternal
        AND t.tgfoid IN (SELECT oid FROM pg_proc WHERE proname LIKE ''cr_%'' AND pronamespace=''public''::regnamespace)
    UNION ALL SELECT ''function:''||p.oid::regprocedure::text,
        jsonb_build_array(pg_get_functiondef(p.oid),p.proowner::regrole::text,p.proacl::text)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=''public''
          AND p.proname LIKE ''cr_%'' AND p.proname NOT IN (''cr_model_resume_ready'',''cr_model_consent_ready'')
) manifest) = EXPECTED;
END $ready$';
    definition:=replace(definition,'EXPECTED',quote_literal(expected));
    EXECUTE definition;
END $install$;
REVOKE ALL ON FUNCTION public.cr_model_resume_ready() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_resume_ready() TO cr_app,cr_model_resume_executor,
    cr_model_consent_executor,cr_model_publish_executor,cr_model_ledger_executor;
CREATE OR REPLACE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure; publish_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0024_model_started_control' THEN RETURN false; END IF;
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
    RETURN public.cr_model_resume_ready();
END $$;

-- Redefine only public.cr_model_config_v3_valid so an explicit boolean
-- allow_network=true is a valid consent, while non-boolean values stay rejected.
-- Everything else is copied verbatim from 0017; CREATE OR REPLACE preserves the
-- existing ownership, grants and dependency edges.
CREATE OR REPLACE FUNCTION public.cr_model_config_v3_valid(value jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
BEGIN
    IF value IS NULL OR NOT public.cr_model_keys(value,ARRAY['config_version',
        'provider','model','adapter_version','report_schema','prompt_version',
        'schema_sha256','thinking','max_tokens','max_request_bytes','max_response_bytes',
        'total_timeout_ms','connect_timeout_ms','io_timeout_ms','max_evidence',
        'max_evidence_bytes','max_total_evidence_bytes','allow_network','max_requests',
        'max_input_bytes','max_output_tokens','payload_version','payload_builder_sha256',
        'consent_version','data_categories']) THEN RETURN false; END IF;
    IF jsonb_typeof(value->'config_version') IS DISTINCT FROM 'string'
       OR value->>'config_version' IS DISTINCT FROM 'model-config-v3'
       OR jsonb_typeof(value->'provider') IS DISTINCT FROM 'string'
       OR value->>'provider' IS DISTINCT FROM 'deepseek'
       OR jsonb_typeof(value->'model') IS DISTINCT FROM 'string'
       OR value->>'model' IS DISTINCT FROM 'deepseek-flash'
       OR jsonb_typeof(value->'adapter_version') IS DISTINCT FROM 'string'
       OR value->>'adapter_version' IS DISTINCT FROM 'deepseek-strict-profile-report-v2'
       OR jsonb_typeof(value->'report_schema') IS DISTINCT FROM 'string'
       OR value->>'report_schema' IS DISTINCT FROM 'research-report-v1'
       OR jsonb_typeof(value->'thinking') IS DISTINCT FROM 'string'
       OR value->>'thinking' IS DISTINCT FROM 'disabled'
       OR jsonb_typeof(value->'payload_version') IS DISTINCT FROM 'string'
       OR value->>'payload_version' IS DISTINCT FROM 'profile-report-payload-v2'
       OR jsonb_typeof(value->'consent_version') IS DISTINCT FROM 'string'
       OR value->>'consent_version' IS DISTINCT FROM 'model-consent-v1' THEN
        RETURN false;
    END IF;
    -- Only this predicate differs from 0017: the value must still be a JSON
    -- boolean, but either boolean is now accepted. Consent is granted only when
    -- the stored config literally says true, so the default stays denied.
    IF public.cr_model_sha_json(value->'prompt_version') IS NOT TRUE
       OR public.cr_model_sha_json(value->'schema_sha256') IS NOT TRUE
       OR public.cr_model_sha_json(value->'payload_builder_sha256') IS NOT TRUE
       OR jsonb_typeof(value->'allow_network') IS DISTINCT FROM 'boolean' THEN
        RETURN false;
    END IF;
    IF public.cr_model_uint(value->'max_tokens',1,4096) IS NOT TRUE
       OR public.cr_model_uint(value->'max_request_bytes',1024,131072) IS NOT TRUE
       OR public.cr_model_uint(value->'max_response_bytes',1024,262144) IS NOT TRUE
       OR public.cr_model_uint(value->'total_timeout_ms',1000,60000) IS NOT TRUE
       OR public.cr_model_uint(value->'connect_timeout_ms',1,10000) IS NOT TRUE
       OR public.cr_model_uint(value->'io_timeout_ms',1,30000) IS NOT TRUE
       OR public.cr_model_uint(value->'max_evidence',1,20) IS NOT TRUE
       OR public.cr_model_uint(value->'max_evidence_bytes',1,16000) IS NOT TRUE
       OR public.cr_model_uint(value->'max_total_evidence_bytes',1,64000) IS NOT TRUE
       OR public.cr_model_uint(value->'max_requests',1,1) IS NOT TRUE
       OR public.cr_model_uint(value->'max_input_bytes',1,131072) IS NOT TRUE
       OR public.cr_model_uint(value->'max_output_tokens',1,4096) IS NOT TRUE THEN
        RETURN false;
    END IF;
    IF (value->>'total_timeout_ms')::numeric % 1000 <> 0
       OR value->>'max_output_tokens' IS DISTINCT FROM value->>'max_tokens'
       OR value->>'max_input_bytes' IS DISTINCT FROM value->>'max_request_bytes'
       OR (value->>'connect_timeout_ms')::numeric>(value->>'total_timeout_ms')::numeric
       OR (value->>'io_timeout_ms')::numeric>(value->>'total_timeout_ms')::numeric THEN
        RETURN false;
    END IF;
    IF value->'data_categories' IS DISTINCT FROM jsonb_build_array(
        'profile_facts','job_description','research_questions','sealed_source_evidence') THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

-- Replacing the function body above changes the readiness fingerprint that 0024
-- pinned, and its cr_model_consent_ready() also hard-codes the previous head
-- revision. Reinstall both readiness checkers exactly as 0024 does: the
-- fingerprint installer recomputes from the live catalog, so it is copied
-- verbatim; only the pinned revision string advances.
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
       IS DISTINCT FROM '0025_model_network_consent' THEN RETURN false; END IF;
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

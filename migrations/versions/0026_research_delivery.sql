ALTER TABLE public.research_outbox_events
    ADD COLUMN delivery_no integer NOT NULL DEFAULT 0;
ALTER TABLE public.research_outbox_events
    DROP CONSTRAINT uq_research_outbox_run;
ALTER TABLE public.research_outbox_events
    ADD CONSTRAINT uq_research_outbox_run
    UNIQUE (workspace_id,run_id,event_type,resume_no,delivery_no);

ALTER TABLE public.research_outbox_events
    ADD CONSTRAINT ck_research_outbox_delivery_no CHECK (delivery_no >= 0);
ALTER TABLE public.research_outbox_events
    ADD CONSTRAINT ck_research_outbox_delivery_event CHECK (
        (event_type = 'research.run.delivery' AND delivery_no > 0 AND resume_no = 0)
        OR (event_type <> 'research.run.delivery' AND delivery_no = 0)
    );

CREATE FUNCTION public.cr_research_outbox_delivery_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE; hi integer; expected jsonb;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.event_type = 'research.run.delivery' THEN
            SELECT * INTO t FROM public.research_tasks
                WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id FOR UPDATE;
            SELECT * INTO r FROM public.research_runs
                WHERE workspace_id=NEW.workspace_id AND task_id=NEW.task_id AND id=NEW.run_id FOR UPDATE;
            SELECT coalesce(max(delivery_no),0) INTO hi FROM public.research_outbox_events
                WHERE workspace_id=NEW.workspace_id AND run_id=NEW.run_id
                  AND event_type='research.run.delivery';
            expected:=jsonb_build_object('workspace_id',NEW.workspace_id,'actor_id',t.owner_id,
                'task_id',t.id,'run_id',r.id,'generation',r.generation,
                'delivery_no',NEW.delivery_no);
            IF t.id IS NULL OR r.id IS NULL OR NEW.delivery_no<=0 OR NEW.resume_no<>0
               OR NEW.delivery_no<>hi+1 OR NEW.payload IS DISTINCT FROM expected
               OR NEW.resume_key IS NOT NULL OR NEW.resume_actor_id IS NOT NULL
               OR NEW.attempts<>0 OR NEW.published_at IS NOT NULL
               OR NEW.claim_owner IS NOT NULL OR NEW.claim_until IS NOT NULL
               OR r.graph_version<>'research-v1' OR r.model_ledger_required
               OR t.model_ledger_required OR r.input_snapshot->>'schema_version' = 'profile-plan-v2'
               OR t.owner_id IS DISTINCT FROM public.cr_actor_id()
               OR t.current_run_id IS DISTINCT FROM r.id
               OR NOT ((t.status='queued' AND r.status='queued')
                   OR (t.status='running' AND r.status='running' AND r.lease_until<=now()))
               OR t.pause_requested OR t.cancel_requested
               OR EXISTS (SELECT 1 FROM public.tool_operations o
                   WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id) THEN
                RAISE EXCEPTION 'research delivery binding mismatch' USING ERRCODE='23514';
            END IF;
        ELSIF NEW.delivery_no<>0 THEN
            RAISE EXCEPTION 'only research.run.delivery may have a delivery number' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'research outbox history is immutable' USING ERRCODE='23514';
    END IF;

    IF NEW.workspace_id IS DISTINCT FROM OLD.workspace_id OR NEW.task_id IS DISTINCT FROM OLD.task_id
       OR NEW.run_id IS DISTINCT FROM OLD.run_id OR NEW.event_type IS DISTINCT FROM OLD.event_type
       OR NEW.payload IS DISTINCT FROM OLD.payload OR NEW.resume_no IS DISTINCT FROM OLD.resume_no
       OR NEW.delivery_no IS DISTINCT FROM OLD.delivery_no OR NEW.resume_key IS DISTINCT FROM OLD.resume_key
       OR NEW.resume_actor_id IS DISTINCT FROM OLD.resume_actor_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at OR NEW.attempts<OLD.attempts
       OR (OLD.published_at IS NOT NULL AND NEW.published_at IS DISTINCT FROM OLD.published_at) THEN
        RAISE EXCEPTION 'research outbox history immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;

REVOKE ALL ON FUNCTION public.cr_research_outbox_delivery_guard() FROM PUBLIC;
CREATE TRIGGER research_outbox_delivery_guard
    BEFORE INSERT OR UPDATE OR DELETE ON public.research_outbox_events
    FOR EACH ROW EXECUTE FUNCTION public.cr_research_outbox_delivery_guard();
CREATE FUNCTION public.cr_research_delivery_event_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid; t uuid; r uuid; event_id uuid; delivery integer; payload jsonb; n integer;
BEGIN
    IF TG_TABLE_NAME = 'research_outbox_events' THEN
        IF TG_OP <> 'INSERT' OR NEW.event_type <> 'research.run.delivery' THEN RETURN NULL; END IF;
        w:=NEW.workspace_id; t:=NEW.task_id; r:=NEW.run_id; event_id:=NEW.id; delivery:=NEW.delivery_no;
        SELECT count(*) INTO n FROM public.research_task_events e
            WHERE e.workspace_id=w AND e.task_id=t AND e.run_id=r
              AND e.event_type='research_delivery_scheduled'
              AND e.payload=jsonb_build_object('event_id',event_id,'delivery_no',delivery);
    ELSE
        IF NEW.event_type <> 'research_delivery_scheduled' THEN RETURN NULL; END IF;
        w:=NEW.workspace_id; t:=NEW.task_id; r:=NEW.run_id; payload:=NEW.payload;
        event_id:=NULLIF(payload->>'event_id','')::uuid;
        delivery:=NULLIF(payload->>'delivery_no','')::integer;
        SELECT count(*) INTO n FROM public.research_outbox_events o
            WHERE o.workspace_id=w AND o.task_id=t AND o.run_id=r AND o.id=event_id
              AND o.event_type='research.run.delivery' AND o.delivery_no=delivery;
    END IF;
    IF n<>1 THEN
        RAISE EXCEPTION 'research delivery event mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.cr_research_delivery_event_consistent() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER research_delivery_outbox_event_consistent
    AFTER INSERT ON public.research_outbox_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_research_delivery_event_consistent();
CREATE CONSTRAINT TRIGGER research_delivery_task_event_consistent
    AFTER INSERT ON public.research_task_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_research_delivery_event_consistent();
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
       IS DISTINCT FROM '0026_research_delivery' THEN RETURN false; END IF;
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

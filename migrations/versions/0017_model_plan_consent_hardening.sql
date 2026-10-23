-- G1-A-U2-R1: fail-closed validation, stable principal locks and commit bounds.
DO $$ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE rolname='cr_model_consent_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT EXISTS (SELECT 1 FROM pg_auth_members
                          WHERE member=r.oid OR roleid=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    ) THEN
        RAISE EXCEPTION 'restricted consent executor required' USING ERRCODE='42501';
    END IF;
END $$;

CREATE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0017_model_consent_hardening' THEN RETURN false; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE rolname='cr_model_consent_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT EXISTS (SELECT 1 FROM pg_auth_members
                          WHERE member=r.oid OR roleid=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    ) OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_app') THEN
        RETURN false;
    END IF;
    IF to_regclass('public.model_run_consents') IS NULL THEN RETURN false; END IF;
    confirm_function:=to_regprocedure(
        'public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)');
    IF confirm_function IS NULL OR NOT EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
        WHERE p.oid=confirm_function AND p.prosecdef
          AND r.rolname='cr_model_consent_executor') THEN RETURN false; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_run_consents'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity) THEN RETURN false; END IF;
    IF has_table_privilege('cr_model_consent_executor','model_run_consents','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','UPDATE')
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','DELETE')
       OR has_table_privilege('cr_model_consent_executor','model_run_budgets','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_budgets','UPDATE')
       OR has_column_privilege('cr_model_consent_executor','model_run_budgets','run_id','UPDATE')
          IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','research_task_events','INSERT')
          IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','research_outbox_events','INSERT')
          IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','tool_attempts','INSERT')
       OR has_table_privilege('cr_model_consent_executor','usage_ledger','INSERT')
       OR has_table_privilege('cr_model_consent_executor','approvals','INSERT')
       OR has_table_privilege('cr_app','model_run_consents','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_consents','INSERT')
       OR has_function_privilege('cr_app',confirm_function,'EXECUTE') IS NOT TRUE THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_timestamp_json(value jsonb)
RETURNS timestamptz LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
DECLARE raw text; y integer; m integer; d integer; hh integer; mi integer; ss integer;
BEGIN
    IF jsonb_typeof(value) IS DISTINCT FROM 'string' THEN
        RAISE EXCEPTION 'model timestamp invalid' USING ERRCODE='23514';
    END IF;
    raw:=value #>> '{}';
    IF raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' THEN
        RAISE EXCEPTION 'model timestamp invalid' USING ERRCODE='23514';
    END IF;
    y:=substr(raw,1,4)::integer;
    m:=substr(raw,6,2)::integer;
    d:=substr(raw,9,2)::integer;
    hh:=substr(raw,12,2)::integer;
    mi:=substr(raw,15,2)::integer;
    ss:=substr(raw,18,2)::integer;
    IF y<1 OR m NOT BETWEEN 1 AND 12 OR d NOT BETWEEN 1 AND 31
       OR hh NOT BETWEEN 0 AND 23 OR mi NOT BETWEEN 0 AND 59
       OR ss NOT BETWEEN 0 AND 59 THEN
        RAISE EXCEPTION 'model timestamp invalid' USING ERRCODE='23514';
    END IF;
    BEGIN
        RETURN (
            (make_date(y,m,d) + make_time(hh,mi,ss)) AT TIME ZONE 'UTC'
        );
    EXCEPTION WHEN others THEN
        RAISE EXCEPTION 'model timestamp invalid' USING ERRCODE='23514';
    END;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_plan_budget_json(value jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
BEGIN
    IF value IS NULL OR NOT public.cr_model_keys(
        value,ARRAY['max_rounds','max_results','timeout_seconds']) THEN RETURN false; END IF;
    IF public.cr_model_uint(value->'max_rounds',1,1) IS NOT TRUE
       OR public.cr_model_uint(value->'max_results',1,10) IS NOT TRUE
       OR public.cr_model_uint(value->'timeout_seconds',1,1200) IS NOT TRUE THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_profile_input_json(value jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
DECLARE item jsonb; excerpt jsonb; statement text; status text; goal text;
    title text; job_text text; origin text;
BEGIN
    IF value IS NULL OR NOT public.cr_model_keys(
        value,ARRAY['goal','profile','job','source_urls','budget']) THEN RETURN false; END IF;
    IF jsonb_typeof(value->'goal') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
    goal:=value->>'goal';
    IF goal IS NULL OR char_length(goal) NOT BETWEEN 1 AND 4000
       OR btrim(goal)<>goal THEN RETURN false; END IF;
    IF jsonb_typeof(value->'profile') IS DISTINCT FROM 'array'
       OR jsonb_array_length(value->'profile') NOT BETWEEN 1 AND 12 THEN RETURN false; END IF;
    FOR item IN SELECT entry FROM jsonb_array_elements(value->'profile') p(entry) LOOP
        IF item IS NULL OR NOT public.cr_model_keys(
            item,ARRAY['statement','evidence_status','excerpt']) THEN RETURN false; END IF;
        IF jsonb_typeof(item->'statement') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
        statement:=item->>'statement';
        IF statement IS NULL OR char_length(statement) NOT BETWEEN 1 AND 500
           OR btrim(statement)<>statement THEN RETURN false; END IF;
        IF jsonb_typeof(item->'evidence_status') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
        status:=item->>'evidence_status';
        IF status IS NULL OR status IS DISTINCT FROM 'self_reported'
           AND status IS DISTINCT FROM 'insufficient' THEN RETURN false; END IF;
        excerpt:=item->'excerpt';
        IF jsonb_typeof(excerpt) IS DISTINCT FROM 'null'
           AND jsonb_typeof(excerpt) IS DISTINCT FROM 'string' THEN RETURN false; END IF;
        IF jsonb_typeof(excerpt)='string' THEN
            IF char_length(excerpt #>> '{}') NOT BETWEEN 1 AND 1000
               OR btrim(excerpt #>> '{}')<>excerpt #>> '{}'
               OR position(statement IN excerpt #>> '{}')=0 THEN RETURN false; END IF;
        END IF;
    END LOOP;
    IF value->'job' IS NULL OR NOT public.cr_model_keys(
        value->'job',ARRAY['title','text','origin']) THEN RETURN false; END IF;
    IF jsonb_typeof(value->'job'->'title') IS DISTINCT FROM 'string'
       OR jsonb_typeof(value->'job'->'text') IS DISTINCT FROM 'string'
       OR jsonb_typeof(value->'job'->'origin') IS DISTINCT FROM 'string' THEN
        RETURN false;
    END IF;
    title:=value->'job'->>'title';
    job_text:=value->'job'->>'text';
    origin:=value->'job'->>'origin';
    IF title IS NULL OR char_length(title) NOT BETWEEN 1 AND 120 OR btrim(title)<>title
       OR job_text IS NULL OR char_length(job_text) NOT BETWEEN 1 AND 12000
       OR btrim(job_text)<>job_text OR origin IS DISTINCT FROM 'user_pasted_text' THEN
        RETURN false;
    END IF;
    IF public.cr_model_urls_json(value->'source_urls') IS NOT TRUE
       OR public.cr_model_plan_budget_json(value->'budget') IS NOT TRUE THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_plan_content_json(value jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
BEGIN
    IF value IS NULL OR NOT public.cr_model_keys(
        value,ARRAY['research_questions','gap_questions','source_urls','budget']) THEN
        RETURN false;
    END IF;
    IF public.cr_model_question_list(value->'research_questions') IS NOT TRUE
       OR public.cr_model_question_list(value->'gap_questions') IS NOT TRUE
       OR public.cr_model_urls_json(value->'source_urls') IS NOT TRUE
       OR public.cr_model_plan_budget_json(value->'budget') IS NOT TRUE THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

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
    IF public.cr_model_sha_json(value->'prompt_version') IS NOT TRUE
       OR public.cr_model_sha_json(value->'schema_sha256') IS NOT TRUE
       OR public.cr_model_sha_json(value->'payload_builder_sha256') IS NOT TRUE
       OR jsonb_typeof(value->'allow_network') IS DISTINCT FROM 'boolean'
       OR value->'allow_network' IS DISTINCT FROM 'false'::jsonb THEN RETURN false; END IF;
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

CREATE OR REPLACE FUNCTION public.cr_model_consent_valid(value jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
DECLARE p jsonb; limits jsonb; pricing jsonb; auth jsonb; quota jsonb;
    price_payload jsonb; reserved numeric; start_ts timestamptz; end_ts timestamptz;
BEGIN
    IF value IS NULL OR NOT public.cr_model_keys(value,ARRAY['consent_version',
        'purpose','data_categories','processing','limits','pricing','authorization',
        'quota','valid_from','expires_at','config_digest']) THEN RETURN false; END IF;
    IF jsonb_typeof(value->'consent_version') IS DISTINCT FROM 'string'
       OR value->>'consent_version' IS DISTINCT FROM 'model-consent-v1'
       OR jsonb_typeof(value->'purpose') IS DISTINCT FROM 'string'
       OR value->>'purpose' IS DISTINCT FROM 'bounded_job_report'
       OR public.cr_model_sha_json(value->'config_digest') IS NOT TRUE
       OR value->'data_categories' IS DISTINCT FROM jsonb_build_array(
          'profile_facts','job_description','research_questions','sealed_source_evidence') THEN
        RETURN false;
    END IF;
    p:=value->'processing';
    IF p IS NULL OR NOT public.cr_model_keys(p,ARRAY['provider','model','endpoint_id',
        'graph_version','payload_version','adapter_version','prompt_sha256',
        'tool_schema_sha256','report_schema']) THEN RETURN false; END IF;
    IF jsonb_typeof(p->'provider') IS DISTINCT FROM 'string'
       OR p->>'provider' IS DISTINCT FROM 'deepseek'
       OR jsonb_typeof(p->'model') IS DISTINCT FROM 'string'
       OR p->>'model' IS DISTINCT FROM 'deepseek-flash'
       OR jsonb_typeof(p->'endpoint_id') IS DISTINCT FROM 'string'
       OR p->>'endpoint_id' IS DISTINCT FROM 'deepseek-beta-chat-completions'
       OR jsonb_typeof(p->'graph_version') IS DISTINCT FROM 'string'
       OR p->>'graph_version' IS DISTINCT FROM 'research-model-v2'
       OR jsonb_typeof(p->'payload_version') IS DISTINCT FROM 'string'
       OR p->>'payload_version' IS DISTINCT FROM 'profile-report-payload-v2'
       OR jsonb_typeof(p->'adapter_version') IS DISTINCT FROM 'string'
       OR p->>'adapter_version' IS DISTINCT FROM 'deepseek-strict-profile-report-v2'
       OR jsonb_typeof(p->'report_schema') IS DISTINCT FROM 'string'
       OR p->>'report_schema' IS DISTINCT FROM 'research-report-v1'
       OR public.cr_model_sha_json(p->'prompt_sha256') IS NOT TRUE
       OR public.cr_model_sha_json(p->'tool_schema_sha256') IS NOT TRUE THEN
        RETURN false;
    END IF;
    limits:=value->'limits';
    IF limits IS NULL OR NOT public.cr_model_keys(limits,ARRAY['request_limit',
        'input_ceiling','output_ceiling','payload_bytes','response_bytes',
        'network_deadline_seconds']) THEN RETURN false; END IF;
    IF public.cr_model_uint(limits->'request_limit',1,1) IS NOT TRUE
       OR public.cr_model_uint(limits->'input_ceiling',1,9223372036854775807) IS NOT TRUE
       OR public.cr_model_uint(limits->'output_ceiling',1,4096) IS NOT TRUE
       OR public.cr_model_uint(limits->'payload_bytes',1024,131072) IS NOT TRUE
       OR public.cr_model_uint(limits->'response_bytes',1024,262144) IS NOT TRUE
       OR public.cr_model_uint(limits->'network_deadline_seconds',1,60) IS NOT TRUE THEN
        RETURN false;
    END IF;
    pricing:=value->'pricing';
    IF pricing IS NULL OR NOT public.cr_model_keys(pricing,ARRAY['pricing_version',
        'pricing_sha256','currency','input_micro_per_million',
        'output_micro_per_million','fixed_micro','rounding_rule',
        'upper_bound_evidence_sha256','billing_output_ceiling']) THEN RETURN false; END IF;
    IF public.cr_model_version_json(pricing->'pricing_version') IS NOT TRUE
       OR public.cr_model_sha_json(pricing->'pricing_sha256') IS NOT TRUE
       OR public.cr_model_sha_json(pricing->'upper_bound_evidence_sha256') IS NOT TRUE
       OR jsonb_typeof(pricing->'currency') IS DISTINCT FROM 'string'
       OR pricing->>'currency' IS DISTINCT FROM 'CNY'
       OR public.cr_model_uint(pricing->'input_micro_per_million',
          1,9223372036854775807) IS NOT TRUE
       OR public.cr_model_uint(pricing->'output_micro_per_million',
          1,9223372036854775807) IS NOT TRUE
       OR public.cr_model_uint(pricing->'fixed_micro',0,9223372036854775807) IS NOT TRUE
       OR jsonb_typeof(pricing->'rounding_rule') IS DISTINCT FROM 'string'
       OR pricing->>'rounding_rule' IS DISTINCT FROM 'ceil_total_v1'
       OR public.cr_model_uint(pricing->'billing_output_ceiling',1,4096) IS NOT TRUE THEN
        RETURN false;
    END IF;
    IF (limits->>'output_ceiling')::numeric>(pricing->>'billing_output_ceiling')::numeric THEN
        RETURN false;
    END IF;
    price_payload:=jsonb_build_object(
        'input_ceiling',limits->'input_ceiling',
        'output_ceiling',pricing->'billing_output_ceiling',
        'input_rate_micro',pricing->'input_micro_per_million',
        'output_rate_micro',pricing->'output_micro_per_million',
        'fixed_micro',pricing->'fixed_micro',
        'rounding',pricing->>'rounding_rule',
        'bounds_evidence_sha256',pricing->>'upper_bound_evidence_sha256');
    IF public.cr_model_price_valid(price_payload) IS NOT TRUE
       OR public.cr_model_json_sha(price_payload) IS DISTINCT FROM pricing->>'pricing_sha256' THEN
        RETURN false;
    END IF;
    auth:=value->'authorization';
    IF auth IS NULL OR NOT public.cr_model_keys(auth,ARRAY['account_id',
        'authorization_version','authorization_digest']) THEN RETURN false; END IF;
    IF public.cr_model_uuid_json(auth->'account_id') IS NOT TRUE
       OR public.cr_model_version_json(auth->'authorization_version') IS NOT TRUE
       OR public.cr_model_sha_json(auth->'authorization_digest') IS NOT TRUE THEN
        RETURN false;
    END IF;
    quota:=value->'quota';
    IF quota IS NULL OR NOT public.cr_model_keys(quota,ARRAY['request_limit',
        'input_token_limit','output_token_limit','cost_limit_micro']) THEN
        RETURN false;
    END IF;
    IF public.cr_model_uint(quota->'request_limit',1,1) IS NOT TRUE
       OR public.cr_model_uint(quota->'input_token_limit',
          1,9223372036854775807) IS NOT TRUE
       OR public.cr_model_uint(quota->'output_token_limit',
          1,9223372036854775807) IS NOT TRUE
       OR public.cr_model_uint(quota->'cost_limit_micro',
          1,9223372036854775807) IS NOT TRUE THEN RETURN false; END IF;
    IF (quota->>'input_token_limit')::numeric<(limits->>'input_ceiling')::numeric
       OR (quota->>'output_token_limit')::numeric<
          (limits->>'output_ceiling')::numeric THEN RETURN false; END IF;
    reserved:=ceil(((limits->>'input_ceiling')::numeric*
        (pricing->>'input_micro_per_million')::numeric+
        (limits->>'output_ceiling')::numeric*
        (pricing->>'output_micro_per_million')::numeric)/1000000)
        +(pricing->>'fixed_micro')::numeric;
    IF reserved<0 OR reserved>9223372036854775807
       OR (quota->>'cost_limit_micro')::numeric<reserved THEN RETURN false; END IF;
    BEGIN
        start_ts:=public.cr_model_timestamp_json(value->'valid_from');
        end_ts:=public.cr_model_timestamp_json(value->'expires_at');
    EXCEPTION WHEN others THEN
        RETURN false;
    END;
    IF start_ts IS NULL OR end_ts IS NULL OR start_ts>=end_ts THEN RETURN false; END IF;
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_plan_valid(value jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
DECLARE plan_value jsonb; status text;
BEGIN
    IF value IS NULL OR NOT public.cr_model_keys(
        value,ARRAY['schema_version','request','plan']) THEN RETURN false; END IF;
    IF jsonb_typeof(value->'schema_version') IS DISTINCT FROM 'string'
       OR value->>'schema_version' IS DISTINCT FROM 'profile-plan-v2' THEN RETURN false; END IF;
    IF public.cr_model_profile_input_json(value->'request') IS NOT TRUE THEN RETURN false; END IF;
    plan_value:=value->'plan';
    IF plan_value IS NULL OR NOT public.cr_model_keys(
        plan_value,ARRAY['revision','status','content','model_consent']) THEN
        RETURN false;
    END IF;
    IF public.cr_model_uint(plan_value->'revision',1,20) IS NOT TRUE THEN RETURN false; END IF;
    IF jsonb_typeof(plan_value->'status') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
    status:=plan_value->>'status';
    IF status IS NULL OR status IS DISTINCT FROM 'pending_confirmation'
       AND status IS DISTINCT FROM 'confirmed' AND status IS DISTINCT FROM 'rejected' THEN
        RETURN false;
    END IF;
    IF public.cr_model_plan_content_json(plan_value->'content') IS NOT TRUE
       OR public.cr_model_consent_valid(plan_value->'model_consent') IS NOT TRUE THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

ALTER TABLE public.model_run_consents DROP CONSTRAINT ck_model_consent;
ALTER TABLE public.model_run_consents ADD CONSTRAINT ck_model_consent CHECK (
    plan_revision BETWEEN 1 AND 20 AND consent_version='model-consent-v1'
    AND consent_sha256=public.cr_model_json_sha(consent_json)
    AND public.cr_model_consent_valid(consent_json) IS TRUE
    AND config_sha256=public.cr_model_json_sha(config_json)
    AND public.cr_model_config_v3_valid(config_json) IS TRUE
    AND expires_at>valid_from AND confirmed_at>=valid_from AND confirmed_at<expires_at
);

ALTER TABLE public.model_run_budgets DROP CONSTRAINT ck_model_run_config;
ALTER TABLE public.model_run_budgets ADD CONSTRAINT ck_model_run_config CHECK (
    plan_revision BETWEEN 1 AND 20
    AND plan_digest ~ '^[0-9a-f]{64}$'
    AND authorization_digest ~ '^[0-9a-f]{64}$'
    AND config_sha256=public.cr_model_json_sha(config_json)
    AND (
        (plan_schema='profile-plan-v1' AND public.cr_model_config_valid(config_json) IS TRUE
         AND config_json->>'config_version' IS DISTINCT FROM 'model-config-v3')
        OR
        (plan_schema='profile-plan-v2'
         AND public.cr_model_config_v3_valid(config_json) IS TRUE)
    )
);

CREATE OR REPLACE FUNCTION public.cr_model_consent_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid; t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    b public.model_run_budgets%ROWTYPE; c public.model_run_consents%ROWTYPE;
    task_key uuid; run_key uuid; schema text; status text; digest text;
    consent_count integer; budget_count integer; operation_count integer;
    outbox_total integer; outbox_exact integer; pending_exact integer;
    confirmed_exact integer; rejected_exact integer; decision_total integer;
BEGIN
    w:=NEW.workspace_id;
    IF TG_TABLE_NAME='research_tasks' THEN
        task_key:=NEW.id;
    ELSIF TG_TABLE_NAME='research_runs' THEN
        task_key:=NEW.task_id; run_key:=NEW.id;
    ELSIF TG_TABLE_NAME='model_run_budgets' THEN
        task_key:=NEW.task_id; run_key:=NEW.run_id;
    ELSIF TG_TABLE_NAME='model_run_consents' THEN
        task_key:=NEW.task_id; run_key:=NEW.run_id;
    ELSIF TG_TABLE_NAME IN ('research_outbox_events','research_task_events') THEN
        task_key:=NEW.task_id; run_key:=NEW.run_id;
    END IF;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=task_key;
    IF t.id IS NULL THEN RETURN NULL; END IF;
    run_key:=coalesce(run_key,t.current_run_id);
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=run_key;
    IF r.id IS NULL THEN RETURN NULL; END IF;
    schema:=r.input_snapshot->>'schema_version';
    IF schema IS DISTINCT FROM 'profile-plan-v2' THEN RETURN NULL; END IF;
    IF public.cr_model_plan_valid(r.input_snapshot) IS NOT TRUE THEN
        RAISE EXCEPTION 'profile plan v2 invalid' USING ERRCODE='23514';
    END IF;
    status:=r.input_snapshot->'plan'->>'status';
    digest:=public.cr_model_plan_digest(r.input_snapshot);
    SELECT count(*) INTO budget_count FROM public.model_run_budgets
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    SELECT count(*) INTO consent_count FROM public.model_run_consents
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    SELECT count(*) INTO operation_count FROM public.tool_operations
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    SELECT count(*) INTO outbox_total FROM public.research_outbox_events
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id
          AND event_type='research.run';
    SELECT count(*) INTO outbox_exact FROM public.research_outbox_events o
        WHERE o.workspace_id=w AND o.task_id=t.id AND o.run_id=r.id
          AND o.event_type='research.run'
          AND o.payload IS NOT DISTINCT FROM jsonb_build_object(
              'workspace_id',w,'actor_id',t.owner_id,'task_id',t.id,
              'run_id',r.id,'generation',r.generation);
    SELECT count(*) INTO pending_exact FROM public.research_task_events e
        WHERE e.workspace_id=w AND e.task_id=t.id AND e.run_id=r.id
          AND e.event_type='plan_pending_confirmation'
          AND e.payload IS NOT DISTINCT FROM jsonb_build_object(
              'task_id',t.id,'run_id',r.id,
              'plan_revision',r.input_snapshot->'plan'->'revision',
              'plan_digest',digest,'status','pending_confirmation');
    SELECT count(*) INTO confirmed_exact FROM public.research_task_events e
        WHERE e.workspace_id=w AND e.task_id=t.id AND e.run_id=r.id
          AND e.event_type='plan_confirmed'
          AND e.payload IS NOT DISTINCT FROM jsonb_build_object(
              'task_id',t.id,'run_id',r.id,
              'plan_revision',r.input_snapshot->'plan'->'revision',
              'plan_digest',digest,'status','confirmed');
    SELECT count(*) INTO rejected_exact FROM public.research_task_events e
        WHERE e.workspace_id=w AND e.task_id=t.id AND e.run_id=r.id
          AND e.event_type='plan_rejected'
          AND e.payload IS NOT DISTINCT FROM jsonb_build_object(
              'task_id',t.id,'run_id',r.id,
              'plan_revision',r.input_snapshot->'plan'->'revision',
              'plan_digest',digest,'status','rejected');
    SELECT count(*) INTO decision_total FROM public.research_task_events e
        WHERE e.workspace_id=w AND e.task_id=t.id AND e.run_id=r.id
          AND e.event_type IN ('plan_confirmed','plan_rejected');
    IF status='pending_confirmation' THEN
        IF t.status<>'waiting_user' OR r.status<>'waiting_user'
           OR t.model_ledger_required OR r.model_ledger_required
           OR r.graph_version<>'research-v1'
           OR budget_count<>0 OR consent_count<>0 OR outbox_total<>0
           OR operation_count<>0 OR pending_exact<>1 OR decision_total<>0 THEN
            RAISE EXCEPTION 'pending profile plan mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF status='rejected' THEN
        IF t.status<>'cancelled' OR r.status<>'cancelled'
           OR t.model_ledger_required OR r.model_ledger_required
           OR r.graph_version<>'research-v1'
           OR budget_count<>0 OR consent_count<>0 OR outbox_total<>0
           OR operation_count<>0 OR rejected_exact<>1
           OR decision_total<>1 THEN
            RAISE EXCEPTION 'rejected profile plan mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF status='confirmed' THEN
        SELECT * INTO b FROM public.model_run_budgets
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
        SELECT * INTO c FROM public.model_run_consents
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
        IF t.current_run_id IS DISTINCT FROM r.id OR NOT t.model_ledger_required
           OR NOT r.model_ledger_required OR r.graph_version<>'research-model-v2'
           OR budget_count<>1 OR consent_count<>1 OR outbox_total<>1
           OR outbox_exact<>1 OR operation_count<>0
           OR confirmed_exact<>1 OR decision_total<>1 THEN
            RAISE EXCEPTION 'confirmed profile plan mismatch' USING ERRCODE='23514';
        END IF;
        IF b.account_id IS DISTINCT FROM c.account_id
           OR b.plan_revision IS DISTINCT FROM c.plan_revision
           OR b.plan_digest IS DISTINCT FROM c.plan_digest
           OR b.plan_digest IS DISTINCT FROM digest
           OR b.config_json IS DISTINCT FROM c.config_json
           OR b.config_sha256 IS DISTINCT FROM c.config_sha256
           OR c.pricing_sha256 IS DISTINCT FROM
              r.input_snapshot->'plan'->'model_consent'->'pricing'->>'pricing_sha256'
           OR c.authorization_digest IS DISTINCT FROM
              r.input_snapshot->'plan'->'model_consent'->'authorization'->>'authorization_digest'
           OR b.authorization_digest IS DISTINCT FROM c.authorization_digest
           OR c.consent_json IS DISTINCT FROM r.input_snapshot->'plan'->'model_consent'
           OR c.consent_sha256 IS DISTINCT FROM public.cr_model_json_sha(c.consent_json)
           OR c.confirmed_by IS DISTINCT FROM t.owner_id
           OR b.requests_committed<>0 OR b.input_tokens_committed<>0
           OR b.output_tokens_committed<>0 OR b.held_cost_micro<>0
           OR b.settled_cost_micro<>0 OR b.blocked OR b.breached THEN
            RAISE EXCEPTION 'confirmed profile consent mismatch' USING ERRCODE='23514';
        END IF;
    ELSE
        RAISE EXCEPTION 'profile plan status invalid' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION public.cr_model_decision_event_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE r public.research_runs%ROWTYPE; expected_event text; status text; digest text;
BEGIN
    IF TG_OP<>'INSERT' THEN
        SELECT * INTO r FROM public.research_runs
            WHERE workspace_id=OLD.workspace_id AND id=OLD.run_id;
        IF r.input_snapshot->>'schema_version'='profile-plan-v2' THEN
            RAISE EXCEPTION 'model decision event immutable' USING ERRCODE='23514';
        END IF;
        RETURN OLD;
    END IF;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=NEW.workspace_id AND id=NEW.run_id AND task_id=NEW.task_id;
    IF r.id IS NULL OR r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
       OR NEW.event_type NOT LIKE 'plan_%' THEN
        RETURN NEW;
    END IF;
    status:=r.input_snapshot->'plan'->>'status';
    digest:=public.cr_model_plan_digest(r.input_snapshot);
    expected_event:=CASE status
        WHEN 'pending_confirmation' THEN 'plan_pending_confirmation'
        WHEN 'confirmed' THEN 'plan_confirmed'
        WHEN 'rejected' THEN 'plan_rejected'
        ELSE NULL END;
    IF expected_event IS NULL OR NEW.event_type IS DISTINCT FROM expected_event
       OR NEW.payload IS DISTINCT FROM jsonb_build_object(
           'task_id',NEW.task_id,'run_id',NEW.run_id,
           'plan_revision',r.input_snapshot->'plan'->'revision',
           'plan_digest',digest,'status',status) THEN
        RAISE EXCEPTION 'model decision event mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.cr_model_outbox_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    expected_payload jsonb; task_key uuid; run_key uuid;
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN
        task_key:=OLD.task_id; run_key:=OLD.run_id;
    ELSE
        task_key:=NEW.task_id; run_key:=NEW.run_id;
    END IF;
    SELECT * INTO t FROM public.research_tasks
        WHERE workspace_id=OLD.workspace_id AND id=task_key;
    IF TG_OP='INSERT' THEN
        SELECT * INTO t FROM public.research_tasks
            WHERE workspace_id=NEW.workspace_id AND id=task_key;
    END IF;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=(CASE WHEN TG_OP='INSERT' THEN NEW.workspace_id ELSE OLD.workspace_id END)
          AND id=run_key AND task_id=task_key;
    IF r.id IS NULL OR r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2' THEN
        IF TG_OP='DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
    END IF;
    IF r.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed' THEN
        RAISE EXCEPTION 'model outbox requires confirmed plan' USING ERRCODE='23514';
    END IF;
    expected_payload:=jsonb_build_object(
        'workspace_id',t.workspace_id,'actor_id',t.owner_id,'task_id',t.id,
        'run_id',r.id,'generation',r.generation);
    IF TG_OP='INSERT' THEN
        IF NEW.event_type IS DISTINCT FROM 'research.run'
           OR NEW.payload IS DISTINCT FROM expected_payload THEN
            RAISE EXCEPTION 'model outbox binding mismatch' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    ELSIF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'model outbox immutable' USING ERRCODE='23514';
    END IF;
    IF (to_jsonb(NEW)-ARRAY['attempts','claim_owner','claim_until',
        'published_at','next_attempt_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD)-ARRAY['attempts','claim_owner','claim_until',
        'published_at','next_attempt_at'])
       OR NEW.attempts<OLD.attempts
       OR (OLD.published_at IS NOT NULL AND NEW.published_at IS NULL)
       OR NEW.payload IS DISTINCT FROM expected_payload THEN
        RAISE EXCEPTION 'model outbox history immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.cr_model_consent_deadline_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
    IF clock_timestamp()<NEW.valid_from OR clock_timestamp()>=NEW.expires_at THEN
        RAISE EXCEPTION 'model consent expired before commit' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_confirm_plan(
    task_key uuid, plan_revision integer, plan_digest text, decision text, config_value jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id();
    t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    a public.model_budget_accounts%ROWTYPE; c public.model_run_consents%ROWTYPE;
    snapshot jsonb; plan jsonb; consent jsonb; limits jsonb; pricing jsonb;
    quota jsonb; auth jsonb; price_payload jsonb; account_digest text;
    calculated_digest text; calculated_config text; authorizer uuid;
    principals uuid[]; principal uuid; reserve numeric; now_ts timestamptz;
    outbox_key uuid;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL THEN
        RAISE EXCEPTION 'model consent access denied' USING ERRCODE='42501';
    END IF;
    IF public.cr_model_consent_ready() IS NOT TRUE THEN
        RAISE EXCEPTION 'model consent schema not ready' USING ERRCODE='55000';
    END IF;
    IF task_key IS NULL OR plan_revision IS NULL OR plan_digest IS NULL
       OR plan_digest !~ '^[0-9a-f]{64}$'
       OR decision IS NULL OR decision NOT IN ('confirmed','rejected') THEN
        RAISE EXCEPTION 'model consent request invalid' USING ERRCODE='23514';
    END IF;
    SELECT * INTO t FROM public.research_tasks
        WHERE workspace_id=w AND id=task_key AND owner_id=actor;
    IF t.id IS NULL THEN
        RAISE EXCEPTION 'model consent task denied' USING ERRCODE='P0404';
    END IF;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=w AND id=t.current_run_id AND task_id=t.id;
    IF r.id IS NULL THEN
        RAISE EXCEPTION 'model consent run denied' USING ERRCODE='P0404';
    END IF;
    snapshot:=r.input_snapshot;
    IF snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
       OR public.cr_model_plan_valid(snapshot) IS NOT TRUE THEN
        RAISE EXCEPTION 'profile plan v2 invalid' USING ERRCODE='23514';
    END IF;
    calculated_digest:=public.cr_model_plan_digest(snapshot);
    plan:=snapshot->'plan';
    IF calculated_digest IS DISTINCT FROM plan_digest
       OR (plan->>'revision')::integer IS DISTINCT FROM plan_revision THEN
        RAISE EXCEPTION 'model plan version conflict' USING ERRCODE='P0409';
    END IF;
    IF decision='confirmed' AND plan->>'status'='pending_confirmation'
       AND public.cr_model_uuid_json(
           snapshot->'plan'->'model_consent'->'authorization'->'account_id') IS TRUE THEN
        SELECT account.authorized_by INTO authorizer
        FROM public.model_budget_accounts account
        WHERE account.workspace_id=w
          AND account.id=(
              snapshot->'plan'->'model_consent'->'authorization'->>'account_id')::uuid;
    END IF;
    principals:=ARRAY[actor];
    IF authorizer IS NOT NULL AND authorizer<>actor THEN
        principals:=array_append(principals,authorizer);
    END IF;
    SELECT array_agg(id ORDER BY id) INTO principals
    FROM (SELECT DISTINCT unnest(principals) AS id) principal_ids;
    FOR principal IN SELECT id FROM unnest(principals) ids(id) ORDER BY id LOOP
        PERFORM 1 FROM public.users
            WHERE id=principal AND status='active' FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'model consent user denied' USING ERRCODE='42501';
        END IF;
    END LOOP;
    FOR principal IN SELECT id FROM unnest(principals) ids(id) ORDER BY id LOOP
        PERFORM 1 FROM public.memberships
            WHERE workspace_id=w AND user_id=principal AND status='active' FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'model consent membership denied' USING ERRCODE='42501';
        END IF;
    END LOOP;
    PERFORM 1 FROM public.workspaces WHERE id=w AND status='active' FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model consent workspace denied' USING ERRCODE='42501';
    END IF;
    SELECT * INTO t FROM public.research_tasks
        WHERE workspace_id=w AND id=task_key AND owner_id=actor FOR UPDATE;
    IF t.id IS NULL THEN
        RAISE EXCEPTION 'model consent task denied' USING ERRCODE='P0404';
    END IF;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=w AND id=t.current_run_id AND task_id=t.id FOR UPDATE;
    IF r.id IS NULL THEN
        RAISE EXCEPTION 'model consent run denied' USING ERRCODE='P0404';
    END IF;
    snapshot:=r.input_snapshot;
    IF snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
       OR public.cr_model_plan_valid(snapshot) IS NOT TRUE THEN
        RAISE EXCEPTION 'profile plan v2 invalid' USING ERRCODE='23514';
    END IF;
    calculated_digest:=public.cr_model_plan_digest(snapshot);
    plan:=snapshot->'plan';
    IF calculated_digest IS DISTINCT FROM plan_digest
       OR (plan->>'revision')::integer IS DISTINCT FROM plan_revision THEN
        RAISE EXCEPTION 'model plan version conflict' USING ERRCODE='P0409';
    END IF;
    IF plan->>'status'='confirmed' THEN
        IF decision<>'confirmed' OR config_value IS NULL THEN
            RAISE EXCEPTION 'model plan decision conflict' USING ERRCODE='P0409';
        END IF;
        SELECT * INTO c FROM public.model_run_consents
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
        IF c.run_id IS NULL
           OR c.config_sha256 IS DISTINCT FROM public.cr_model_json_sha(config_value) THEN
            RAISE EXCEPTION 'model plan decision conflict' USING ERRCODE='P0409';
        END IF;
        SELECT id INTO outbox_key FROM public.research_outbox_events
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id
              AND event_type='research.run';
        RETURN jsonb_build_object('task_id',t.id,'run_id',r.id,'status','confirmed',
            'plan_revision',plan_revision,'plan_digest',plan_digest,'outbox_id',outbox_key);
    END IF;
    IF plan->>'status'='rejected' THEN
        IF decision<>'rejected' THEN
            RAISE EXCEPTION 'model plan decision conflict' USING ERRCODE='P0409';
        END IF;
        RETURN jsonb_build_object('task_id',t.id,'run_id',r.id,'status','rejected',
            'plan_revision',plan_revision,'plan_digest',plan_digest,'outbox_id',NULL);
    END IF;
    IF plan->>'status'<>'pending_confirmation' OR t.status<>'waiting_user'
       OR r.status<>'waiting_user' OR t.model_ledger_required
       OR r.model_ledger_required OR r.graph_version<>'research-v1' THEN
        RAISE EXCEPTION 'model plan decision conflict' USING ERRCODE='P0409';
    END IF;
    IF EXISTS (SELECT 1 FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id)
       OR EXISTS (SELECT 1 FROM public.model_run_consents WHERE workspace_id=w AND run_id=r.id)
       OR EXISTS (SELECT 1 FROM public.research_outbox_events
                  WHERE workspace_id=w AND run_id=r.id AND event_type='research.run')
       OR EXISTS (SELECT 1 FROM public.tool_operations WHERE workspace_id=w AND run_id=r.id) THEN
        RAISE EXCEPTION 'profile plan already consumed' USING ERRCODE='23514';
    END IF;
    IF decision='rejected' THEN
        now_ts:=clock_timestamp();
        snapshot:=jsonb_set(snapshot,'{plan,status}','"rejected"'::jsonb,false);
        UPDATE public.research_runs SET
            input_snapshot=snapshot,status='cancelled',finished_at=now_ts,
            error_code='plan_rejected'
        WHERE workspace_id=w AND id=r.id;
        UPDATE public.research_tasks SET
            status='cancelled',version=version+1,updated_at=now_ts
        WHERE workspace_id=w AND id=t.id;
        INSERT INTO public.research_task_events(
            workspace_id,task_id,seq,run_id,event_type,payload)
        SELECT w,t.id,coalesce(max(seq),0)+1,r.id,'plan_rejected',
            jsonb_build_object('task_id',t.id,'run_id',r.id,
                'plan_revision',plan_revision,'plan_digest',plan_digest,
                'status','rejected')
        FROM public.research_task_events WHERE workspace_id=w AND task_id=t.id;
        RETURN jsonb_build_object('task_id',t.id,'run_id',r.id,'status','rejected',
            'plan_revision',plan_revision,'plan_digest',plan_digest,'outbox_id',NULL);
    END IF;
    IF config_value IS NULL
       OR public.cr_model_config_v3_valid(config_value) IS NOT TRUE THEN
        RAISE EXCEPTION 'model config v3 invalid' USING ERRCODE='23514';
    END IF;
    consent:=plan->'model_consent';
    limits:=consent->'limits';
    pricing:=consent->'pricing';
    quota:=consent->'quota';
    auth:=consent->'authorization';
    calculated_config:=public.cr_model_json_sha(config_value);
    IF calculated_config IS DISTINCT FROM consent->>'config_digest'
       OR config_value->>'provider' IS DISTINCT FROM consent->'processing'->>'provider'
       OR config_value->>'model' IS DISTINCT FROM consent->'processing'->>'model'
       OR config_value->>'adapter_version' IS DISTINCT FROM
          consent->'processing'->>'adapter_version'
       OR config_value->>'report_schema' IS DISTINCT FROM
          consent->'processing'->>'report_schema'
       OR config_value->>'prompt_version' IS DISTINCT FROM
          consent->'processing'->>'prompt_sha256'
       OR config_value->>'schema_sha256' IS DISTINCT FROM
          consent->'processing'->>'tool_schema_sha256'
       OR config_value->>'payload_version' IS DISTINCT FROM
          consent->'processing'->>'payload_version'
       OR config_value->>'consent_version' IS DISTINCT FROM consent->>'consent_version'
       OR config_value->'data_categories' IS DISTINCT FROM consent->'data_categories'
       OR config_value->>'max_tokens' IS DISTINCT FROM limits->>'output_ceiling'
       OR config_value->>'max_request_bytes' IS DISTINCT FROM limits->>'payload_bytes'
       OR config_value->>'max_response_bytes' IS DISTINCT FROM limits->>'response_bytes'
       OR (config_value->>'total_timeout_ms')::numeric IS DISTINCT FROM
          (limits->>'network_deadline_seconds')::numeric*1000 THEN
        RAISE EXCEPTION 'model config projection mismatch' USING ERRCODE='23514';
    END IF;
    SELECT * INTO a FROM public.model_budget_accounts
        WHERE workspace_id=w AND id=(auth->>'account_id')::uuid FOR UPDATE;
    IF a.id IS NULL THEN
        RAISE EXCEPTION 'model account denied' USING ERRCODE='42501';
    END IF;
    PERFORM 1 FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id FOR UPDATE;
    IF FOUND THEN
        RAISE EXCEPTION 'profile plan already consumed' USING ERRCODE='23514';
    END IF;
    account_digest:=public.cr_model_authorization_digest(a);
    price_payload:=jsonb_build_object(
        'input_ceiling',limits->'input_ceiling',
        'output_ceiling',pricing->'billing_output_ceiling',
        'input_rate_micro',pricing->'input_micro_per_million',
        'output_rate_micro',pricing->'output_micro_per_million',
        'fixed_micro',pricing->'fixed_micro',
        'rounding',pricing->>'rounding_rule',
        'bounds_evidence_sha256',pricing->>'upper_bound_evidence_sha256');
    reserve:=ceil(((limits->>'input_ceiling')::numeric*
        (pricing->>'input_micro_per_million')::numeric+
        (limits->>'output_ceiling')::numeric*
        (pricing->>'output_micro_per_million')::numeric)/1000000)
        +(pricing->>'fixed_micro')::numeric;
    IF a.authorized_by IS DISTINCT FROM authorizer
       OR NOT a.enabled OR a.blocked OR a.breached
       OR a.owner_actor_id IS DISTINCT FROM actor
       OR a.authorization_version IS DISTINCT FROM auth->>'authorization_version'
       OR a.provider IS DISTINCT FROM consent->'processing'->>'provider'
       OR a.model IS DISTINCT FROM consent->'processing'->>'model'
       OR a.currency IS DISTINCT FROM pricing->>'currency'
       OR a.pricing_version IS DISTINCT FROM pricing->>'pricing_version'
       OR a.pricing_sha256 IS DISTINCT FROM pricing->>'pricing_sha256'
       OR a.pricing_json IS DISTINCT FROM price_payload
       OR a.pricing_sha256 IS DISTINCT FROM public.cr_model_json_sha(price_payload)
       OR account_digest IS DISTINCT FROM auth->>'authorization_digest'
       OR (auth->>'account_id')::uuid IS DISTINCT FROM a.id THEN
        RAISE EXCEPTION 'model account authorization denied' USING ERRCODE='42501';
    END IF;
    IF (quota->>'request_limit')::numeric>a.request_limit
       OR (quota->>'input_token_limit')::numeric>a.input_token_limit
       OR (quota->>'output_token_limit')::numeric>a.output_token_limit
       OR (quota->>'cost_limit_micro')::numeric>a.cost_limit_micro
       OR a.requests_committed::numeric+(quota->>'request_limit')::numeric>a.request_limit
       OR a.input_tokens_committed::numeric+(limits->>'input_ceiling')::numeric>
          a.input_token_limit
       OR a.output_tokens_committed::numeric+(limits->>'output_ceiling')::numeric>
          a.output_token_limit
       OR a.held_cost_micro::numeric+a.settled_cost_micro+reserve>a.cost_limit_micro THEN
        RAISE EXCEPTION 'model account cap exceeded' USING ERRCODE='54000';
    END IF;
    PERFORM 1 FROM public.memberships
        WHERE workspace_id=w AND user_id=a.authorized_by AND status='active';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model authorization member revoked' USING ERRCODE='42501';
    END IF;
    PERFORM 1 FROM public.users WHERE id=a.authorized_by AND status='active';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model authorization user revoked' USING ERRCODE='42501';
    END IF;
    now_ts:=clock_timestamp();
    IF now_ts>=public.cr_model_timestamp_json(consent->'expires_at')
       OR now_ts<public.cr_model_timestamp_json(consent->'valid_from')
       OR a.expires_at<=now_ts OR a.valid_from>now_ts THEN
        RAISE EXCEPTION 'model authorization expired' USING ERRCODE='42501';
    END IF;
    snapshot:=jsonb_set(snapshot,'{plan,status}','"confirmed"'::jsonb,false);
    UPDATE public.research_runs SET
        input_snapshot=snapshot,model_ledger_required=true,
        graph_version='research-model-v2',status='queued',finished_at=NULL,error_code=NULL
    WHERE workspace_id=w AND id=r.id;
    UPDATE public.research_tasks SET
        model_ledger_required=true,status='queued',version=version+1,updated_at=now_ts
    WHERE workspace_id=w AND id=t.id;
    INSERT INTO public.model_run_budgets(
        workspace_id,run_id,task_id,account_id,plan_schema,plan_revision,plan_digest,
        authorization_digest,authorized_by,authorized_at,config_json,config_sha256,
        request_limit,input_token_limit,output_token_limit,cost_limit_micro)
    VALUES(w,r.id,t.id,a.id,'profile-plan-v2',plan_revision,plan_digest,
        auth->>'authorization_digest',actor,now_ts,config_value,calculated_config,
        (quota->>'request_limit')::bigint,(quota->>'input_token_limit')::bigint,
        (quota->>'output_token_limit')::bigint,(quota->>'cost_limit_micro')::bigint);
    INSERT INTO public.model_run_consents(
        workspace_id,run_id,task_id,account_id,plan_revision,plan_digest,
        consent_version,consent_json,consent_sha256,config_json,config_sha256,
        pricing_sha256,authorization_digest,valid_from,expires_at,confirmed_by,confirmed_at)
    VALUES(w,r.id,t.id,a.id,plan_revision,plan_digest,'model-consent-v1',consent,
        public.cr_model_json_sha(consent),config_value,calculated_config,
        pricing->>'pricing_sha256',auth->>'authorization_digest',
        public.cr_model_timestamp_json(consent->'valid_from'),
        public.cr_model_timestamp_json(consent->'expires_at'),actor,now_ts);
    INSERT INTO public.research_task_events(
        workspace_id,task_id,seq,run_id,event_type,payload)
    SELECT w,t.id,coalesce(max(seq),0)+1,r.id,'plan_confirmed',
        jsonb_build_object('task_id',t.id,'run_id',r.id,
            'plan_revision',plan_revision,'plan_digest',plan_digest,
            'status','confirmed')
    FROM public.research_task_events WHERE workspace_id=w AND task_id=t.id;
    outbox_key:=gen_random_uuid();
    INSERT INTO public.research_outbox_events(
        id,workspace_id,task_id,run_id,event_type,payload)
    VALUES(outbox_key,w,t.id,r.id,'research.run',
        jsonb_build_object('workspace_id',w,'actor_id',actor,'task_id',t.id,
            'run_id',r.id,'generation',r.generation));
    RETURN jsonb_build_object('task_id',t.id,'run_id',r.id,'status','confirmed',
        'plan_revision',plan_revision,'plan_digest',plan_digest,'outbox_id',outbox_key);
END $$;

CREATE POLICY model_consent_authorizer_user_update ON public.users FOR UPDATE
    TO cr_model_consent_executor
    USING (status='active' AND EXISTS (
        SELECT 1 FROM public.memberships m
        WHERE m.workspace_id=public.cr_workspace_id()
          AND m.user_id=users.id AND m.status='active'))
    WITH CHECK (status='active' AND EXISTS (
        SELECT 1 FROM public.memberships m
        WHERE m.workspace_id=public.cr_workspace_id()
          AND m.user_id=users.id AND m.status='active'));
CREATE POLICY model_consent_authorizer_member_update ON public.memberships FOR UPDATE
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND status='active')
    WITH CHECK (workspace_id=public.cr_workspace_id() AND status='active');

CREATE TRIGGER model_consent_decision_guard
    BEFORE INSERT OR UPDATE OR DELETE ON public.research_task_events
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_decision_event_guard();
CREATE TRIGGER model_consent_outbox_guard
    BEFORE INSERT OR UPDATE OR DELETE ON public.research_outbox_events
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_outbox_guard();
CREATE CONSTRAINT TRIGGER model_consent_event_consistent
    AFTER INSERT OR UPDATE ON public.research_task_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_consent_consistent();
CREATE CONSTRAINT TRIGGER model_consent_deadline
    AFTER INSERT ON public.model_run_consents
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_consent_deadline_guard();

ALTER FUNCTION public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)
    OWNER TO cr_model_consent_executor;
REVOKE ALL ON FUNCTION public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_confirm_plan(
    uuid,integer,text,text,jsonb) TO cr_app;

REVOKE ALL ON FUNCTION public.cr_model_consent_ready(),
    public.cr_model_timestamp_json(jsonb),public.cr_model_plan_budget_json(jsonb),
    public.cr_model_profile_input_json(jsonb),public.cr_model_plan_content_json(jsonb),
    public.cr_model_config_v3_valid(jsonb),public.cr_model_consent_valid(jsonb),
    public.cr_model_plan_valid(jsonb),public.cr_model_consent_consistent(),
    public.cr_model_decision_event_guard(),public.cr_model_outbox_guard(),
    public.cr_model_consent_deadline_guard() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_consent_ready(),
    public.cr_model_timestamp_json(jsonb),public.cr_model_plan_budget_json(jsonb),
    public.cr_model_profile_input_json(jsonb),public.cr_model_plan_content_json(jsonb),
    public.cr_model_config_v3_valid(jsonb),public.cr_model_consent_valid(jsonb),
    public.cr_model_plan_valid(jsonb)
    TO cr_app,cr_model_ledger_executor,cr_model_consent_executor;

-- G1-A-U2: restricted profile-plan-v2 confirmation. Sending remains disabled.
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

CREATE FUNCTION public.cr_model_sha_json(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT coalesce(jsonb_typeof(value)='string'
        AND value #>> '{}' ~ '^[0-9a-f]{64}$',false)
$$;

CREATE FUNCTION public.cr_model_uuid_json(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT coalesce(jsonb_typeof(value)='string'
        AND value #>> '{}' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',false)
$$;

CREATE FUNCTION public.cr_model_version_json(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT coalesce(jsonb_typeof(value)='string'
        AND char_length(value #>> '{}') BETWEEN 1 AND 128
        AND btrim(value #>> '{}')=value #>> '{}',false)
$$;

CREATE FUNCTION public.cr_model_timestamp_json(value jsonb) RETURNS timestamptz
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE raw text;
BEGIN
    IF jsonb_typeof(value) IS DISTINCT FROM 'string' THEN
        RAISE EXCEPTION 'model timestamp invalid' USING ERRCODE='23514';
    END IF;
    raw:=value #>> '{}';
    IF raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' THEN
        RAISE EXCEPTION 'model timestamp invalid' USING ERRCODE='23514';
    END IF;
    BEGIN
        RETURN ((substr(raw,1,10))::date + (substr(raw,12,8))::time) AT TIME ZONE 'UTC';
    EXCEPTION WHEN others THEN
        RAISE EXCEPTION 'model timestamp invalid' USING ERRCODE='23514';
    END;
END $$;

CREATE FUNCTION public.cr_model_url_json(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE raw text; rest text; segment text;
BEGIN
    IF jsonb_typeof(value) IS DISTINCT FROM 'string' THEN RETURN false; END IF;
    raw:=value #>> '{}';
    IF octet_length(raw)<>char_length(raw) OR length(raw)>2048 THEN RETURN false; END IF;
    IF left(raw,57)<>'https://raw.githubusercontent.com/langchain-ai/langgraph/' THEN RETURN false; END IF;
    rest:=substr(raw,58);
    IF rest !~ '^[0-9a-f]{40}/.*\.md$' OR position('?' IN rest)>0
       OR position('#' IN rest)>0 OR position('\' IN rest)>0 OR position('%' IN rest)>0
       OR rest ~ '[[:space:][:cntrl:]]' THEN RETURN false; END IF;
    rest:=substr(rest,42);
    FOREACH segment IN ARRAY string_to_array(rest,'/') LOOP
        IF segment='' OR segment IN ('.','..')
           OR segment !~ '^[A-Za-z0-9._~-]+$' THEN RETURN false; END IF;
    END LOOP;
    RETURN true;
END $$;

CREATE FUNCTION public.cr_model_urls_json(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE item jsonb; seen text[]:='{}';
BEGIN
    IF jsonb_typeof(value) IS DISTINCT FROM 'array'
       OR jsonb_array_length(value) NOT BETWEEN 1 AND 3 THEN RETURN false; END IF;
    FOR item IN SELECT entry FROM jsonb_array_elements(value) e(entry) LOOP
        IF NOT public.cr_model_url_json(item) OR (item #>> '{}')=ANY(seen) THEN RETURN false; END IF;
        seen:=array_append(seen,item #>> '{}');
    END LOOP;
    RETURN true;
END $$;

CREATE FUNCTION public.cr_model_question_list(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT CASE
        WHEN jsonb_typeof(value) IS DISTINCT FROM 'array' THEN false
        ELSE (
            jsonb_array_length(value) BETWEEN 1 AND 8
            AND NOT EXISTS (
                SELECT 1 FROM jsonb_array_elements(value) q(item)
                WHERE jsonb_typeof(q.item) IS DISTINCT FROM 'string'
                   OR char_length(q.item #>> '{}') NOT BETWEEN 1 AND 500
                   OR btrim(q.item #>> '{}')<>q.item #>> '{}'
            )
        )
    END
$$;

CREATE FUNCTION public.cr_model_plan_budget_json(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_keys(value,ARRAY['max_rounds','max_results','timeout_seconds'])
        AND public.cr_model_uint(value->'max_rounds',1,1)
        AND public.cr_model_uint(value->'max_results',1,10)
        AND public.cr_model_uint(value->'timeout_seconds',1,1200)
$$;

CREATE FUNCTION public.cr_model_profile_input_json(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE item jsonb; excerpt jsonb; statement text;
BEGIN
    IF NOT public.cr_model_keys(value,ARRAY['goal','profile','job','source_urls','budget']) THEN
        RETURN false;
    END IF;
    IF jsonb_typeof(value->'goal') IS DISTINCT FROM 'string'
       OR char_length(value->>'goal') NOT BETWEEN 1 AND 4000
       OR btrim(value->>'goal')<>value->>'goal' THEN RETURN false; END IF;
    IF jsonb_typeof(value->'profile') IS DISTINCT FROM 'array'
       OR jsonb_array_length(value->'profile') NOT BETWEEN 1 AND 12 THEN RETURN false; END IF;
    FOR item IN SELECT entry FROM jsonb_array_elements(value->'profile') p(entry) LOOP
        IF NOT public.cr_model_keys(item,ARRAY['statement','evidence_status','excerpt']) THEN
            RETURN false;
        END IF;
        statement:=item->>'statement';
        IF jsonb_typeof(item->'statement') IS DISTINCT FROM 'string'
           OR char_length(statement) NOT BETWEEN 1 AND 500 OR btrim(statement)<>statement
           OR item->>'evidence_status' NOT IN ('self_reported','insufficient') THEN
            RETURN false;
        END IF;
        excerpt:=item->'excerpt';
        IF jsonb_typeof(excerpt) IS DISTINCT FROM 'null' THEN
            IF jsonb_typeof(excerpt) IS DISTINCT FROM 'string'
               OR char_length(excerpt #>> '{}') NOT BETWEEN 1 AND 1000
               OR btrim(excerpt #>> '{}')<>excerpt #>> '{}'
               OR position(statement IN excerpt #>> '{}')=0 THEN RETURN false; END IF;
        END IF;
    END LOOP;
    IF NOT public.cr_model_keys(value->'job',ARRAY['title','text','origin'])
       OR jsonb_typeof(value->'job'->'title') IS DISTINCT FROM 'string'
       OR jsonb_typeof(value->'job'->'text') IS DISTINCT FROM 'string'
       OR char_length(value->'job'->>'title') NOT BETWEEN 1 AND 120
       OR char_length(value->'job'->>'text') NOT BETWEEN 1 AND 12000
       OR btrim(value->'job'->>'title')<>value->'job'->>'title'
       OR btrim(value->'job'->>'text')<>value->'job'->>'text'
       OR value->'job'->>'origin' IS DISTINCT FROM 'user_pasted_text' THEN
        RETURN false;
    END IF;
    RETURN public.cr_model_urls_json(value->'source_urls')
       AND public.cr_model_plan_budget_json(value->'budget');
END $$;

CREATE FUNCTION public.cr_model_plan_content_json(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_keys(value,ARRAY['research_questions','gap_questions','source_urls','budget'])
        AND public.cr_model_question_list(value->'research_questions')
        AND public.cr_model_question_list(value->'gap_questions')
        AND public.cr_model_urls_json(value->'source_urls')
        AND public.cr_model_plan_budget_json(value->'budget')
$$;

CREATE FUNCTION public.cr_model_config_v3_valid(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_keys(value,ARRAY['config_version','provider','model',
        'adapter_version','report_schema','prompt_version','schema_sha256','thinking',
        'max_tokens','max_request_bytes','max_response_bytes','total_timeout_ms',
        'connect_timeout_ms','io_timeout_ms','max_evidence','max_evidence_bytes',
        'max_total_evidence_bytes','allow_network','max_requests','max_input_bytes',
        'max_output_tokens','payload_version','payload_builder_sha256','consent_version',
        'data_categories'])
    AND value->>'config_version'='model-config-v3'
    AND value->>'provider'='deepseek' AND value->>'model'='deepseek-flash'
    AND value->>'adapter_version'='deepseek-strict-profile-report-v2'
    AND value->>'report_schema'='research-report-v1'
    AND value->>'thinking'='disabled'
    AND public.cr_model_sha_json(value->'prompt_version')
    AND public.cr_model_sha_json(value->'schema_sha256')
    AND public.cr_model_sha_json(value->'payload_builder_sha256')
    AND value->>'payload_version'='profile-report-payload-v2'
    AND value->>'consent_version'='model-consent-v1'
    AND jsonb_typeof(value->'allow_network')='boolean' AND value->'allow_network'='false'::jsonb
    AND public.cr_model_uint(value->'max_tokens',1,4096)
    AND public.cr_model_uint(value->'max_request_bytes',1024,131072)
    AND public.cr_model_uint(value->'max_response_bytes',1024,262144)
    AND public.cr_model_uint(value->'total_timeout_ms',1000,60000)
    AND (value->>'total_timeout_ms')::numeric % 1000 = 0
    AND public.cr_model_uint(value->'connect_timeout_ms',1,10000)
    AND public.cr_model_uint(value->'io_timeout_ms',1,30000)
    AND public.cr_model_uint(value->'max_evidence',1,20)
    AND public.cr_model_uint(value->'max_evidence_bytes',1,16000)
    AND public.cr_model_uint(value->'max_total_evidence_bytes',1,64000)
    AND public.cr_model_uint(value->'max_requests',1,1)
    AND public.cr_model_uint(value->'max_input_bytes',1,131072)
    AND public.cr_model_uint(value->'max_output_tokens',1,4096)
    AND value->>'max_output_tokens'=value->>'max_tokens'
    AND value->>'max_input_bytes'=value->>'max_request_bytes'
    AND (value->>'connect_timeout_ms')::numeric<=(value->>'total_timeout_ms')::numeric
    AND (value->>'io_timeout_ms')::numeric<=(value->>'total_timeout_ms')::numeric
    AND value->'data_categories'=jsonb_build_array('profile_facts','job_description',
        'research_questions','sealed_source_evidence')
$$;

CREATE FUNCTION public.cr_model_consent_valid(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE p jsonb; limits jsonb; pricing jsonb; auth jsonb; quota jsonb;
    price_payload jsonb; reserved numeric;
BEGIN
    IF NOT public.cr_model_keys(value,ARRAY['consent_version','purpose','data_categories',
        'processing','limits','pricing','authorization','quota','valid_from','expires_at',
        'config_digest']) THEN RETURN false; END IF;
    IF value->>'consent_version' IS DISTINCT FROM 'model-consent-v1'
       OR value->>'purpose' IS DISTINCT FROM 'bounded_job_report'
       OR NOT public.cr_model_sha_json(value->'config_digest')
       OR value->'data_categories' IS DISTINCT FROM jsonb_build_array('profile_facts',
          'job_description','research_questions','sealed_source_evidence') THEN
        RETURN false;
    END IF;
    p:=value->'processing';
    IF NOT public.cr_model_keys(p,ARRAY['provider','model','endpoint_id','graph_version',
        'payload_version','adapter_version','prompt_sha256','tool_schema_sha256','report_schema'])
       OR p->>'provider' IS DISTINCT FROM 'deepseek'
       OR p->>'model' IS DISTINCT FROM 'deepseek-flash'
       OR p->>'endpoint_id' IS DISTINCT FROM 'deepseek-beta-chat-completions'
       OR p->>'graph_version' IS DISTINCT FROM 'research-model-v2'
       OR p->>'payload_version' IS DISTINCT FROM 'profile-report-payload-v2'
       OR p->>'adapter_version' IS DISTINCT FROM 'deepseek-strict-profile-report-v2'
       OR p->>'report_schema' IS DISTINCT FROM 'research-report-v1'
       OR NOT public.cr_model_sha_json(p->'prompt_sha256')
       OR NOT public.cr_model_sha_json(p->'tool_schema_sha256') THEN RETURN false; END IF;
    limits:=value->'limits';
    IF NOT public.cr_model_keys(limits,ARRAY['request_limit','input_ceiling','output_ceiling',
        'payload_bytes','response_bytes','network_deadline_seconds'])
       OR NOT public.cr_model_uint(limits->'request_limit',1,1)
       OR NOT public.cr_model_uint(limits->'input_ceiling',1,9223372036854775807)
       OR NOT public.cr_model_uint(limits->'output_ceiling',1,4096)
       OR NOT public.cr_model_uint(limits->'payload_bytes',1024,131072)
       OR NOT public.cr_model_uint(limits->'response_bytes',1024,262144)
       OR NOT public.cr_model_uint(limits->'network_deadline_seconds',1,60) THEN RETURN false; END IF;
    pricing:=value->'pricing';
    IF NOT public.cr_model_keys(pricing,ARRAY['pricing_version','pricing_sha256','currency',
        'input_micro_per_million','output_micro_per_million','fixed_micro','rounding_rule',
        'upper_bound_evidence_sha256','billing_output_ceiling'])
       OR NOT public.cr_model_version_json(pricing->'pricing_version')
       OR NOT public.cr_model_sha_json(pricing->'pricing_sha256')
       OR NOT public.cr_model_sha_json(pricing->'upper_bound_evidence_sha256')
       OR pricing->>'currency' IS DISTINCT FROM 'CNY'
       OR NOT public.cr_model_uint(pricing->'input_micro_per_million',1,9223372036854775807)
       OR NOT public.cr_model_uint(pricing->'output_micro_per_million',1,9223372036854775807)
       OR NOT public.cr_model_uint(pricing->'fixed_micro',0,9223372036854775807)
       OR pricing->>'rounding_rule' IS DISTINCT FROM 'ceil_total_v1'
       OR NOT public.cr_model_uint(pricing->'billing_output_ceiling',1,4096)
       OR (limits->>'output_ceiling')::numeric>(pricing->>'billing_output_ceiling')::numeric THEN
        RETURN false;
    END IF;
    price_payload:=jsonb_build_object(
        'input_ceiling',(limits->'input_ceiling'),
        'output_ceiling',(pricing->'billing_output_ceiling'),
        'input_rate_micro',(pricing->'input_micro_per_million'),
        'output_rate_micro',(pricing->'output_micro_per_million'),
        'fixed_micro',(pricing->'fixed_micro'),
        'rounding',(pricing->>'rounding_rule'),
        'bounds_evidence_sha256',(pricing->>'upper_bound_evidence_sha256'));
    IF NOT public.cr_model_price_valid(price_payload)
       OR public.cr_model_json_sha(price_payload) IS DISTINCT FROM pricing->>'pricing_sha256' THEN
        RETURN false;
    END IF;
    auth:=value->'authorization';
    IF NOT public.cr_model_keys(auth,ARRAY['account_id','authorization_version',
        'authorization_digest'])
       OR NOT public.cr_model_uuid_json(auth->'account_id')
       OR NOT public.cr_model_version_json(auth->'authorization_version')
       OR NOT public.cr_model_sha_json(auth->'authorization_digest') THEN RETURN false; END IF;
    quota:=value->'quota';
    IF NOT public.cr_model_keys(quota,ARRAY['request_limit','input_token_limit',
        'output_token_limit','cost_limit_micro'])
       OR NOT public.cr_model_uint(quota->'request_limit',1,1)
       OR NOT public.cr_model_uint(quota->'input_token_limit',1,9223372036854775807)
       OR NOT public.cr_model_uint(quota->'output_token_limit',1,9223372036854775807)
       OR NOT public.cr_model_uint(quota->'cost_limit_micro',1,9223372036854775807)
       OR (quota->>'input_token_limit')::numeric<(limits->>'input_ceiling')::numeric
       OR (quota->>'output_token_limit')::numeric<(limits->>'output_ceiling')::numeric THEN
        RETURN false;
    END IF;
    reserved:=ceil(((limits->>'input_ceiling')::numeric*
        (pricing->>'input_micro_per_million')::numeric+
        (limits->>'output_ceiling')::numeric*
        (pricing->>'output_micro_per_million')::numeric)/1000000)
        +(pricing->>'fixed_micro')::numeric;
    IF reserved<0 OR reserved>9223372036854775807
       OR (quota->>'cost_limit_micro')::numeric<reserved THEN RETURN false; END IF;
    BEGIN
        IF public.cr_model_timestamp_json(value->'valid_from')>=
           public.cr_model_timestamp_json(value->'expires_at') THEN RETURN false; END IF;
    EXCEPTION WHEN others THEN RETURN false; END;
    RETURN true;
END $$;

CREATE FUNCTION public.cr_model_plan_valid(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
BEGIN
    IF NOT public.cr_model_keys(value,ARRAY['schema_version','request','plan'])
       OR value->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
       OR NOT public.cr_model_profile_input_json(value->'request')
       OR NOT public.cr_model_keys(value->'plan',ARRAY['revision','status','content','model_consent'])
       OR NOT public.cr_model_uint(value->'plan'->'revision',1,20)
       OR value->'plan'->>'status' NOT IN ('pending_confirmation','confirmed','rejected')
       OR NOT public.cr_model_plan_content_json(value->'plan'->'content')
       OR NOT public.cr_model_consent_valid(value->'plan'->'model_consent') THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

CREATE FUNCTION public.cr_model_plan_payload(snapshot jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT CASE WHEN snapshot->>'schema_version'='profile-plan-v2'
        THEN jsonb_build_object(
            'schema_version',snapshot->'schema_version',
            'request',snapshot->'request',
            'revision',snapshot->'plan'->'revision',
            'content',snapshot->'plan'->'content',
            'model_consent',snapshot->'plan'->'model_consent')
        ELSE jsonb_build_object(
            'request',snapshot->'request',
            'revision',snapshot->'plan'->'revision',
            'content',snapshot->'plan'->'content')
        END
$$;

CREATE FUNCTION public.cr_model_plan_digest(snapshot jsonb) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_json_sha(public.cr_model_plan_payload(snapshot))
$$;

CREATE FUNCTION public.cr_model_authorization_digest(a public.model_budget_accounts)
RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_json_sha(jsonb_build_object(
        'id',a.id,
        'owner_actor_id',a.owner_actor_id,
        'authorized_by',a.authorized_by,
        'authorization_version',a.authorization_version,
        'authorization_evidence_sha256',a.authorization_evidence_sha256,
        'provider',a.provider,
        'model',a.model,
        'currency',a.currency,
        'pricing_version',a.pricing_version,
        'pricing_sha256',a.pricing_sha256,
        'request_limit',a.request_limit,
        'input_token_limit',a.input_token_limit,
        'output_token_limit',a.output_token_limit,
        'cost_limit_micro',a.cost_limit_micro,
        'valid_from',to_char(a.valid_from AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
        'expires_at',to_char(a.expires_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
        'authorized_at',to_char(a.authorized_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')))
$$;

CREATE TABLE public.model_run_consents (
    workspace_id uuid NOT NULL,
    run_id uuid NOT NULL,
    task_id uuid NOT NULL,
    account_id uuid NOT NULL,
    plan_revision integer NOT NULL,
    plan_digest varchar(64) NOT NULL,
    consent_version varchar(64) NOT NULL,
    consent_json jsonb NOT NULL,
    consent_sha256 varchar(64) NOT NULL,
    config_json jsonb NOT NULL,
    config_sha256 varchar(64) NOT NULL,
    pricing_sha256 varchar(64) NOT NULL,
    authorization_digest varchar(64) NOT NULL,
    valid_from timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    confirmed_by uuid NOT NULL,
    confirmed_at timestamptz NOT NULL,
    CONSTRAINT pk_model_run_consents PRIMARY KEY(workspace_id,run_id),
    CONSTRAINT uq_model_run_consents_task UNIQUE(workspace_id,task_id,run_id),
    CONSTRAINT fk_model_consent_run FOREIGN KEY(workspace_id,task_id,run_id)
        REFERENCES research_runs(workspace_id,task_id,id),
    CONSTRAINT fk_model_consent_budget FOREIGN KEY(workspace_id,run_id,account_id)
        REFERENCES model_run_budgets(workspace_id,run_id,account_id),
    CONSTRAINT fk_model_consent_member FOREIGN KEY(workspace_id,confirmed_by)
        REFERENCES memberships(workspace_id,user_id),
    CONSTRAINT fk_model_consent_workspace FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
    CONSTRAINT ck_model_consent CHECK (
        plan_revision BETWEEN 1 AND 20 AND consent_version='model-consent-v1'
        AND consent_sha256=public.cr_model_json_sha(consent_json)
        AND public.cr_model_consent_valid(consent_json)
        AND config_sha256=public.cr_model_json_sha(config_json)
        AND public.cr_model_config_v3_valid(config_json)
        AND expires_at>valid_from AND confirmed_at>=valid_from AND confirmed_at<expires_at
    )
);

ALTER TABLE public.model_run_budgets DROP CONSTRAINT ck_model_run_config;
ALTER TABLE public.model_run_budgets ADD CONSTRAINT ck_model_run_config CHECK (
    plan_revision BETWEEN 1 AND 20
    AND plan_digest ~ '^[0-9a-f]{64}$'
    AND authorization_digest ~ '^[0-9a-f]{64}$'
    AND config_sha256=public.cr_model_json_sha(config_json)
    AND (
        (plan_schema='profile-plan-v1' AND public.cr_model_config_valid(config_json)
         AND config_json->>'config_version' IS DISTINCT FROM 'model-config-v3')
        OR
        (plan_schema='profile-plan-v2' AND public.cr_model_config_v3_valid(config_json))
    )
);

CREATE OR REPLACE FUNCTION public.cr_model_ledger_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid := NEW.workspace_id; a public.model_budget_accounts%ROWTYPE; b record; o record; usage_row record; at record;
    totals record; task_rec record; run_rec record; approval_op record; approval_account record;
    evidence_row record; evidence_state record; payload jsonb;
BEGIN
    FOR a IN SELECT * FROM public.model_budget_accounts WHERE workspace_id=w LOOP
        SELECT coalesce(sum(request_units),0) req, coalesce(sum(reserved_input_tokens),0) inp,
            coalesce(sum(reserved_output_tokens),0) outp, coalesce(sum(held_cost_micro),0) held,
            coalesce(sum(settled_cost_micro),0) settled INTO totals
        FROM public.usage_ledger WHERE workspace_id=w AND account_id=a.id;
        IF (a.requests_committed,a.input_tokens_committed,a.output_tokens_committed,
            a.held_cost_micro,a.settled_cost_micro)
            IS DISTINCT FROM (totals.req,totals.inp,totals.outp,totals.held,totals.settled) THEN
            RAISE EXCEPTION 'model account totals mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR b IN SELECT * FROM public.model_run_budgets WHERE workspace_id=w LOOP
        SELECT * INTO a FROM public.model_budget_accounts WHERE workspace_id=w AND id=b.account_id;
        SELECT * INTO task_rec FROM public.research_tasks WHERE workspace_id=w AND id=b.task_id;
        SELECT * INTO run_rec FROM public.research_runs WHERE workspace_id=w AND id=b.run_id;
        IF a.id IS NULL OR task_rec.id IS NULL OR run_rec.id IS NULL
           OR NOT task_rec.model_ledger_required OR NOT run_rec.model_ledger_required
           OR task_rec.owner_id<>a.owner_actor_id
           OR task_rec.owner_id<>b.authorized_by
           OR (b.plan_schema='profile-plan-v1' AND a.authorized_by<>task_rec.owner_id)
           OR b.plan_schema IS DISTINCT FROM run_rec.input_snapshot->>'schema_version'
           OR run_rec.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed'
           OR b.plan_revision::text IS DISTINCT FROM run_rec.input_snapshot->'plan'->>'revision'
           OR b.plan_digest IS DISTINCT FROM public.cr_model_plan_digest(run_rec.input_snapshot)
           OR b.request_limit>a.request_limit OR b.input_token_limit>a.input_token_limit
           OR b.output_token_limit>a.output_token_limit OR b.cost_limit_micro>a.cost_limit_micro
           OR b.authorized_at>a.expires_at OR b.authorized_at<a.valid_from
           OR (b.config_json->>'max_tokens')::numeric>(a.pricing_json->>'output_ceiling')::numeric
           OR (b.plan_schema='profile-plan-v2' AND
               b.authorization_digest IS DISTINCT FROM public.cr_model_authorization_digest(a)) THEN
            RAISE EXCEPTION 'model budget binding mismatch' USING ERRCODE='23514';
        END IF;
        SELECT coalesce(sum(ul.request_units),0) req,
            coalesce(sum(ul.reserved_input_tokens),0) inp,
            coalesce(sum(ul.reserved_output_tokens),0) outp,
            coalesce(sum(ul.held_cost_micro),0) held,
            coalesce(sum(ul.settled_cost_micro),0) settled INTO totals
        FROM public.usage_ledger ul JOIN public.tool_operations x
          ON x.workspace_id=ul.workspace_id AND x.id=ul.operation_id
        WHERE x.workspace_id=w AND x.run_id=b.run_id;
        IF (b.requests_committed,b.input_tokens_committed,b.output_tokens_committed,
            b.held_cost_micro,b.settled_cost_micro)
            IS DISTINCT FROM (totals.req,totals.inp,totals.outp,totals.held,totals.settled) THEN
            RAISE EXCEPTION 'model run totals mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR o IN SELECT * FROM public.tool_operations WHERE workspace_id=w LOOP
        SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=o.run_id;
        SELECT * INTO task_rec FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id;
        SELECT * INTO run_rec FROM public.research_runs WHERE workspace_id=w AND id=o.run_id;
        SELECT coalesce(jsonb_agg(jsonb_build_object(
            'ordinal',ordinal,'evidence_id',evidence_id,'source_id',source_id,
            'source_version_id',source_version_id,'chunk_id',chunk_id,
            'source_sha256',source_sha256,'manifest_sha256',manifest_sha256,
            'chunk_sha256',chunk_sha256,'locator_sha256',locator_sha256,
            'locator_json',locator_json) ORDER BY ordinal),'[]'::jsonb)
            INTO payload FROM public.tool_operation_evidence
            WHERE workspace_id=w AND operation_id=o.id;
        IF b.run_id IS NULL OR run_rec.graph_version<>'research-model-v2'
           OR o.plan_revision IS DISTINCT FROM b.plan_revision
           OR o.plan_digest IS DISTINCT FROM b.plan_digest
           OR o.config_sha256 IS DISTINCT FROM b.config_sha256
           OR o.binding_json->>'version' IS DISTINCT FROM 'model-binding-v1'
           OR o.binding_json->>'workspace_id' IS DISTINCT FROM w::text
           OR o.binding_json->>'task_id' IS DISTINCT FROM o.task_id::text
           OR o.binding_json->>'run_id' IS DISTINCT FROM o.run_id::text
           OR o.binding_json->>'account_id' IS DISTINCT FROM o.account_id::text
           OR o.binding_json->>'goal_sha256' IS DISTINCT FROM
              encode(sha256(convert_to(task_rec.goal,'UTF8')),'hex')
           OR o.binding_json->>'plan_revision' IS DISTINCT FROM o.plan_revision::text
           OR o.binding_json->>'plan_digest' IS DISTINCT FROM o.plan_digest
           OR o.binding_json->>'config_sha256' IS DISTINCT FROM o.config_sha256
           OR o.binding_json->>'payload_sha256' IS DISTINCT FROM o.payload_sha256
           OR o.binding_json->>'evidence_sha256' IS DISTINCT FROM public.cr_model_json_sha(payload)
           OR o.binding_json->>'provider' IS DISTINCT FROM o.provider
           OR o.binding_json->>'model' IS DISTINCT FROM o.model
           OR o.binding_json->>'endpoint' IS DISTINCT FROM 'deepseek-beta-chat-completions'
           OR o.binding_json->>'graph_version' IS DISTINCT FROM run_rec.graph_version THEN
            RAISE EXCEPTION 'model operation binding mismatch' USING ERRCODE='23514';
        END IF;
        SELECT * INTO at FROM public.tool_attempts
            WHERE workspace_id=w AND operation_id=o.id;
        SELECT * INTO usage_row FROM public.usage_ledger
            WHERE workspace_id=w AND operation_id=o.id;
        IF o.status='PREPARED' AND
           (at.operation_id IS NOT NULL OR usage_row.operation_id IS NOT NULL) THEN
            RAISE EXCEPTION 'prepared operation has consumption' USING ERRCODE='23514';
        END IF;
        IF o.status IN ('STARTED','SUCCEEDED','FAILED','UNKNOWN')
           AND (at.operation_id IS NULL OR usage_row.operation_id IS NULL) THEN
            RAISE EXCEPTION 'operation state missing attempt or usage' USING ERRCODE='23514';
        END IF;
        IF o.status='STARTED' AND
           (at.status<>'STARTED' OR usage_row.cost_status<>'RESERVED') THEN
            RAISE EXCEPTION 'started operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='SUCCEEDED' AND
           (at.status<>'SUCCEEDED' OR usage_row.cost_status NOT IN ('REPORTED','UNKNOWN')) THEN
            RAISE EXCEPTION 'succeeded operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='FAILED' AND at.status<>'FAILED' THEN
            RAISE EXCEPTION 'failed operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='UNKNOWN' AND
           (at.status<>'UNKNOWN' OR usage_row.cost_status<>'UNKNOWN') THEN
            RAISE EXCEPTION 'unknown operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status<>'PREPARED' AND o.operation_config_json IS NULL THEN
            RAISE EXCEPTION 'runtime operation config missing' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR evidence_row IN SELECT * FROM public.tool_operation_evidence WHERE workspace_id=w
        AND TG_TABLE_NAME='tool_operation_evidence'
        AND operation_id=(to_jsonb(NEW)->>'operation_id')::uuid
        AND ordinal=(to_jsonb(NEW)->>'ordinal')::integer LOOP
        SELECT v.content_hash,v.manifest_sha256,v.storage_format,v.index_status,
            c.content_hash chunk_hash,c.locator_json,src.status source_status
            INTO evidence_state FROM public.source_versions v
        JOIN public.chunks c ON c.workspace_id=v.workspace_id
          AND c.source_version_id=v.id
        JOIN public.sources src ON src.workspace_id=v.workspace_id AND src.id=v.source_id
        WHERE v.workspace_id=w AND v.id=evidence_row.source_version_id
          AND v.source_id=evidence_row.source_id AND c.id=evidence_row.chunk_id;
        IF evidence_state IS NULL OR evidence_state.storage_format<>'sha256-v1'
           OR evidence_state.index_status<>'ready' OR evidence_state.source_status<>'active'
           OR evidence_state.content_hash<>evidence_row.source_sha256
           OR evidence_state.manifest_sha256 IS DISTINCT FROM evidence_row.manifest_sha256
           OR evidence_state.chunk_hash<>evidence_row.chunk_sha256
           OR evidence_state.locator_json<>evidence_row.locator_json THEN
            RAISE EXCEPTION 'model evidence binding mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR evidence_row IN SELECT ap.* FROM public.approvals ap WHERE ap.workspace_id=w LOOP
        SELECT * INTO approval_op FROM public.tool_operations
            WHERE workspace_id=w AND id=evidence_row.operation_id;
        SELECT * INTO approval_account FROM public.model_budget_accounts
            WHERE workspace_id=w AND id=evidence_row.account_id;
        IF (evidence_row.binding_sha256,evidence_row.payload_sha256,
            evidence_row.plan_digest,evidence_row.operation_version,
            evidence_row.pricing_sha256,evidence_row.actor_id)
           IS DISTINCT FROM (approval_op.binding_sha256,approval_op.payload_sha256,
                approval_op.plan_digest,approval_op.version,
                approval_account.pricing_sha256,approval_account.owner_actor_id) THEN
            RAISE EXCEPTION 'model approval binding mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    IF EXISTS (
        SELECT 1 FROM public.research_runs r JOIN public.research_tasks t
          ON t.workspace_id=r.workspace_id AND t.id=r.task_id
        WHERE r.workspace_id=w AND r.model_ledger_required
          AND NOT EXISTS (SELECT 1 FROM public.model_run_budgets rb
                          WHERE rb.workspace_id=w AND rb.run_id=r.id)
    ) OR EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=w AND t.model_ledger_required
          AND NOT EXISTS (SELECT 1 FROM public.model_run_budgets rb
                          WHERE rb.workspace_id=w AND rb.task_id=t.id
                            AND rb.run_id=t.current_run_id)
    ) THEN
        RAISE EXCEPTION 'model flags require matching budget' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION public.cr_model_consent_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid; t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    b public.model_run_budgets%ROWTYPE; c public.model_run_consents%ROWTYPE;
    task_key uuid; run_key uuid; schema text; status text; consent_count integer;
    budget_count integer; outbox_count integer; operation_count integer;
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
    ELSIF TG_TABLE_NAME='research_outbox_events' THEN
        task_key:=NEW.task_id; run_key:=NEW.run_id;
    END IF;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=task_key;
    IF t.id IS NULL THEN RETURN NULL; END IF;
    run_key:=coalesce(run_key,t.current_run_id);
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=run_key;
    IF r.id IS NULL THEN RETURN NULL; END IF;
    schema:=r.input_snapshot->>'schema_version';
    status:=r.input_snapshot->'plan'->>'status';
    IF schema IS DISTINCT FROM 'profile-plan-v2' THEN RETURN NULL; END IF;
    IF NOT public.cr_model_plan_valid(r.input_snapshot) THEN
        RAISE EXCEPTION 'profile plan v2 invalid' USING ERRCODE='23514';
    END IF;
    SELECT count(*) INTO budget_count FROM public.model_run_budgets
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    SELECT count(*) INTO consent_count FROM public.model_run_consents
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    SELECT count(*) INTO outbox_count FROM public.research_outbox_events
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id
          AND event_type='research.run';
    SELECT count(*) INTO operation_count FROM public.tool_operations
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    IF status='pending_confirmation' THEN
        IF t.status<>'waiting_user' OR r.status<>'waiting_user'
           OR t.model_ledger_required OR r.model_ledger_required
           OR r.graph_version<>'research-v1'
           OR budget_count<>0 OR consent_count<>0 OR outbox_count<>0
           OR operation_count<>0 THEN
            RAISE EXCEPTION 'pending profile plan mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF status='rejected' THEN
        IF t.status<>'cancelled' OR r.status<>'cancelled'
           OR t.model_ledger_required OR r.model_ledger_required
           OR r.graph_version<>'research-v1'
           OR budget_count<>0 OR consent_count<>0 OR outbox_count<>0
           OR operation_count<>0 THEN
            RAISE EXCEPTION 'rejected profile plan mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF status='confirmed' THEN
        SELECT * INTO b FROM public.model_run_budgets
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
        SELECT * INTO c FROM public.model_run_consents
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
        IF t.current_run_id IS DISTINCT FROM r.id OR NOT t.model_ledger_required
           OR NOT r.model_ledger_required OR r.graph_version<>'research-model-v2'
           OR budget_count<>1 OR consent_count<>1 OR outbox_count<>1
           OR operation_count<>0 THEN
            RAISE EXCEPTION 'confirmed profile plan mismatch' USING ERRCODE='23514';
        END IF;
        IF b.account_id IS DISTINCT FROM c.account_id
           OR b.plan_revision IS DISTINCT FROM c.plan_revision
           OR b.plan_digest IS DISTINCT FROM c.plan_digest
           OR b.plan_digest IS DISTINCT FROM public.cr_model_plan_digest(r.input_snapshot)
           OR b.config_json IS DISTINCT FROM c.config_json
           OR b.config_sha256 IS DISTINCT FROM c.config_sha256
           OR c.pricing_sha256 IS DISTINCT FROM r.input_snapshot->'plan'->'model_consent'->'pricing'->>'pricing_sha256'
           OR c.authorization_digest IS DISTINCT FROM r.input_snapshot->'plan'->'model_consent'->'authorization'->>'authorization_digest'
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

CREATE FUNCTION public.cr_model_plan_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE old_v2 boolean:=false; new_v2 boolean:=false; old_snapshot jsonb;
    new_snapshot jsonb; owner_id uuid; run_key uuid; run_snapshot jsonb;
BEGIN
    IF TG_TABLE_NAME='research_tasks' THEN
        IF TG_OP='INSERT' THEN RETURN NEW; END IF;
        SELECT t.owner_id,t.current_run_id INTO owner_id,run_key
            FROM public.research_tasks t
            WHERE t.workspace_id=NEW.workspace_id AND t.id=NEW.id;
        SELECT r.input_snapshot INTO run_snapshot FROM public.research_runs r
            WHERE r.workspace_id=NEW.workspace_id
              AND r.id=coalesce(OLD.current_run_id,NEW.current_run_id);
        IF coalesce(run_snapshot->>'schema_version','')='profile-plan-v2'
           OR NEW.model_ledger_required OR OLD.model_ledger_required THEN
            IF current_user='cr_app' AND NEW.owner_id<>public.cr_actor_id() THEN
                RAISE EXCEPTION 'profile plan owner required' USING ERRCODE='42501';
            END IF;
            IF current_user='cr_app' AND OLD.current_run_id IS NOT NULL
               AND NEW.current_run_id IS DISTINCT FROM OLD.current_run_id THEN
                RAISE EXCEPTION 'profile plan run immutable' USING ERRCODE='23514';
            END IF;
            IF current_user='cr_app'
               AND (NEW.goal<>OLD.goal OR NEW.owner_id<>OLD.owner_id)
               AND coalesce(OLD.current_run_id,NEW.current_run_id) IS NOT NULL THEN
                RAISE EXCEPTION 'profile plan binding immutable' USING ERRCODE='23514';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME<>'research_runs' THEN RETURN NEW; END IF;
    IF TG_OP='UPDATE' THEN
        old_snapshot:=OLD.input_snapshot; old_v2:=coalesce(old_snapshot->>'schema_version','')='profile-plan-v2';
    END IF;
    new_snapshot:=NEW.input_snapshot;
    new_v2:=coalesce(new_snapshot->>'schema_version','')='profile-plan-v2';
    IF NOT old_v2 AND NOT new_v2 THEN RETURN NEW; END IF;
    IF new_v2 AND NOT public.cr_model_plan_valid(new_snapshot) THEN
        RAISE EXCEPTION 'profile plan v2 invalid' USING ERRCODE='23514';
    END IF;
    IF current_user='cr_model_consent_executor' THEN RETURN NEW; END IF;
    IF current_user<>'cr_app' THEN
        RAISE EXCEPTION 'profile plan maintenance prohibited' USING ERRCODE='42501';
    END IF;
    SELECT t.owner_id INTO owner_id FROM public.research_tasks t
        WHERE t.workspace_id=NEW.workspace_id AND t.id=NEW.task_id;
    IF owner_id IS DISTINCT FROM public.cr_actor_id() THEN
        RAISE EXCEPTION 'profile plan owner required' USING ERRCODE='42501';
    END IF;
    IF TG_OP='INSERT' THEN
        IF NOT new_v2 OR NEW.status<>'waiting_user' OR NEW.model_ledger_required
           OR NEW.graph_version<>'research-v1'
           OR new_snapshot->'plan'->>'status'<>'pending_confirmation' THEN
            RAISE EXCEPTION 'pending profile run invalid' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NOT old_v2 THEN
        RAISE EXCEPTION 'profile plan upgrade prohibited' USING ERRCODE='23514';
    END IF;
    IF NEW.model_ledger_required IS DISTINCT FROM OLD.model_ledger_required
       OR NEW.graph_version IS DISTINCT FROM OLD.graph_version THEN
        RAISE EXCEPTION 'profile plan activation prohibited' USING ERRCODE='23514';
    END IF;
    IF new_snapshot IS NOT DISTINCT FROM old_snapshot THEN RETURN NEW; END IF;
    IF new_snapshot->>'schema_version'<>'profile-plan-v2'
       OR new_snapshot->'plan'->>'status'<>'pending_confirmation'
       OR NEW.status<>'waiting_user' OR NEW.graph_version<>'research-v1'
       OR new_snapshot->'request' IS DISTINCT FROM old_snapshot->'request'
       OR (new_snapshot->'plan'->>'revision')::integer NOT IN
          ((old_snapshot->'plan'->>'revision')::integer,
           (old_snapshot->'plan'->>'revision')::integer+1)
       OR (new_snapshot->'plan'->'content',
           new_snapshot->'plan'->'model_consent')
          IS DISTINCT FROM (old_snapshot->'plan'->'content',
                            old_snapshot->'plan'->'model_consent')
          AND (new_snapshot->'plan'->>'revision')::integer=
              (old_snapshot->'plan'->>'revision')::integer THEN
        RAISE EXCEPTION 'profile revision invalid' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.cr_model_consent_immutable() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
    RAISE EXCEPTION 'model consent history immutable' USING ERRCODE='23514';
END $$;

ALTER TABLE public.model_run_consents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.model_run_consents FORCE ROW LEVEL SECURITY;
CREATE POLICY model_consent_owner ON public.model_run_consents TO cr_app,cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id()
        AND EXISTS (SELECT 1 FROM public.research_tasks t
            WHERE t.workspace_id=public.cr_workspace_id() AND t.id=task_id
              AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id()
        AND EXISTS (SELECT 1 FROM public.research_tasks t
            WHERE t.workspace_id=public.cr_workspace_id() AND t.id=task_id
              AND t.owner_id=public.cr_actor_id()));

CREATE TRIGGER model_consent_immutable BEFORE UPDATE OR DELETE ON public.model_run_consents
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_consent_immutable();
CREATE CONSTRAINT TRIGGER model_consent_consistent AFTER INSERT OR UPDATE ON public.model_run_consents
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_consent_consistent();
CREATE CONSTRAINT TRIGGER model_consent_budget_consistent AFTER INSERT OR UPDATE ON public.model_run_budgets
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_consent_consistent();
CREATE CONSTRAINT TRIGGER model_consent_task_consistent AFTER INSERT OR UPDATE ON public.research_tasks
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_consent_consistent();
CREATE CONSTRAINT TRIGGER model_consent_run_consistent AFTER INSERT OR UPDATE ON public.research_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_consent_consistent();
CREATE CONSTRAINT TRIGGER model_consent_outbox_consistent AFTER INSERT OR UPDATE ON public.research_outbox_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_consent_consistent();
CREATE TRIGGER model_plan_run_guard BEFORE INSERT OR UPDATE ON public.research_runs
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_plan_guard();
CREATE TRIGGER model_plan_task_guard BEFORE UPDATE ON public.research_tasks
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_plan_guard();

CREATE FUNCTION public.cr_model_confirm_plan(
    task_key uuid, plan_revision integer, plan_digest text, decision text, config_value jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id();
    t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    a public.model_budget_accounts%ROWTYPE; c public.model_run_consents%ROWTYPE;
    snapshot jsonb; plan jsonb; consent jsonb; limits jsonb; pricing jsonb;
    quota jsonb; auth jsonb; price_payload jsonb; account_digest text;
    calculated_digest text; calculated_config text; calculated_auth text;
    reserve numeric; now_ts timestamptz:=clock_timestamp(); outbox_key uuid;
    outbox_count integer; task_model boolean; run_model boolean;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL THEN
        RAISE EXCEPTION 'model consent access denied' USING ERRCODE='42501';
    END IF;
    IF task_key IS NULL OR plan_revision IS NULL OR plan_digest IS NULL
       OR plan_digest !~ '^[0-9a-f]{64}$'
       OR decision IS NULL OR decision NOT IN ('confirmed','rejected') THEN
        RAISE EXCEPTION 'model consent request invalid' USING ERRCODE='23514';
    END IF;
    PERFORM 1 FROM public.users WHERE id=actor AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'model consent user denied' USING ERRCODE='42501'; END IF;
    PERFORM 1 FROM public.memberships
        WHERE workspace_id=w AND user_id=actor AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'model consent membership denied' USING ERRCODE='42501'; END IF;
    PERFORM 1 FROM public.workspaces WHERE id=w AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'model consent workspace denied' USING ERRCODE='42501'; END IF;
    SELECT * INTO t FROM public.research_tasks
        WHERE workspace_id=w AND id=task_key AND owner_id=actor FOR UPDATE;
    IF t.id IS NULL THEN RAISE EXCEPTION 'model consent task denied' USING ERRCODE='P0404'; END IF;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=w AND id=t.current_run_id AND task_id=t.id FOR UPDATE;
    IF r.id IS NULL THEN RAISE EXCEPTION 'model consent run denied' USING ERRCODE='P0404'; END IF;
    snapshot:=r.input_snapshot;
    IF snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
       OR NOT public.cr_model_plan_valid(snapshot) THEN
        RAISE EXCEPTION 'profile plan v2 invalid' USING ERRCODE='23514';
    END IF;
    calculated_digest:=public.cr_model_plan_digest(snapshot);
    plan:=snapshot->'plan';
    IF calculated_digest IS DISTINCT FROM plan_digest
       OR (plan->>'revision')::integer IS DISTINCT FROM plan_revision THEN
        RAISE EXCEPTION 'model plan version conflict' USING ERRCODE='P0409';
    END IF;
    IF plan->>'status'='confirmed' THEN
        IF decision<>'confirmed' OR config_value IS NULL
           OR public.cr_model_plan_digest(snapshot)<>plan_digest THEN
            RAISE EXCEPTION 'model plan decision conflict' USING ERRCODE='P0409';
        END IF;
        SELECT * INTO c FROM public.model_run_consents
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
        IF c.run_id IS NULL OR c.config_sha256 IS DISTINCT FROM public.cr_model_json_sha(config_value) THEN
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
    IF config_value IS NULL OR NOT public.cr_model_config_v3_valid(config_value) THEN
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
    IF FOUND THEN RAISE EXCEPTION 'profile plan already consumed' USING ERRCODE='23514'; END IF;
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
    IF NOT a.enabled OR a.blocked OR a.breached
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
       OR a.valid_from>now_ts OR a.expires_at<=now_ts
       OR now_ts<public.cr_model_timestamp_json(consent->'valid_from')
       OR now_ts>=public.cr_model_timestamp_json(consent->'expires_at')
       OR public.cr_model_timestamp_json(consent->'valid_from')<a.valid_from
       OR public.cr_model_timestamp_json(consent->'expires_at')>a.expires_at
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

GRANT USAGE ON SCHEMA public TO cr_model_consent_executor;
GRANT EXECUTE ON FUNCTION public.cr_actor_id(),public.cr_workspace_id()
    TO cr_model_consent_executor;
GRANT EXECUTE ON FUNCTION public.cr_model_canonical(jsonb),public.cr_model_json_sha(jsonb),
    public.cr_model_keys(jsonb,text[]),
    public.cr_model_uint(jsonb,numeric,numeric),public.cr_model_price_valid(jsonb),
    public.cr_model_config_v1_valid(jsonb),public.cr_model_config_valid(jsonb)
    TO cr_model_consent_executor;
GRANT SELECT ON public.users,public.memberships,public.workspaces,public.research_tasks,
    public.research_runs,public.model_budget_accounts,public.model_run_budgets,
    public.model_run_consents,public.research_task_events,public.research_outbox_events,
    public.tool_operations TO cr_model_consent_executor;
GRANT UPDATE(id) ON public.users,public.memberships,public.workspaces,
    public.model_budget_accounts TO cr_model_consent_executor;
GRANT UPDATE(status,cancel_requested,pause_requested,model_ledger_required,version,updated_at,
    current_run_id) ON public.research_tasks TO cr_model_consent_executor;
GRANT UPDATE(status,model_ledger_required,graph_version,input_snapshot,finished_at,error_code)
    ON public.research_runs TO cr_model_consent_executor;
GRANT UPDATE(run_id) ON public.model_run_budgets TO cr_model_consent_executor;
GRANT INSERT ON public.model_run_budgets,public.model_run_consents,
    public.research_task_events,public.research_outbox_events TO cr_model_consent_executor;
GRANT SELECT ON public.model_run_consents TO cr_app;

CREATE POLICY model_consent_user ON public.users FOR SELECT TO cr_model_consent_executor
    USING (id=public.cr_actor_id() AND status='active');
CREATE POLICY model_consent_user_lock ON public.users FOR UPDATE TO cr_model_consent_executor
    USING (id=public.cr_actor_id() AND status='active')
    WITH CHECK (id=public.cr_actor_id() AND status='active');
CREATE POLICY model_consent_authorizer_user ON public.users FOR SELECT
    TO cr_model_consent_executor
    USING (status='active' AND EXISTS (
        SELECT 1 FROM public.memberships m WHERE m.workspace_id=public.cr_workspace_id()
          AND m.user_id=users.id AND m.status='active'));
CREATE POLICY model_consent_membership ON public.memberships FOR SELECT
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id()
        AND status='active');
CREATE POLICY model_consent_authorizer_membership ON public.memberships FOR SELECT
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND status='active');
CREATE POLICY model_consent_member_lock ON public.memberships FOR UPDATE
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id()
        AND status='active')
    WITH CHECK (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id()
        AND status='active');
CREATE POLICY model_consent_workspace ON public.workspaces FOR SELECT
    TO cr_model_consent_executor
    USING (id=public.cr_workspace_id() AND status='active');
CREATE POLICY model_consent_workspace_lock ON public.workspaces FOR UPDATE
    TO cr_model_consent_executor
    USING (id=public.cr_workspace_id() AND status='active')
    WITH CHECK (id=public.cr_workspace_id() AND status='active');
CREATE POLICY model_consent_task ON public.research_tasks FOR ALL
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
    WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
CREATE POLICY model_consent_run ON public.research_runs FOR ALL
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_consent_account ON public.model_budget_accounts FOR ALL
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND owner_actor_id=public.cr_actor_id())
    WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_actor_id=public.cr_actor_id());
CREATE POLICY model_consent_budget ON public.model_run_budgets FOR ALL
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_consent_event ON public.research_task_events FOR ALL
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_consent_outbox ON public.research_outbox_events FOR ALL
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_consent_operation_read ON public.tool_operations FOR SELECT
    TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));

ALTER FUNCTION public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)
    OWNER TO cr_model_consent_executor;
REVOKE ALL ON FUNCTION public.cr_model_confirm_plan(uuid,integer,text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_confirm_plan(uuid,integer,text,text,jsonb) TO cr_app;
REVOKE ALL ON FUNCTION public.cr_model_sha_json(jsonb),
    public.cr_model_uuid_json(jsonb),public.cr_model_version_json(jsonb),
    public.cr_model_timestamp_json(jsonb),public.cr_model_url_json(jsonb),
    public.cr_model_urls_json(jsonb),public.cr_model_question_list(jsonb),
    public.cr_model_plan_budget_json(jsonb),public.cr_model_profile_input_json(jsonb),
    public.cr_model_plan_content_json(jsonb),public.cr_model_config_v3_valid(jsonb),
    public.cr_model_consent_valid(jsonb),public.cr_model_plan_valid(jsonb),
    public.cr_model_plan_payload(jsonb),public.cr_model_plan_digest(jsonb),
    public.cr_model_authorization_digest(public.model_budget_accounts),
    public.cr_model_consent_consistent(),public.cr_model_plan_guard(),
    public.cr_model_consent_immutable() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_sha_json(jsonb),
    public.cr_model_uuid_json(jsonb),public.cr_model_version_json(jsonb),
    public.cr_model_timestamp_json(jsonb),public.cr_model_url_json(jsonb),
    public.cr_model_urls_json(jsonb),public.cr_model_question_list(jsonb),
    public.cr_model_plan_budget_json(jsonb),public.cr_model_profile_input_json(jsonb),
    public.cr_model_plan_content_json(jsonb),public.cr_model_config_v3_valid(jsonb),
    public.cr_model_consent_valid(jsonb),public.cr_model_plan_valid(jsonb),
    public.cr_model_plan_payload(jsonb),public.cr_model_plan_digest(jsonb),
    public.cr_model_authorization_digest(public.model_budget_accounts)
    TO cr_app,cr_model_ledger_executor,cr_model_consent_executor;

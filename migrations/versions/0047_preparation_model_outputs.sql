-- Versioned preparation output; historical adapter contracts remain intact.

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
       OR value->>'adapter_version' NOT IN ('deepseek-strict-profile-report-v2','deepseek-strict-preparation-report-v3')
       OR jsonb_typeof(value->'report_schema') IS DISTINCT FROM 'string'
       OR value->>'report_schema' IS DISTINCT FROM 'research-report-v1'
       OR jsonb_typeof(value->'thinking') IS DISTINCT FROM 'string'
       OR value->>'thinking' IS DISTINCT FROM 'disabled'
       OR jsonb_typeof(value->'payload_version') IS DISTINCT FROM 'string'
       OR NOT ((value->>'payload_version'='profile-report-payload-v2' AND value->>'adapter_version'='deepseek-strict-profile-report-v2') OR (value->>'payload_version'='preparation-report-payload-v3' AND value->>'adapter_version'='deepseek-strict-preparation-report-v3'))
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
       OR NOT ((p->>'payload_version'='profile-report-payload-v2' AND p->>'adapter_version'='deepseek-strict-profile-report-v2') OR (p->>'payload_version'='preparation-report-payload-v3' AND p->>'adapter_version'='deepseek-strict-preparation-report-v3'))
       OR jsonb_typeof(p->'adapter_version') IS DISTINCT FROM 'string'
       OR p->>'adapter_version' NOT IN ('deepseek-strict-profile-report-v2','deepseek-strict-preparation-report-v3')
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
DECLARE plan_value jsonb; status text; prep jsonb; item jsonb;
BEGIN
    IF jsonb_typeof(value) IS DISTINCT FROM 'object' THEN RETURN false; END IF;
    IF value IS NULL OR public.cr_model_keys(
        value - 'preparation',ARRAY['schema_version','request','plan']) IS NOT TRUE
        THEN RETURN false; END IF;
    IF jsonb_typeof(value->'schema_version') IS DISTINCT FROM 'string'
       OR value->>'schema_version' IS DISTINCT FROM 'profile-plan-v2' THEN RETURN false; END IF;
    IF public.cr_model_profile_input_json(value->'request') IS NOT TRUE THEN RETURN false; END IF;
    plan_value:=value->'plan';
    IF public.cr_model_keys(plan_value,ARRAY['revision','status','content','model_consent'])
        IS NOT TRUE THEN RETURN false; END IF;
    IF public.cr_model_uint(plan_value->'revision',1,20) IS NOT TRUE THEN RETURN false; END IF;
    IF jsonb_typeof(plan_value->'status') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
    status:=plan_value->>'status';
    IF status IS DISTINCT FROM 'pending_confirmation'
       AND status IS DISTINCT FROM 'confirmed' AND status IS DISTINCT FROM 'rejected'
        THEN RETURN false; END IF;
    IF public.cr_model_plan_content_json(plan_value->'content') IS NOT TRUE
       OR public.cr_model_consent_valid(plan_value->'model_consent') IS NOT TRUE
        THEN RETURN false; END IF;
    IF NOT value ? 'preparation' THEN
        RETURN value->'plan'->'model_consent'->'processing'->>'adapter_version'
            IS DISTINCT FROM 'deepseek-strict-preparation-report-v3';
    END IF;
    prep:=value->'preparation';
    IF jsonb_typeof(prep) IS DISTINCT FROM 'object' THEN RETURN false; END IF;
    IF public.cr_model_keys(prep - 'background_fragments_total',ARRAY[
        'retrieval_strategy','draft_id','draft_digest','role_id','role_revision',
        'profile_version_id','profile_revision','deliverables','time_budget_seconds',
        'source_version_ids']) IS NOT TRUE THEN RETURN false; END IF;
    IF prep->>'retrieval_strategy' IS DISTINCT FROM 'published-keyword-v1'
       OR public.cr_model_uuid_json(prep->'draft_id') IS NOT TRUE
       OR public.cr_model_sha_json(prep->'draft_digest') IS NOT TRUE
       OR public.cr_model_uuid_json(prep->'role_id') IS NOT TRUE
       OR public.cr_model_uint(prep->'role_revision',1,100000) IS NOT TRUE
       OR public.cr_model_uuid_json(prep->'profile_version_id') IS NOT TRUE
       OR public.cr_model_uint(prep->'profile_revision',1,100000) IS NOT TRUE
       OR public.cr_model_uint(prep->'time_budget_seconds',600,1200) IS NOT TRUE
       OR prep->'time_budget_seconds' NOT IN ('600'::jsonb,'1200'::jsonb)
        THEN RETURN false; END IF;
    IF jsonb_typeof(prep->'deliverables') IS DISTINCT FROM 'array'
       OR jsonb_typeof(prep->'source_version_ids') IS DISTINCT FROM 'array'
        THEN RETURN false; END IF;
    IF jsonb_array_length(prep->'deliverables') NOT BETWEEN 1 AND 3
       OR jsonb_array_length(prep->'source_version_ids') NOT BETWEEN 1 AND 3
        THEN RETURN false; END IF;
    FOR item IN SELECT jsonb_array_elements(prep->'deliverables') LOOP
        IF item NOT IN ('"gap_report"'::jsonb,'"skill_recommendations"'::jsonb,
            '"interview_checklist"'::jsonb) THEN RETURN false; END IF;
    END LOOP;
    FOR item IN SELECT jsonb_array_elements(prep->'source_version_ids') LOOP
        IF public.cr_model_uuid_json(item) IS NOT TRUE THEN RETURN false; END IF;
    END LOOP;
    IF (SELECT count(DISTINCT d) FROM jsonb_array_elements(prep->'deliverables') d)
            <> jsonb_array_length(prep->'deliverables')
       OR (SELECT count(DISTINCT s) FROM jsonb_array_elements(prep->'source_version_ids') s)
            <> jsonb_array_length(prep->'source_version_ids') THEN RETURN false; END IF;
    IF prep ? 'background_fragments_total' THEN
        IF jsonb_typeof(prep->'background_fragments_total') IS DISTINCT FROM 'number'
           OR (prep->'background_fragments_total')::text !~ '^[1-9][0-9]*$'
            THEN RETURN false; END IF;
        IF (prep->>'background_fragments_total')::numeric
            < jsonb_array_length(value->'request'->'profile') THEN RETURN false; END IF;
    END IF;
    IF value->'request'->'budget' IS DISTINCT FROM plan_value->'content'->'budget'
       OR plan_value->'content'->'budget'->'timeout_seconds'
            IS DISTINCT FROM prep->'time_budget_seconds'
       OR value->'request'->'source_urls' IS DISTINCT FROM plan_value->'content'->'source_urls'
       OR jsonb_array_length(value->'request'->'source_urls')
            <> jsonb_array_length(prep->'source_version_ids') THEN RETURN false; END IF;
    RETURN true;
END $$;

ALTER TABLE public.tool_operations DROP CONSTRAINT ck_model_operation_identity;
ALTER TABLE public.tool_operations ADD CONSTRAINT ck_model_operation_identity CHECK (
    operation_slot='report.generate.v1' AND classification='paid_model'
    AND provider='deepseek' AND model='deepseek-flash'
    AND report_schema='research-report-v1'
    AND payload_bytes BETWEEN 1 AND 131072 AND plan_revision>0 AND version>0
    AND payload_sha256 ~ '^[0-9a-f]{64}$' AND config_sha256 ~ '^[0-9a-f]{64}$'
    AND plan_digest ~ '^[0-9a-f]{64}$'
    AND (
        (adapter_version='deepseek-strict-report-v1'
            AND operation_config_json->>'config_version' IN ('model-config-v2','model-config-v1'))
        OR
        (adapter_version='deepseek-strict-profile-report-v2'
            AND operation_config_json->>'config_version'='model-config-v3'
            AND operation_config_json->>'payload_version'='profile-report-payload-v2')
        OR (adapter_version='deepseek-strict-preparation-report-v3'
            AND operation_config_json->>'config_version'='model-config-v3'
            AND operation_config_json->>'payload_version'='preparation-report-payload-v3')
    )
);

CREATE OR REPLACE FUNCTION public.cr_model_prepare_operation(
 run_key uuid, config_value jsonb, binding_value jsonb, payload_hash text, payload_size integer, evidence_value jsonb
) RETURNS TABLE(operation_id uuid,reused boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); r record; t record; b record; old record; e record; new_id uuid; adapter text;
BEGIN
 r:=public.cr_model_lock_context(run_key);
 SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=r.task_id;
 SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id;
 IF NOT public.cr_model_config_valid(config_value) OR payload_hash !~ '^[0-9a-f]{64}$' OR payload_size NOT BETWEEN 1 AND 131072
    OR config_value IS DISTINCT FROM b.config_json OR evidence_value IS NULL OR jsonb_typeof(evidence_value) IS DISTINCT FROM 'array'
    OR jsonb_array_length(evidence_value)>20 OR t.current_run_id IS DISTINCT FROM r.id OR r.status<>'running'
    OR t.cancel_requested OR t.pause_requested OR r.lease_until IS NULL OR r.lease_until<=clock_timestamp() THEN
   RAISE EXCEPTION 'model prepare invalid' USING ERRCODE='23514';
 END IF;
 adapter:=CASE WHEN config_value->>'config_version'='model-config-v3' THEN config_value->>'adapter_version' ELSE 'deepseek-strict-report-v1' END;
 IF adapter IN ('deepseek-strict-profile-report-v2','deepseek-strict-preparation-report-v3') AND (
    jsonb_array_length(evidence_value)=0 OR NOT EXISTS (
        SELECT 1
        FROM public.model_run_evidence_seals s
        WHERE s.workspace_id=w AND s.run_id=r.id
          AND evidence_value IS NOT DISTINCT FROM (
              SELECT coalesce(jsonb_agg(jsonb_build_object(
                  'ordinal',ordinal,'evidence_id',evidence_id,'source_id',source_id,
                  'source_version_id',source_version_id,'chunk_id',chunk_id,
                  'source_sha256',source_sha256,'manifest_sha256',manifest_sha256,
                  'chunk_sha256',chunk_sha256,'locator_sha256',locator_sha256,
                  'locator_json',locator_json) ORDER BY ordinal),'[]'::jsonb)
              FROM public.model_run_evidence_seal_items i
              WHERE i.workspace_id=w AND i.seal_id=s.id
          )
    )
 ) THEN RAISE EXCEPTION 'model evidence seal required' USING ERRCODE='23514'; END IF;
 FOR e IN SELECT value item, ordinality n FROM jsonb_array_elements(evidence_value) WITH ORDINALITY LOOP
   IF NOT coalesce(public.cr_model_keys(e.item,ARRAY['ordinal','evidence_id','source_id','source_version_id','chunk_id','source_sha256','manifest_sha256','chunk_sha256','locator_sha256','locator_json'])
     AND public.cr_model_uint(e.item->'ordinal',1,20) AND (e.item->>'ordinal')::numeric=e.n
     AND e.item->>'evidence_id'='e'||e.n::text,false) THEN
     RAISE EXCEPTION 'model evidence shape invalid' USING ERRCODE='23514';
   END IF;
 END LOOP;
 SELECT * INTO old FROM public.tool_operations WHERE workspace_id=w AND task_id=t.id AND operation_slot='report.generate.v1' FOR UPDATE;
 IF old.id IS NOT NULL THEN
   IF old.run_id<>r.id OR old.binding_sha256<>public.cr_model_json_sha(binding_value) OR old.payload_sha256<>payload_hash
      OR old.payload_bytes<>payload_size OR old.operation_config_json IS DISTINCT FROM config_value THEN
     RAISE EXCEPTION 'model operation conflict' USING ERRCODE='23505';
   END IF;
   RETURN QUERY SELECT old.id,true; RETURN;
 END IF;
 new_id:=gen_random_uuid();
 INSERT INTO public.tool_operations(workspace_id,id,task_id,run_id,account_id,operation_slot,classification,status,plan_revision,plan_digest,
 binding_json,binding_sha256,payload_sha256,payload_bytes,provider,model,adapter_version,report_schema,config_sha256,operation_config_json)
 VALUES(w,new_id,t.id,r.id,b.account_id,'report.generate.v1','paid_model','PREPARED',b.plan_revision,b.plan_digest,binding_value,
 public.cr_model_json_sha(binding_value),payload_hash,payload_size,'deepseek','deepseek-flash',adapter,'research-report-v1',b.config_sha256,config_value);
 FOR e IN SELECT * FROM jsonb_to_recordset(evidence_value) AS x(ordinal integer,evidence_id text,source_id uuid,source_version_id uuid,chunk_id uuid,
 source_sha256 text,manifest_sha256 text,chunk_sha256 text,locator_sha256 text,locator_json jsonb) LOOP
   INSERT INTO public.tool_operation_evidence VALUES(w,new_id,e.ordinal,e.evidence_id,e.source_id,e.source_version_id,e.chunk_id,
     e.source_sha256,e.manifest_sha256,e.chunk_sha256,e.locator_sha256,e.locator_json);
 END LOOP;
 PERFORM public.cr_model_assert_active(new_id,r.lease_owner,r.fencing_token,false,true);
 RETURN QUERY SELECT new_id,false;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_consent_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid; t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    b public.model_run_budgets%ROWTYPE; c public.model_run_consents%ROWTYPE;
    task_key uuid; run_key uuid; schema text; status text; digest text;
    consent_count integer; budget_count integer; operation_count integer;
    operation_valid boolean;
    outbox_total integer; outbox_exact integer; pending_exact integer;
    confirmed_exact integer; rejected_exact integer; decision_total integer;
BEGIN
    w:=NEW.workspace_id;
    IF TG_TABLE_NAME='research_tasks' THEN
        task_key:=NEW.id;
    ELSIF TG_TABLE_NAME='research_runs' THEN
        task_key:=NEW.task_id; run_key:=NEW.id;
    ELSIF TG_TABLE_NAME IN ('model_run_budgets','model_run_consents',
                            'research_outbox_events','research_task_events') THEN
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
        SELECT coalesce(bool_and(
            o.workspace_id=w AND o.task_id=t.id AND o.run_id=r.id
            AND o.operation_slot='report.generate.v1'
            AND o.classification='paid_model'
            AND o.provider='deepseek' AND o.model='deepseek-flash'
            AND o.adapter_version=b.config_json->>'adapter_version'
            AND o.report_schema='research-report-v1'
            AND o.plan_revision=b.plan_revision AND o.plan_digest=b.plan_digest
            AND o.config_sha256=b.config_sha256
            AND o.operation_config_json IS NOT DISTINCT FROM b.config_json
            AND o.binding_json->>'workspace_id'=w::text
            AND o.binding_json->>'task_id'=t.id::text
            AND o.binding_json->>'run_id'=r.id::text
            AND o.binding_json->>'account_id'=b.account_id::text
            AND o.binding_json->>'plan_digest'=b.plan_digest
            AND o.binding_json->>'config_sha256'=b.config_sha256
            AND o.binding_json->>'payload_sha256'=o.payload_sha256
            AND coalesce(ev.payload,'[]'::jsonb) IS NOT DISTINCT FROM seal.payload
            AND public.cr_model_json_sha(coalesce(ev.payload,'[]'::jsonb))
                = o.binding_json->>'evidence_sha256'
            AND seal.manifest_sha256=public.cr_model_json_sha(seal.payload)
            AND o.status IN ('PREPARED','STARTED','SUCCEEDED','FAILED','UNKNOWN')
            AND (
                (o.status='PREPARED'
                 AND NOT EXISTS (SELECT 1 FROM public.tool_attempts a
                     WHERE a.workspace_id=w AND a.operation_id=o.id)
                 AND NOT EXISTS (SELECT 1 FROM public.usage_ledger u
                     WHERE u.workspace_id=w AND u.operation_id=o.id)
                 AND NOT b.blocked AND NOT b.breached
                 AND b.requests_committed=0 AND b.input_tokens_committed=0
                 AND b.output_tokens_committed=0 AND b.held_cost_micro=0
                 AND b.settled_cost_micro=0)
                OR
                (o.status IN ('STARTED','SUCCEEDED','FAILED','UNKNOWN')
                 AND EXISTS (SELECT 1 FROM public.tool_attempts a
                     WHERE a.workspace_id=w AND a.operation_id=o.id
                       AND a.attempt_no=1)
                 AND EXISTS (SELECT 1 FROM public.usage_ledger u
                     WHERE u.workspace_id=w AND u.operation_id=o.id))
            )
        ),false) INTO operation_valid
        FROM public.tool_operations o
        LEFT JOIN (
            SELECT operation_id,
                jsonb_agg(jsonb_build_object(
                    'ordinal',ordinal,'evidence_id',evidence_id,'source_id',source_id,
                    'source_version_id',source_version_id,'chunk_id',chunk_id,
                    'source_sha256',source_sha256,'manifest_sha256',manifest_sha256,
                    'chunk_sha256',chunk_sha256,'locator_sha256',locator_sha256,
                    'locator_json',locator_json) ORDER BY ordinal) payload
            FROM public.tool_operation_evidence
            WHERE workspace_id=w
            GROUP BY operation_id
        ) ev ON ev.operation_id=o.id
        LEFT JOIN LATERAL (
            SELECT s.id,s.plan_revision,s.plan_digest,s.manifest_sha256,
                coalesce(jsonb_agg(jsonb_build_object(
                    'ordinal',i.ordinal,'evidence_id',i.evidence_id,'source_id',i.source_id,
                    'source_version_id',i.source_version_id,'chunk_id',i.chunk_id,
                    'source_sha256',i.source_sha256,'manifest_sha256',i.manifest_sha256,
                    'chunk_sha256',i.chunk_sha256,'locator_sha256',i.locator_sha256,
                    'locator_json',i.locator_json) ORDER BY i.ordinal),'[]'::jsonb) payload
            FROM public.model_run_evidence_seals s
            LEFT JOIN public.model_run_evidence_seal_items i
              ON i.workspace_id=s.workspace_id AND i.seal_id=s.id
            WHERE s.workspace_id=w AND s.task_id=t.id AND s.run_id=r.id
            GROUP BY s.id,s.plan_revision,s.plan_digest,s.manifest_sha256
        ) seal ON true
        WHERE o.workspace_id=w AND o.task_id=t.id AND o.run_id=r.id;
        IF t.current_run_id IS DISTINCT FROM r.id OR NOT t.model_ledger_required
           OR NOT r.model_ledger_required OR r.graph_version<>'research-model-v2'
           OR budget_count<>1 OR consent_count<>1 OR outbox_total<>1
           OR outbox_exact<>1 OR operation_count>1
           OR (operation_count=1 AND NOT operation_valid)
           OR confirmed_exact<>1 OR decision_total<>1 THEN
            RAISE EXCEPTION 'confirmed profile plan mismatch' USING ERRCODE='23514';
        END IF;
        IF b.account_id IS DISTINCT FROM c.account_id
           OR b.plan_revision IS DISTINCT FROM c.plan_revision
           OR b.plan_digest IS DISTINCT FROM c.plan_digest
           OR b.plan_digest IS DISTINCT FROM digest
           OR b.config_sha256 IS DISTINCT FROM c.config_sha256
           OR b.config_json IS DISTINCT FROM c.config_json
           OR b.authorization_digest IS DISTINCT FROM c.authorization_digest
           OR c.consent_json IS DISTINCT FROM r.input_snapshot->'plan'->'model_consent'
           OR c.consent_sha256 IS DISTINCT FROM public.cr_model_json_sha(c.consent_json)
           OR c.confirmed_by IS DISTINCT FROM t.owner_id THEN
            RAISE EXCEPTION 'confirmed profile consent mismatch' USING ERRCODE='23514';
        END IF;
        IF t.status='succeeded' OR r.status='succeeded' THEN
            IF t.status<>'succeeded' OR r.status<>'succeeded'
               OR NOT EXISTS (
                   SELECT 1 FROM public.model_report_publications p
                   WHERE p.workspace_id=w AND p.task_id=t.id AND p.run_id=r.id
                     AND p.operation_id IN (SELECT o.id FROM public.tool_operations o
                         WHERE o.workspace_id=w AND o.task_id=t.id AND o.run_id=r.id
                           AND o.status='SUCCEEDED')
               ) THEN
                RAISE EXCEPTION 'model success requires publication' USING ERRCODE='23514';
            END IF;
        END IF;
    ELSE
        RAISE EXCEPTION 'profile plan status invalid' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_publication_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid:=NEW.workspace_id; publication public.model_report_publications%ROWTYPE;
    t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    o public.tool_operations%ROWTYPE; report public.research_reports%ROWTYPE;
    seal public.model_run_evidence_seals%ROWTYPE; result_draft jsonb;
    claims jsonb; citations jsonb; expected_claims jsonb; expected_citations jsonb;
    claim_count integer; citation_count integer; draft_claim_count integer;
    draft_citation_count integer; invalid_count integer; missing_citations integer;
    run_key uuid; task_key uuid;
BEGIN
    IF TG_TABLE_NAME='research_reports' THEN
        task_key:=NEW.task_id; run_key:=NEW.run_id;
        SELECT * INTO t FROM public.research_tasks
            WHERE workspace_id=w AND id=task_key;
        SELECT * INTO r FROM public.research_runs
            WHERE workspace_id=w AND id=run_key;
        IF NOT coalesce(t.model_ledger_required,false)
           AND NOT coalesce(r.model_ledger_required,false)
           AND r.graph_version IS NOT DISTINCT FROM 'research-v1' THEN
            RETURN NULL;
        END IF;
    ELSIF TG_TABLE_NAME='model_report_publications' THEN
        run_key:=NEW.run_id;
    ELSIF TG_TABLE_NAME='research_runs' THEN
        run_key:=NEW.id;
    ELSIF TG_TABLE_NAME='research_tasks' THEN
        run_key:=NEW.current_run_id;
    ELSIF TG_TABLE_NAME IN ('research_claims','research_citations') THEN
        SELECT run_id INTO run_key FROM public.research_reports
            WHERE workspace_id=w AND id=NEW.report_id;
    END IF;
    SELECT * INTO publication FROM public.model_report_publications
        WHERE workspace_id=w AND run_id=run_key;
    IF NOT FOUND THEN
        IF TG_TABLE_NAME='model_report_publications' THEN
            RAISE EXCEPTION 'model publication binding missing' USING ERRCODE='23514';
        END IF;
        RETURN NULL;
    END IF;
    SELECT * INTO t FROM public.research_tasks
        WHERE workspace_id=w AND id=publication.task_id;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=w AND id=publication.run_id AND task_id=publication.task_id;
    SELECT * INTO o FROM public.tool_operations
        WHERE workspace_id=w AND id=publication.operation_id
          AND run_id=publication.run_id AND task_id=publication.task_id;
    SELECT * INTO report FROM public.research_reports
        WHERE workspace_id=w AND id=publication.report_id
          AND run_id=publication.run_id AND task_id=publication.task_id;
    SELECT * INTO seal FROM public.model_run_evidence_seals
        WHERE workspace_id=w AND id=publication.evidence_set_id
          AND run_id=publication.run_id AND task_id=publication.task_id;
    IF t.id IS NULL OR r.id IS NULL OR o.id IS NULL OR report.id IS NULL OR seal.id IS NULL
       OR t.current_run_id IS DISTINCT FROM r.id OR t.status<>'succeeded'
       OR r.status<>'succeeded' OR r.lease_owner IS NOT NULL OR r.lease_until IS NOT NULL
       OR NOT t.model_ledger_required OR NOT r.model_ledger_required
       OR r.graph_version<>'research-model-v2'
       OR o.status<>'SUCCEEDED' OR o.result_sha256 IS DISTINCT FROM publication.result_sha256
       OR o.result_sha256 IS DISTINCT FROM public.cr_model_json_sha(o.result_json)
       OR o.plan_digest IS DISTINCT FROM publication.plan_digest
       OR o.plan_digest IS DISTINCT FROM seal.plan_digest
       OR o.plan_digest IS DISTINCT FROM public.cr_model_plan_digest(r.input_snapshot)
       OR publication.readback_sha256 IS DISTINCT FROM seal.manifest_sha256
       OR report.schema_version<>'research-report-v1'
       OR report.body_json->>'adapter' IS DISTINCT FROM o.adapter_version
       OR report.body_json->>'goal' IS DISTINCT FROM t.goal THEN
        RAISE EXCEPTION 'model publication binding mismatch' USING ERRCODE='23514';
    END IF;
    result_draft:=o.result_json->'draft';
    IF result_draft IS NULL OR jsonb_typeof(result_draft)<>'object'
       OR report.body_json IS DISTINCT FROM result_draft THEN
        RAISE EXCEPTION 'model publication body mismatch' USING ERRCODE='23514';
    END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'id',c.id,'claim_type',c.claim_type,'text',c.text,
        'review_status',c.review_status) ORDER BY c.id),'[]'::jsonb)
        INTO claims FROM public.research_claims c
        WHERE c.workspace_id=w AND c.report_id=report.id;
    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'claim_id',q.claim_id,'ordinal',q.ordinal,'source_id',q.source_id,
        'source_version_id',q.source_version_id,'chunk_id',q.chunk_id,
        'quote',q.quote,'locator_json',q.locator_json)
        ORDER BY q.claim_id,q.ordinal),'[]'::jsonb)
        INTO citations FROM public.research_citations q
        WHERE q.workspace_id=w AND q.report_id=report.id;
    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'id',(claim->>'id')::uuid,'claim_type',claim->>'type','text',claim->>'text',
        'review_status',claim->>'review_status') ORDER BY (claim->>'id')::uuid),'[]'::jsonb)
        INTO expected_claims FROM jsonb_array_elements(result_draft->'claims') claim;
    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'claim_id',(claim->>'id')::uuid,'ordinal',citation.ordinality-1,
        'source_id',i.source_id,'source_version_id',i.source_version_id,
        'chunk_id',i.chunk_id,'quote',ch.text,'locator_json',i.locator_json)
        ORDER BY (claim->>'id')::uuid,citation.ordinality-1),'[]'::jsonb)
        INTO expected_citations
        FROM jsonb_array_elements(result_draft->'claims') claim
        CROSS JOIN LATERAL jsonb_array_elements_text(claim->'citation_ids')
            WITH ORDINALITY citation(evidence_id,ordinality)
        JOIN public.model_run_evidence_seal_items i
          ON i.workspace_id=w AND i.seal_id=seal.id
         AND i.chunk_id=(citation.evidence_id)::uuid
        JOIN public.chunks ch
          ON ch.workspace_id=w AND ch.id=i.chunk_id;
    IF claims IS DISTINCT FROM expected_claims
       OR citations IS DISTINCT FROM expected_citations THEN
        RAISE EXCEPTION 'model publication claims mismatch' USING ERRCODE='23514';
    END IF;
    SELECT count(*) INTO claim_count FROM public.research_claims
        WHERE workspace_id=w AND report_id=report.id;
    SELECT count(*) INTO citation_count FROM public.research_citations
        WHERE workspace_id=w AND report_id=report.id;
    SELECT count(*) INTO draft_claim_count FROM jsonb_array_elements(result_draft->'claims');
    SELECT count(*) INTO draft_citation_count
        FROM jsonb_array_elements(result_draft->'claims') claim
        CROSS JOIN LATERAL jsonb_array_elements_text(claim->'citation_ids') citation;
    SELECT count(*) INTO missing_citations FROM public.research_claims c
        WHERE c.workspace_id=w AND c.report_id=report.id
          AND c.claim_type<>'unknown'
          AND NOT EXISTS (SELECT 1 FROM public.research_citations q
              WHERE q.workspace_id=w AND q.report_id=report.id AND q.claim_id=c.id);
    SELECT count(*) INTO invalid_count FROM public.research_claims c
        WHERE c.workspace_id=w AND c.report_id=report.id
          AND ((c.claim_type='unknown' AND (c.review_status<>'unknown'
                OR EXISTS (SELECT 1 FROM public.research_citations q
                    WHERE q.workspace_id=w AND q.report_id=report.id AND q.claim_id=c.id)))
            OR (c.claim_type='fact' AND c.review_status NOT IN ('verified','unverified'))
            OR (c.claim_type='inference' AND c.review_status<>'unverified'));
    IF claim_count<>draft_claim_count OR citation_count<>draft_citation_count
       OR missing_citations<>0 OR invalid_count<>0 THEN
        RAISE EXCEPTION 'model publication claim shape mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

GRANT SELECT ON public.interview_preparation_plans TO cr_model_publish_executor;
CREATE POLICY model_publish_preparation_read ON public.interview_preparation_plans
    FOR SELECT TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());


CREATE OR REPLACE FUNCTION public.cr_model_publish_report(
    run_key uuid,
    operation_key uuid,
    expected_result_hash text,
    lease_owner text,
    lease_fence integer,
    readback_manifest jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id();
    r public.research_runs%ROWTYPE; t public.research_tasks%ROWTYPE;
    a public.model_budget_accounts%ROWTYPE; b public.model_run_budgets%ROWTYPE;
    c public.model_run_consents%ROWTYPE; o public.tool_operations%ROWTYPE;
    seal public.model_run_evidence_seals%ROWTYPE; at public.tool_attempts%ROWTYPE;
    u public.usage_ledger%ROWTYPE; existing public.model_report_publications%ROWTYPE;
    existing_report public.research_reports%ROWTYPE; report_id uuid;
    result_draft jsonb; claim jsonb; citation jsonb; claim_id uuid;
    claim_count integer; citation_count integer; ordinal_n integer;
    source_row record; manifest jsonb; readback_sha text; body jsonb;
    revision integer; event_seq bigint; now_ts timestamptz;
    prep jsonb; binding jsonb; saved record; section jsonb; item jsonb; focus jsonb;
    action jsonb; material jsonb; section_n integer; item_n integer;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL
       OR run_key IS NULL OR operation_key IS NULL
       OR expected_result_hash IS NULL OR expected_result_hash !~ '^[0-9a-f]{64}$'
       OR lease_owner IS NULL OR lease_fence IS NULL
       OR readback_manifest IS NULL OR jsonb_typeof(readback_manifest)<>'array'
       OR jsonb_array_length(readback_manifest) NOT BETWEEN 1 AND 20 THEN
        RAISE EXCEPTION 'model publish request invalid' USING ERRCODE='23514';
    END IF;
    IF public.cr_model_consent_ready() IS NOT TRUE THEN
        RAISE EXCEPTION 'model publish schema not ready' USING ERRCODE='55000';
    END IF;
    PERFORM 1 FROM public.users WHERE id=actor AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'model publish user denied' USING ERRCODE='42501'; END IF;
    PERFORM 1 FROM public.memberships WHERE workspace_id=w AND user_id=actor
        AND status='active' FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish membership denied' USING ERRCODE='42501';
    END IF;
    PERFORM 1 FROM public.workspaces WHERE id=w AND status='active' FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish workspace denied' USING ERRCODE='42501';
    END IF;

    SELECT * INTO t FROM public.research_tasks
        WHERE workspace_id=w AND current_run_id=run_key AND owner_id=actor FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish task denied' USING ERRCODE='42501';
    END IF;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=w AND id=run_key AND task_id=t.id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish run denied' USING ERRCODE='42501';
    END IF;

    SELECT * INTO existing FROM public.model_report_publications
        WHERE workspace_id=w AND run_id=r.id;
    IF FOUND THEN
        SELECT * INTO existing_report FROM public.research_reports
            WHERE workspace_id=w AND id=existing.report_id AND run_id=r.id;
        IF existing.operation_id IS DISTINCT FROM operation_key
           OR existing.result_sha256 IS DISTINCT FROM expected_result_hash
           OR existing_report.id IS NULL OR existing_report.body_json IS NULL THEN
            RAISE EXCEPTION 'model publication conflict' USING ERRCODE='23505';
        END IF;
        RETURN jsonb_build_object('report_id',existing.report_id,
            'run_id',existing.run_id,'task_id',existing.task_id,
            'result_sha256',existing.result_sha256,
            'readback_sha256',existing.readback_sha256,'reused',true);
    END IF;

    SELECT * INTO b FROM public.model_run_budgets
        WHERE workspace_id=w AND run_id=r.id AND task_id=t.id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish budget denied' USING ERRCODE='42501';
    END IF;
    SELECT * INTO a FROM public.model_budget_accounts
        WHERE workspace_id=w AND id=b.account_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish account denied' USING ERRCODE='42501';
    END IF;
    SELECT * INTO o FROM public.tool_operations
        WHERE workspace_id=w AND id=operation_key AND run_id=r.id AND task_id=t.id
        FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish operation denied' USING ERRCODE='42501';
    END IF;
    SELECT * INTO at FROM public.tool_attempts
        WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1 FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish attempt missing' USING ERRCODE='42501';
    END IF;
    SELECT * INTO u FROM public.usage_ledger
        WHERE workspace_id=w AND operation_id=o.id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish usage missing' USING ERRCODE='42501';
    END IF;
    SELECT * INTO c FROM public.model_run_consents
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish consent missing' USING ERRCODE='42501';
    END IF;
    SELECT * INTO seal FROM public.model_run_evidence_seals
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model publish seal missing' USING ERRCODE='42501';
    END IF;

    now_ts:=clock_timestamp();
    IF t.current_run_id IS DISTINCT FROM r.id OR t.status<>'running'
       OR r.status<>'running' OR t.cancel_requested OR t.pause_requested
       OR NOT t.model_ledger_required OR NOT r.model_ledger_required
       OR r.graph_version<>'research-model-v2'
       OR r.lease_owner IS DISTINCT FROM lease_owner OR r.fencing_token<>lease_fence
       OR r.lease_until IS NULL OR r.lease_until<=now_ts
       OR r.input_snapshot->>'schema_version'<>'profile-plan-v2'
       OR r.input_snapshot->'plan'->>'status'<>'confirmed'
       OR NOT a.enabled OR a.owner_actor_id<>actor OR b.authorized_by<>actor
       OR a.valid_from>now_ts OR a.expires_at<=now_ts
       OR c.valid_from>now_ts OR c.expires_at<=now_ts
       OR c.confirmed_by<>actor THEN
        RAISE EXCEPTION 'model publish authorization denied' USING ERRCODE='42501';
    END IF;
    IF o.status<>'SUCCEEDED' OR o.result_json IS NULL OR o.result_sha256 IS NULL
       OR o.result_sha256 IS DISTINCT FROM expected_result_hash
       OR o.result_sha256 IS DISTINCT FROM public.cr_model_json_sha(o.result_json)
       OR o.adapter_version IS DISTINCT FROM b.config_json->>'adapter_version'
       OR o.report_schema<>'research-report-v1'
       OR o.plan_revision<>b.plan_revision OR o.plan_digest<>b.plan_digest
       OR o.config_sha256<>b.config_sha256
       OR o.operation_config_json IS DISTINCT FROM b.config_json
       OR o.binding_json->>'payload_sha256' IS DISTINCT FROM o.payload_sha256
       OR o.binding_json->>'config_sha256' IS DISTINCT FROM o.config_sha256
       OR o.binding_json->>'plan_digest' IS DISTINCT FROM o.plan_digest
       OR o.binding_json->>'workspace_id' IS DISTINCT FROM w::text
       OR o.binding_json->>'task_id' IS DISTINCT FROM t.id::text
       OR o.binding_json->>'run_id' IS DISTINCT FROM r.id::text
       OR o.binding_json->>'account_id' IS DISTINCT FROM b.account_id::text
       OR at.status<>'SUCCEEDED'
       OR u.cost_status NOT IN ('REPORTED','UNKNOWN')
       OR seal.plan_revision<>o.plan_revision OR seal.plan_digest<>o.plan_digest
       OR o.binding_json->>'evidence_sha256' IS DISTINCT FROM (
           SELECT public.cr_model_json_sha(coalesce(jsonb_agg(jsonb_build_object(
               'ordinal',i.ordinal,'evidence_id',i.evidence_id,'source_id',i.source_id,
               'source_version_id',i.source_version_id,'chunk_id',i.chunk_id,
               'source_sha256',i.source_sha256,'manifest_sha256',i.manifest_sha256,
               'chunk_sha256',i.chunk_sha256,'locator_sha256',i.locator_sha256,
               'locator_json',i.locator_json) ORDER BY i.ordinal),'[]'::jsonb))
           FROM public.model_run_evidence_seal_items i
           WHERE i.workspace_id=w AND i.seal_id=seal.id) THEN
        RAISE EXCEPTION 'model publish operation mismatch' USING ERRCODE='23514';
    END IF;

    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'ordinal',i.ordinal,'evidence_id',i.evidence_id,'source_id',i.source_id,
        'source_version_id',i.source_version_id,'chunk_id',i.chunk_id,
        'source_sha256',i.source_sha256,'manifest_sha256',i.manifest_sha256,
        'chunk_sha256',i.chunk_sha256,'locator_sha256',i.locator_sha256,
        'locator_json',i.locator_json) ORDER BY i.ordinal),'[]'::jsonb)
        INTO manifest FROM public.model_run_evidence_seal_items i
        WHERE i.workspace_id=w AND i.seal_id=seal.id;
    IF manifest IS DISTINCT FROM readback_manifest
       OR public.cr_model_json_sha(manifest) IS DISTINCT FROM seal.manifest_sha256 THEN
        RAISE EXCEPTION 'model publish readback mismatch' USING ERRCODE='23514';
    END IF;
    PERFORM 1 FROM public.sources
        WHERE workspace_id=w AND id IN (
            SELECT source_id FROM public.model_run_evidence_seal_items
            WHERE workspace_id=w AND seal_id=seal.id)
        ORDER BY id FOR SHARE;
    PERFORM 1 FROM public.source_versions
        WHERE workspace_id=w AND id IN (
            SELECT source_version_id FROM public.model_run_evidence_seal_items
            WHERE workspace_id=w AND seal_id=seal.id)
        ORDER BY id FOR SHARE;
    PERFORM 1 FROM public.chunks
        WHERE workspace_id=w AND id IN (
            SELECT chunk_id FROM public.model_run_evidence_seal_items
            WHERE workspace_id=w AND seal_id=seal.id)
        ORDER BY id FOR SHARE;
    FOR source_row IN
        SELECT i.*,s.status source_status,v.storage_format,v.index_status,v.published_at,
               v.content_hash source_content_sha,v.manifest_sha256 source_manifest_sha,
               ch.content_hash chunk_content_sha,ch.locator_json chunk_locator,ch.text chunk_text
        FROM public.model_run_evidence_seal_items i
        JOIN public.sources s ON s.workspace_id=i.workspace_id AND s.id=i.source_id
        JOIN public.source_versions v ON v.workspace_id=i.workspace_id
          AND v.id=i.source_version_id AND v.source_id=i.source_id
        JOIN public.chunks ch ON ch.workspace_id=i.workspace_id
          AND ch.id=i.chunk_id AND ch.source_version_id=i.source_version_id
        WHERE i.workspace_id=w AND i.seal_id=seal.id ORDER BY i.ordinal
    LOOP
        IF source_row.source_status<>'active'
           OR source_row.storage_format<>'sha256-v1'
           OR source_row.index_status<>'ready' OR source_row.published_at IS NULL
           OR source_row.source_content_sha<>source_row.source_sha256
           OR source_row.source_manifest_sha IS DISTINCT FROM source_row.manifest_sha256
           OR source_row.chunk_content_sha<>source_row.chunk_sha256
           OR source_row.chunk_locator IS DISTINCT FROM source_row.locator_json
           OR public.cr_model_json_sha(source_row.locator_json)<>source_row.locator_sha256 THEN
            RAISE EXCEPTION 'model publish evidence unavailable' USING ERRCODE='42501';
        END IF;
    END LOOP;

    result_draft:=o.result_json->'draft';
    IF result_draft IS NULL OR jsonb_typeof(result_draft)<>'object'
       OR NOT public.cr_model_keys(result_draft,CASE
           WHEN o.adapter_version='deepseek-strict-preparation-report-v3'
           THEN ARRAY['schema_version','adapter','goal','claims','unknowns','preparation']
           ELSE ARRAY['schema_version','adapter','goal','claims','unknowns'] END)
       OR result_draft->>'schema_version'<>'research-report-v1'
       OR result_draft->>'adapter' IS DISTINCT FROM o.adapter_version
       OR result_draft->>'goal' IS DISTINCT FROM t.goal
       OR jsonb_typeof(result_draft->'claims')<>'array'
       OR jsonb_typeof(result_draft->'unknowns')<>'array'
       OR jsonb_array_length(result_draft->'claims')>20
       OR jsonb_array_length(result_draft->'unknowns')>20 THEN
        RAISE EXCEPTION 'model publish draft invalid' USING ERRCODE='23514';
    END IF;

    claim_count:=jsonb_array_length(result_draft->'claims');
    IF claim_count<>(SELECT count(*) FROM jsonb_array_elements(result_draft->'claims'))
       OR claim_count<>(SELECT count(DISTINCT (value->>'id'))
                        FROM jsonb_array_elements(result_draft->'claims')) THEN
        RAISE EXCEPTION 'model publish claim ids invalid' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM jsonb_array_elements(result_draft->'claims') claim_item
        WHERE NOT public.cr_model_keys(claim_item,ARRAY['id','type','review_status','text','citation_ids'])
           OR (claim_item->>'id') !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
           OR claim_item->>'type' NOT IN ('fact','inference','unknown')
           OR claim_item->>'review_status' NOT IN ('verified','unverified','unknown')
           OR length(claim_item->>'text') NOT BETWEEN 1 AND 16000
           OR jsonb_typeof(claim_item->'citation_ids')<>'array'
           OR jsonb_array_length(claim_item->'citation_ids')>20
           OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(claim_item->'citation_ids') x
                      WHERE x !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
           OR jsonb_array_length(claim_item->'citation_ids')<>(
               SELECT count(DISTINCT x) FROM jsonb_array_elements_text(claim_item->'citation_ids') x)
    ) THEN
        RAISE EXCEPTION 'model publish claim shape invalid' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM jsonb_array_elements(result_draft->'claims') claim_item
        WHERE (claim_item->>'type'='unknown' AND (claim_item->>'review_status'<>'unknown'
                OR jsonb_array_length(claim_item->'citation_ids')<>0))
           OR (claim_item->>'type'='fact' AND claim_item->>'review_status' NOT IN ('verified','unverified'))
           OR (claim_item->>'type'='inference' AND claim_item->>'review_status'<>'unverified')
           OR (claim_item->>'type' IN ('fact','inference')
               AND jsonb_array_length(claim_item->'citation_ids')=0)
    ) THEN
        RAISE EXCEPTION 'model publish claim review invalid' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM jsonb_array_elements_text(result_draft->'unknowns') unknown_item
        WHERE length(unknown_item) NOT BETWEEN 1 AND 4000
    ) THEN
        RAISE EXCEPTION 'model publish unknown invalid' USING ERRCODE='23514';
    END IF;


    IF o.adapter_version='deepseek-strict-preparation-report-v3' THEN
        binding:=r.input_snapshot->'preparation';
        prep:=result_draft->'preparation';
        IF public.cr_model_plan_valid(r.input_snapshot) IS NOT TRUE
           OR jsonb_typeof(binding) IS DISTINCT FROM 'object'
           OR public.cr_model_keys(prep,ARRAY['schema_version','method','draft_id',
                'draft_digest','sections','limitations']) IS NOT TRUE
           OR prep->>'schema_version' IS DISTINCT FROM 'interview-preparation-report-v1'
           OR prep->>'method' IS DISTINCT FROM 'model-requirement-actions-v1'
           OR prep->'draft_id' IS DISTINCT FROM binding->'draft_id'
           OR prep->'draft_digest' IS DISTINCT FROM binding->'draft_digest'
           OR jsonb_typeof(prep->'sections') IS DISTINCT FROM 'array'
           OR jsonb_typeof(prep->'limitations') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'model preparation binding invalid' USING ERRCODE='23514';
        END IF;
        SELECT snapshot_json,snapshot_sha256,deliverables_json,time_budget_seconds,
               role_id,role_revision,profile_version_id,profile_revision
          INTO saved FROM public.interview_preparation_plans
          WHERE workspace_id=w AND owner_id=actor AND id=(binding->>'draft_id')::uuid;
        IF NOT FOUND OR saved.snapshot_sha256 IS DISTINCT FROM binding->>'draft_digest'
           OR public.cr_model_json_sha(saved.snapshot_json) IS DISTINCT FROM saved.snapshot_sha256
           OR saved.deliverables_json IS DISTINCT FROM binding->'deliverables'
           OR saved.snapshot_json->'deliverables' IS DISTINCT FROM binding->'deliverables'
           OR to_jsonb(saved.time_budget_seconds) IS DISTINCT FROM binding->'time_budget_seconds'
           OR saved.snapshot_json->'time_budget_seconds' IS DISTINCT FROM binding->'time_budget_seconds'
           OR saved.role_id::text IS DISTINCT FROM binding->>'role_id'
           OR to_jsonb(saved.role_revision) IS DISTINCT FROM binding->'role_revision'
           OR saved.profile_version_id::text IS DISTINCT FROM binding->>'profile_version_id'
           OR to_jsonb(saved.profile_revision) IS DISTINCT FROM binding->'profile_revision'
           OR btrim(saved.snapshot_json->'role'->>'title') IS DISTINCT FROM r.input_snapshot->'request'->'job'->>'title'
           OR btrim(replace(replace(saved.snapshot_json->'role'->>'description',E'\r\n',E'\n'),E'\r',E'\n'))
                IS DISTINCT FROM r.input_snapshot->'request'->'job'->>'text'
           OR jsonb_typeof(saved.snapshot_json->'preparation_focus') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'model preparation original unavailable' USING ERRCODE='23514';
        END IF;
        IF jsonb_array_length(prep->'sections')<>jsonb_array_length(binding->'deliverables')
           OR jsonb_array_length(saved.snapshot_json->'preparation_focus') NOT BETWEEN 1 AND 20
           OR jsonb_array_length(prep->'limitations') NOT BETWEEN 1 AND 20 THEN
            RAISE EXCEPTION 'model preparation coverage invalid' USING ERRCODE='23514';
        END IF;
        FOR action IN SELECT value FROM jsonb_array_elements(prep->'limitations') LOOP
            IF jsonb_typeof(action) IS DISTINCT FROM 'string'
               OR length(btrim(action#>>'{}')) NOT BETWEEN 1 AND 4000 THEN
                RAISE EXCEPTION 'model preparation limitation invalid' USING ERRCODE='23514';
            END IF;
        END LOOP;
        section_n:=0;
        FOR section IN SELECT value FROM jsonb_array_elements(prep->'sections') LOOP
            IF public.cr_model_keys(section,ARRAY['kind','items']) IS NOT TRUE
               OR section->'kind' IS DISTINCT FROM binding->'deliverables'->section_n
               OR jsonb_typeof(section->'items') IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'model preparation section invalid' USING ERRCODE='23514';
            END IF;
            IF jsonb_array_length(section->'items')<>jsonb_array_length(saved.snapshot_json->'preparation_focus') THEN
                RAISE EXCEPTION 'model preparation items invalid' USING ERRCODE='23514';
            END IF;
            item_n:=0;
            FOR item IN SELECT value FROM jsonb_array_elements(section->'items') LOOP
                focus:=saved.snapshot_json->'preparation_focus'->item_n;
                IF public.cr_model_keys(item,ARRAY['requirement_line','requirement','background_status',
                    'related_background','actions','citation_ids','material_status']) IS NOT TRUE
                   OR item->'requirement_line' IS DISTINCT FROM focus->'line'
                   OR item->'requirement' IS DISTINCT FROM focus->'role_requirement'
                   OR item->'background_status' IS DISTINCT FROM focus->'status'
                   OR item->'related_background' IS DISTINCT FROM focus->'related_background'
                   OR jsonb_typeof(item->'actions') IS DISTINCT FROM 'array'
                   OR jsonb_typeof(item->'citation_ids') IS DISTINCT FROM 'array' THEN
                    RAISE EXCEPTION 'model preparation item invalid' USING ERRCODE='23514';
                END IF;
                IF jsonb_array_length(item->'actions') NOT BETWEEN 1 AND 6
                   OR jsonb_array_length(item->'citation_ids')>20
                   OR jsonb_array_length(item->'citation_ids')<>(SELECT count(DISTINCT value)
                       FROM jsonb_array_elements(item->'citation_ids'))
                   OR item->>'material_status' IS DISTINCT FROM (CASE
                       WHEN jsonb_array_length(item->'citation_ids')=0 THEN 'not_found'
                       ELSE 'model_referenced' END) THEN
                    RAISE EXCEPTION 'model preparation materials invalid' USING ERRCODE='23514';
                END IF;
                FOR action IN SELECT value FROM jsonb_array_elements(item->'actions') LOOP
                    IF jsonb_typeof(action) IS DISTINCT FROM 'string'
                       OR length(btrim(action#>>'{}')) NOT BETWEEN 1 AND 2000 THEN
                        RAISE EXCEPTION 'model preparation action invalid' USING ERRCODE='23514';
                    END IF;
                END LOOP;
                FOR material IN SELECT value FROM jsonb_array_elements(item->'citation_ids') LOOP
                    IF public.cr_model_uuid_json(material) IS NOT TRUE OR NOT EXISTS (
                        SELECT 1 FROM public.model_run_evidence_seal_items i
                        WHERE i.workspace_id=w AND i.seal_id=seal.id AND to_jsonb(i.chunk_id::text)=material
                          AND binding->'source_version_ids' @> jsonb_build_array(i.source_version_id::text)
                          AND EXISTS (SELECT 1 FROM jsonb_array_elements(result_draft->'claims') cl
                            WHERE cl->>'type'='fact' AND cl->>'review_status'='verified'
                              AND cl->'citation_ids'=jsonb_build_array(i.chunk_id::text))) THEN
                        RAISE EXCEPTION 'model preparation citation invalid' USING ERRCODE='23514';
                    END IF;
                END LOOP;
                item_n:=item_n+1;
            END LOOP;
            section_n:=section_n+1;
        END LOOP;
    END IF;

    body:=result_draft;
    IF body IS DISTINCT FROM result_draft THEN
        RAISE EXCEPTION 'model publish body mismatch' USING ERRCODE='23514';
    END IF;

    citation_count:=0;
    FOR claim IN SELECT value FROM jsonb_array_elements(result_draft->'claims') LOOP
        claim_id:=(claim->>'id')::uuid;
        ordinal_n:=0;
        FOR citation IN SELECT value FROM jsonb_array_elements(claim->'citation_ids') LOOP
            SELECT i.source_id,i.source_version_id,i.chunk_id,ch.text chunk_text,
                   i.locator_json INTO source_row
                FROM public.model_run_evidence_seal_items i
                JOIN public.chunks ch ON ch.workspace_id=i.workspace_id AND ch.id=i.chunk_id
                WHERE i.workspace_id=w AND i.seal_id=seal.id
                  AND i.chunk_id=(citation#>>'{}')::uuid;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'model publish citation mismatch' USING ERRCODE='23514';
            END IF;
            IF claim->>'type'='fact' AND claim->>'review_status'='verified' AND
               (jsonb_array_length(claim->'citation_ids')<>1
                OR claim->>'text' IS DISTINCT FROM source_row.chunk_text) THEN
                RAISE EXCEPTION 'model publish extract mismatch' USING ERRCODE='23514';
            END IF;
            ordinal_n:=ordinal_n+1;
            citation_count:=citation_count+1;
        END LOOP;
    END LOOP;
    IF citation_count<>(
        SELECT count(*) FROM jsonb_array_elements(result_draft->'claims') claim_item,
            jsonb_array_elements_text(claim_item->'citation_ids') cit) THEN
        RAISE EXCEPTION 'model publish citation count mismatch' USING ERRCODE='23514';
    END IF;

    IF clock_timestamp()>=r.lease_until OR t.cancel_requested OR t.pause_requested THEN
        RAISE EXCEPTION 'model publish lease expired' USING ERRCODE='42501';
    END IF;

    SELECT coalesce(max(rr.revision),0)+1 INTO revision FROM public.research_reports rr
        WHERE rr.workspace_id=w AND rr.task_id=t.id;
    SELECT coalesce(max(ev.seq),0)+1 INTO event_seq FROM public.research_task_events ev
        WHERE ev.workspace_id=w AND ev.task_id=t.id;
    report_id:=gen_random_uuid();
    INSERT INTO public.research_reports(workspace_id,id,task_id,run_id,revision,
        schema_version,body_json)
    VALUES (w,report_id,t.id,r.id,revision,'research-report-v1',body);
    FOR claim IN SELECT value FROM jsonb_array_elements(result_draft->'claims') LOOP
        claim_id:=(claim->>'id')::uuid;
        INSERT INTO public.research_claims(workspace_id,report_id,id,claim_type,text,review_status)
        VALUES (w,report_id,claim_id,claim->>'type',claim->>'text',claim->>'review_status');
        ordinal_n:=0;
        FOR citation IN SELECT value FROM jsonb_array_elements(claim->'citation_ids') LOOP
            SELECT i.source_id,i.source_version_id,i.chunk_id,ch.text chunk_text,
                   i.locator_json INTO source_row
                FROM public.model_run_evidence_seal_items i
                JOIN public.chunks ch ON ch.workspace_id=i.workspace_id AND ch.id=i.chunk_id
                WHERE i.workspace_id=w AND i.seal_id=seal.id
                  AND i.chunk_id=(citation#>>'{}')::uuid;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'model publish citation mismatch' USING ERRCODE='23514';
            END IF;
            INSERT INTO public.research_citations(workspace_id,report_id,claim_id,ordinal,
                source_id,source_version_id,chunk_id,quote,locator_json)
            VALUES (w,report_id,claim_id,ordinal_n,source_row.source_id,
                source_row.source_version_id,source_row.chunk_id,source_row.chunk_text,
                source_row.locator_json);
            ordinal_n:=ordinal_n+1;
        END LOOP;
    END LOOP;
    readback_sha:=public.cr_model_json_sha(manifest);
    INSERT INTO public.model_report_publications(workspace_id,run_id,task_id,operation_id,
        report_id,evidence_set_id,plan_digest,result_sha256,readback_sha256)
    VALUES (w,r.id,t.id,o.id,report_id,seal.id,o.plan_digest,o.result_sha256,readback_sha);
    UPDATE public.research_runs SET status='succeeded',lease_owner=NULL,lease_until=NULL,
        finished_at=now_ts,error_code=NULL
    WHERE workspace_id=w AND id=r.id;
    UPDATE public.research_tasks SET status='succeeded',updated_at=now_ts,version=version+1
    WHERE workspace_id=w AND id=t.id;
    INSERT INTO public.research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
    VALUES (w,t.id,event_seq,r.id,'succeeded','{}'::jsonb);
    RETURN jsonb_build_object('report_id',report_id,'run_id',r.id,'task_id',t.id,
        'result_sha256',o.result_sha256,'readback_sha256',readback_sha,'reused',false);
END $$;

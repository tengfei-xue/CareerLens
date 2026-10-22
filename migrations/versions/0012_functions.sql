-- Canonical JSON v1 is recursive, sorted by UTF-8/C keys, integer-only.
-- jsonb::text is never used as the document representation.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles r WHERE rolname='cr_model_ledger_executor'
        AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
        AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
        AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
        AND NOT EXISTS(SELECT 1 FROM pg_class WHERE relowner=r.oid)
        AND NOT EXISTS(SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
        AND NOT EXISTS(SELECT 1 FROM pg_database WHERE datdba=r.oid)) THEN
        RAISE EXCEPTION 'restricted model executor required' USING ERRCODE='42501';
    END IF;
END $$;

CREATE FUNCTION cr_model_canonical(value jsonb) RETURNS text LANGUAGE plpgsql
IMMUTABLE STRICT PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE answer text;
BEGIN
    CASE jsonb_typeof(value)
    WHEN 'object' THEN
        SELECT '{'||coalesce(string_agg(to_json(key)::text||':'||public.cr_model_canonical(val),
            ',' ORDER BY key COLLATE "C"),'')||'}' INTO answer FROM jsonb_each(value) e(key,val);
    WHEN 'array' THEN
        SELECT '['||coalesce(string_agg(public.cr_model_canonical(val),',' ORDER BY ordinal),'')||']'
            INTO answer FROM jsonb_array_elements(value) WITH ORDINALITY e(val,ordinal);
    WHEN 'string' THEN answer := to_json(value #>> '{}')::text;
    WHEN 'number' THEN
        answer := value::text;
        IF answer !~ '^-?(0|[1-9][0-9]*)$' THEN
            RAISE EXCEPTION 'ledger JSON integers required' USING ERRCODE='23514';
        END IF;
    WHEN 'boolean' THEN answer := value::text;
    WHEN 'null' THEN answer := 'null';
    ELSE RAISE EXCEPTION 'ledger JSON invalid' USING ERRCODE='23514';
    END CASE;
    RETURN answer;
END $$;

CREATE FUNCTION cr_model_json_sha(value jsonb) RETURNS text LANGUAGE sql IMMUTABLE STRICT
PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT encode(sha256(convert_to(public.cr_model_canonical(value),'UTF8')),'hex')
$$;

CREATE FUNCTION cr_model_keys(value jsonb, keys text[]) RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path=pg_catalog,public AS $$
    SELECT coalesce(jsonb_typeof(value)='object' AND value ?& keys
        AND value - keys = '{}'::jsonb,false)
$$;

CREATE FUNCTION cr_model_uint(value jsonb, lower_bound numeric, upper_bound numeric)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public AS $$
    SELECT coalesce(CASE WHEN jsonb_typeof(value)='number' AND value::text ~ '^(0|[1-9][0-9]*)$'
        THEN (value::text)::numeric BETWEEN lower_bound AND upper_bound ELSE false END,false)
$$;

CREATE FUNCTION cr_model_price_valid(value jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_keys(value,ARRAY['input_ceiling','output_ceiling','input_rate_micro',
        'output_rate_micro','fixed_micro','rounding','bounds_evidence_sha256'])
    AND public.cr_model_uint(value->'input_ceiling',1,9223372036854775807)
    AND public.cr_model_uint(value->'output_ceiling',1,4096)
    AND public.cr_model_uint(value->'input_rate_micro',1,9223372036854775807)
    AND public.cr_model_uint(value->'output_rate_micro',1,9223372036854775807)
    AND public.cr_model_uint(value->'fixed_micro',0,9223372036854775807)
    AND coalesce(value->>'rounding'='ceil_total_v1'
        AND value->>'bounds_evidence_sha256' ~ '^[0-9a-f]{64}$',false)
$$;

CREATE FUNCTION cr_model_config_valid(value jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_keys(value,ARRAY['provider','model','adapter_version','report_schema',
        'prompt_version','schema_sha256','thinking','max_tokens','max_request_bytes',
        'max_response_bytes','total_timeout_ms','allow_network'])
    AND coalesce(value->>'provider'='deepseek' AND value->>'model'='deepseek-flash'
        AND value->>'adapter_version'='deepseek-strict-report-v1'
        AND value->>'report_schema'='research-report-v1'
        AND value->>'thinking'='disabled' AND jsonb_typeof(value->'allow_network')='boolean'
        AND jsonb_typeof(value->'prompt_version')='string'
        AND char_length(value->>'prompt_version') BETWEEN 1 AND 128
        AND value->>'schema_sha256' ~ '^[0-9a-f]{64}$',false)
    AND public.cr_model_uint(value->'max_tokens',1,4096)
    AND public.cr_model_uint(value->'max_request_bytes',1024,131072)
    AND public.cr_model_uint(value->'max_response_bytes',1024,262144)
    AND public.cr_model_uint(value->'total_timeout_ms',1,60000)
$$;

CREATE FUNCTION cr_model_binding_valid(value jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path=pg_catalog,public AS $$
    SELECT public.cr_model_keys(value,ARRAY['version','workspace_id','task_id','run_id','goal_sha256',
        'plan_revision','plan_digest','config_sha256','payload_sha256','evidence_sha256',
        'account_id','provider','model','endpoint','graph_version'])
    AND coalesce(value->>'version'='model-binding-v1' AND value->>'provider'='deepseek'
        AND value->>'model'='deepseek-flash'
        AND value->>'endpoint'='deepseek-beta-chat-completions'
        AND value->>'graph_version'='research-model-v2'
        AND value->>'goal_sha256' ~ '^[0-9a-f]{64}$'
        AND value->>'plan_digest' ~ '^[0-9a-f]{64}$'
        AND value->>'config_sha256' ~ '^[0-9a-f]{64}$'
        AND value->>'payload_sha256' ~ '^[0-9a-f]{64}$'
        AND value->>'evidence_sha256' ~ '^[0-9a-f]{64}$'
        AND jsonb_typeof(value->'workspace_id')='string'
        AND jsonb_typeof(value->'task_id')='string' AND jsonb_typeof(value->'run_id')='string'
        AND jsonb_typeof(value->'account_id')='string',false)
    AND public.cr_model_uint(value->'plan_revision',1,20)
$$;

REVOKE ALL ON FUNCTION cr_model_canonical(jsonb),cr_model_json_sha(jsonb),
    cr_model_keys(jsonb,text[]),cr_model_uint(jsonb,numeric,numeric),cr_model_price_valid(jsonb),
    cr_model_config_valid(jsonb),cr_model_binding_valid(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cr_model_canonical(jsonb),cr_model_json_sha(jsonb),
    cr_model_keys(jsonb,text[]),cr_model_uint(jsonb,numeric,numeric),cr_model_price_valid(jsonb),
    cr_model_config_valid(jsonb),cr_model_binding_valid(jsonb) TO cr_app,cr_model_ledger_executor;

-- Preserve the historical three-key snapshot and five-key digest when unbound.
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
    IF NOT value ? 'preparation' THEN RETURN true; END IF;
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

CREATE OR REPLACE FUNCTION public.cr_model_plan_payload(snapshot jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path=pg_catalog,public AS $$
    SELECT CASE WHEN snapshot->>'schema_version'='profile-plan-v2'
        THEN jsonb_build_object(
            'schema_version',snapshot->'schema_version',
            'request',snapshot->'request',
            'revision',snapshot->'plan'->'revision',
            'content',snapshot->'plan'->'content',
            'model_consent',snapshot->'plan'->'model_consent')
            || CASE WHEN snapshot ? 'preparation'
                THEN jsonb_build_object('preparation',snapshot->'preparation')
                ELSE '{}'::jsonb END
        ELSE jsonb_build_object(
            'request',snapshot->'request',
            'revision',snapshot->'plan'->'revision',
            'content',snapshot->'plan'->'content')
        END
$$;

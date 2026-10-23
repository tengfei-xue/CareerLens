-- G1-A-U2-R2: consent validity must remain inside the authoritative account window.

CREATE OR REPLACE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0018_model_consent_windows' THEN RETURN false; END IF;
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

CREATE OR REPLACE FUNCTION public.cr_model_consent_deadline_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE a public.model_budget_accounts%ROWTYPE; at_commit timestamptz;
BEGIN
    at_commit:=clock_timestamp();
    SELECT * INTO a FROM public.model_budget_accounts
        WHERE workspace_id=NEW.workspace_id AND id=NEW.account_id;
    IF a.id IS NULL
       OR at_commit<NEW.valid_from OR at_commit>=NEW.expires_at
       OR at_commit<a.valid_from OR at_commit>=a.expires_at
       OR NEW.valid_from<a.valid_from OR NEW.expires_at>a.expires_at THEN
        RAISE EXCEPTION 'model consent window invalid before commit' USING ERRCODE='23514';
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

ALTER FUNCTION public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)
    OWNER TO cr_model_consent_executor;
REVOKE ALL ON FUNCTION public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_confirm_plan(
    uuid,integer,text,text,jsonb) TO cr_app;

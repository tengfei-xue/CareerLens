-- R1b runtime coordinator. 0012_* is frozen; this migration replaces its closed guard.

ALTER TABLE public.tool_operations ADD COLUMN operation_config_json jsonb;
ALTER TABLE public.tool_operations ADD CONSTRAINT ck_model_operation_config
    CHECK (operation_config_json IS NULL OR public.cr_model_config_valid(operation_config_json));

CREATE POLICY model_executor_task_update ON public.research_tasks FOR UPDATE TO cr_model_ledger_executor
    USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id() AND EXISTS
        (SELECT 1 FROM public.workspaces WHERE id=public.cr_workspace_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id() AND EXISTS
        (SELECT 1 FROM public.workspaces WHERE id=public.cr_workspace_id()));
CREATE POLICY model_executor_run_update ON public.research_runs FOR UPDATE TO cr_model_ledger_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id() AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id() AND t.id=task_id AND t.owner_id=public.cr_actor_id()));

CREATE OR REPLACE FUNCTION public.cr_model_r1a_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') AND current_user <> 'cr_model_ledger_executor' THEN
        RAISE EXCEPTION 'model ledger mutation not enabled' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME IN ('tool_attempts','usage_ledger') AND TG_OP='INSERT'
        AND current_user <> 'cr_model_ledger_executor' THEN
        RAISE EXCEPTION 'model coordinator function required' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME='tool_operations' THEN
        IF TG_OP='INSERT' AND (NEW.status<>'PREPARED' OR NEW.result_json IS NOT NULL OR NEW.result_sha256 IS NOT NULL) THEN
            RAISE EXCEPTION 'operation must start PREPARED' USING ERRCODE='23514';
        END IF;
    ELSIF TG_TABLE_NAME='tool_attempts' THEN
        IF TG_OP='INSERT' AND NEW.status<>'STARTED' THEN
            RAISE EXCEPTION 'attempt must start STARTED' USING ERRCODE='23514';
        END IF;
        IF TG_OP='UPDATE' AND (OLD.status<>'STARTED' OR NEW.status NOT IN ('SUCCEEDED','FAILED','UNKNOWN')) THEN
            RAISE EXCEPTION 'attempt transition invalid' USING ERRCODE='23514';
        END IF;
    ELSIF TG_TABLE_NAME='usage_ledger' THEN
        IF TG_OP='INSERT' AND NEW.cost_status<>'RESERVED' THEN
            RAISE EXCEPTION 'usage must start RESERVED' USING ERRCODE='23514';
        END IF;
        IF TG_OP='UPDATE' AND (OLD.cost_status<>'RESERVED' OR NEW.cost_status NOT IN ('REPORTED','UNKNOWN')) THEN
            RAISE EXCEPTION 'usage transition invalid' USING ERRCODE='23514';
        END IF;
    ELSIF TG_TABLE_NAME='approvals' THEN
        IF TG_OP='INSERT' AND NEW.consumed_at IS NOT NULL THEN
            RAISE EXCEPTION 'model reconciliation not enabled' USING ERRCODE='23514';
        END IF;
        IF TG_OP='UPDATE' AND NEW.consumed_at IS NOT NULL AND OLD.consumed_at IS NOT NULL THEN
            RAISE EXCEPTION 'approval already consumed' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_approval_binding_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE operation_row record; account_row record;
BEGIN
    SELECT * INTO operation_row FROM public.tool_operations WHERE workspace_id=NEW.workspace_id AND id=NEW.operation_id;
    SELECT * INTO account_row FROM public.model_budget_accounts WHERE workspace_id=NEW.workspace_id AND id=NEW.account_id;
    IF (NEW.binding_sha256,NEW.payload_sha256,NEW.plan_digest,NEW.operation_version,NEW.pricing_sha256,NEW.actor_id)
        IS DISTINCT FROM (operation_row.binding_sha256,operation_row.payload_sha256,operation_row.plan_digest,
            operation_row.version,account_row.pricing_sha256,account_row.owner_actor_id) THEN
        RAISE EXCEPTION 'model approval binding mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER approvals_binding_guard BEFORE INSERT ON public.approvals
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_approval_binding_guard();
REVOKE ALL ON FUNCTION public.cr_model_approval_binding_guard() FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.cr_model_ledger_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid := NEW.workspace_id; a record; b record; o record; usage_row record; at record; totals record;
    task_rec record; run_rec record; approval_op record; approval_account record; evidence_row record; payload jsonb;
BEGIN
    FOR a IN SELECT * FROM public.model_budget_accounts WHERE workspace_id=w LOOP
        SELECT coalesce(sum(request_units),0) req, coalesce(sum(reserved_input_tokens),0) inp,
            coalesce(sum(reserved_output_tokens),0) outp, coalesce(sum(held_cost_micro),0) held,
            coalesce(sum(settled_cost_micro),0) settled INTO totals
        FROM public.usage_ledger WHERE workspace_id=w AND account_id=a.id;
        IF (a.requests_committed,a.input_tokens_committed,a.output_tokens_committed,a.held_cost_micro,a.settled_cost_micro)
            IS DISTINCT FROM (totals.req,totals.inp,totals.outp,totals.held,totals.settled) THEN
            RAISE EXCEPTION 'model account totals mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR b IN SELECT * FROM public.model_run_budgets WHERE workspace_id=w LOOP
        SELECT * INTO a FROM public.model_budget_accounts WHERE workspace_id=w AND id=b.account_id;
        SELECT * INTO task_rec FROM public.research_tasks WHERE workspace_id=w AND id=b.task_id;
        SELECT * INTO run_rec FROM public.research_runs WHERE workspace_id=w AND id=b.run_id;
        payload := jsonb_build_object('request',run_rec.input_snapshot->'request',
            'revision',run_rec.input_snapshot->'plan'->'revision','content',run_rec.input_snapshot->'plan'->'content');
        IF a.id IS NULL OR task_rec.id IS NULL OR run_rec.id IS NULL OR NOT task_rec.model_ledger_required
            OR NOT run_rec.model_ledger_required OR task_rec.owner_id<>a.owner_actor_id
            OR b.plan_schema IS DISTINCT FROM run_rec.input_snapshot->>'schema_version'
            OR run_rec.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed'
            OR b.plan_revision::text IS DISTINCT FROM run_rec.input_snapshot->'plan'->>'revision'
            OR b.plan_digest IS DISTINCT FROM public.cr_model_json_sha(payload)
            OR b.authorized_by<>task_rec.owner_id OR a.authorized_by<>task_rec.owner_id
            OR b.request_limit>a.request_limit OR b.input_token_limit>a.input_token_limit
            OR b.output_token_limit>a.output_token_limit OR b.cost_limit_micro>a.cost_limit_micro
            OR b.authorized_at>a.expires_at OR b.authorized_at<a.valid_from
            OR (b.config_json->>'max_tokens')::numeric>(a.pricing_json->>'output_ceiling')::numeric THEN
            RAISE EXCEPTION 'model budget binding mismatch' USING ERRCODE='23514';
        END IF;
        SELECT coalesce(sum(ul.request_units),0) req, coalesce(sum(ul.reserved_input_tokens),0) inp,
            coalesce(sum(ul.reserved_output_tokens),0) outp, coalesce(sum(ul.held_cost_micro),0) held,
            coalesce(sum(ul.settled_cost_micro),0) settled INTO totals
        FROM public.usage_ledger ul JOIN public.tool_operations x
          ON x.workspace_id=ul.workspace_id AND x.id=ul.operation_id
        WHERE x.workspace_id=w AND x.run_id=b.run_id;
        IF (b.requests_committed,b.input_tokens_committed,b.output_tokens_committed,b.held_cost_micro,b.settled_cost_micro)
            IS DISTINCT FROM (totals.req,totals.inp,totals.outp,totals.held,totals.settled) THEN
            RAISE EXCEPTION 'model run totals mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR o IN SELECT * FROM public.tool_operations WHERE workspace_id=w LOOP
        SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=o.run_id;
        SELECT * INTO task_rec FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id;
        SELECT * INTO run_rec FROM public.research_runs WHERE workspace_id=w AND id=o.run_id;
        SELECT coalesce(jsonb_agg(jsonb_build_object('ordinal',ordinal,'evidence_id',evidence_id,
            'source_id',source_id,'source_version_id',source_version_id,'chunk_id',chunk_id,
            'source_sha256',source_sha256,'manifest_sha256',manifest_sha256,'chunk_sha256',chunk_sha256,
            'locator_sha256',locator_sha256,'locator_json',locator_json) ORDER BY ordinal),'[]'::jsonb)
            INTO payload FROM public.tool_operation_evidence WHERE workspace_id=w AND operation_id=o.id;
        IF b.run_id IS NULL OR run_rec.graph_version<>'research-model-v2'
            OR o.plan_revision IS DISTINCT FROM b.plan_revision OR o.plan_digest IS DISTINCT FROM b.plan_digest
            OR o.config_sha256 IS DISTINCT FROM b.config_sha256
            OR o.binding_json->>'version' IS DISTINCT FROM 'model-binding-v1'
            OR o.binding_json->>'workspace_id' IS DISTINCT FROM w::text
            OR o.binding_json->>'task_id' IS DISTINCT FROM o.task_id::text
            OR o.binding_json->>'run_id' IS DISTINCT FROM o.run_id::text
            OR o.binding_json->>'account_id' IS DISTINCT FROM o.account_id::text
            OR o.binding_json->>'goal_sha256' IS DISTINCT FROM encode(sha256(convert_to(task_rec.goal,'UTF8')),'hex')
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
        SELECT * INTO at FROM public.tool_attempts WHERE workspace_id=w AND operation_id=o.id;
        SELECT * INTO usage_row FROM public.usage_ledger WHERE workspace_id=w AND operation_id=o.id;
        IF o.status='PREPARED' AND (at.operation_id IS NOT NULL OR usage_row.operation_id IS NOT NULL) THEN
            RAISE EXCEPTION 'prepared operation has consumption' USING ERRCODE='23514';
        END IF;
        IF o.status IN ('STARTED','SUCCEEDED','FAILED','UNKNOWN') AND
            (at.operation_id IS NULL OR usage_row.operation_id IS NULL) THEN
            RAISE EXCEPTION 'operation state missing attempt or usage' USING ERRCODE='23514';
        END IF;
        IF o.status='STARTED' AND (at.status<>'STARTED' OR usage_row.cost_status<>'RESERVED') THEN
            RAISE EXCEPTION 'started operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='SUCCEEDED' AND (at.status<>'SUCCEEDED' OR usage_row.cost_status<>'REPORTED') THEN
            RAISE EXCEPTION 'succeeded operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='FAILED' AND at.status<>'FAILED' THEN
            RAISE EXCEPTION 'failed operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='UNKNOWN' AND (at.status<>'UNKNOWN' OR usage_row.cost_status<>'UNKNOWN') THEN
            RAISE EXCEPTION 'unknown operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status<>'PREPARED' AND o.operation_config_json IS NULL THEN
            RAISE EXCEPTION 'runtime operation config missing' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR evidence_row IN SELECT ap.* FROM public.approvals ap WHERE ap.workspace_id=w LOOP
        SELECT * INTO approval_op FROM public.tool_operations WHERE workspace_id=w AND id=evidence_row.operation_id;
        SELECT * INTO approval_account FROM public.model_budget_accounts WHERE workspace_id=w AND id=evidence_row.account_id;
        IF (evidence_row.binding_sha256,evidence_row.payload_sha256,evidence_row.plan_digest,
            evidence_row.operation_version,evidence_row.pricing_sha256,evidence_row.actor_id)
            IS DISTINCT FROM (approval_op.binding_sha256,approval_op.payload_sha256,approval_op.plan_digest,
                approval_op.version,approval_account.pricing_sha256,approval_account.owner_actor_id) THEN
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
                          WHERE rb.workspace_id=w AND rb.task_id=t.id AND rb.run_id=t.current_run_id)
    ) THEN
        RAISE EXCEPTION 'model flags require matching budget' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_publish_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME='research_tasks' THEN
        IF TG_OP='UPDATE' AND OLD.model_ledger_required AND
            (NOT NEW.model_ledger_required OR NEW.goal<>OLD.goal OR NEW.owner_id<>OLD.owner_id
             OR NEW.workspace_id<>OLD.workspace_id OR NEW.id<>OLD.id) THEN
            RAISE EXCEPTION 'model task binding immutable' USING ERRCODE='23514';
        END IF;
        IF NEW.model_ledger_required AND NEW.status IN ('succeeded','partial') THEN
            RAISE EXCEPTION 'model finalize requires report coordinator' USING ERRCODE='23514';
        END IF;
    ELSIF TG_TABLE_NAME='research_runs' THEN
        SELECT * INTO t FROM public.research_tasks WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
        IF TG_OP='UPDATE' AND OLD.model_ledger_required AND
            (NOT NEW.model_ledger_required OR NEW.input_snapshot<>OLD.input_snapshot
             OR NEW.graph_version<>OLD.graph_version OR NEW.budget<>OLD.budget
             OR NEW.generation<>OLD.generation OR NEW.task_id<>OLD.task_id) THEN
            RAISE EXCEPTION 'model run binding immutable' USING ERRCODE='23514';
        END IF;
        IF (NEW.model_ledger_required OR coalesce(t.model_ledger_required,false)
            OR NEW.graph_version<>'research-v1') AND NEW.status IN ('succeeded','partial') THEN
            RAISE EXCEPTION 'model finalize requires report coordinator' USING ERRCODE='23514';
        END IF;
    ELSE
        SELECT * INTO t FROM public.research_tasks WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
        SELECT * INTO r FROM public.research_runs WHERE workspace_id=NEW.workspace_id AND id=NEW.run_id;
        IF coalesce(t.model_ledger_required,false) OR coalesce(r.model_ledger_required,false)
            OR r.graph_version IS DISTINCT FROM 'research-v1' THEN
            RAISE EXCEPTION 'model report finalize requires coordinator' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_prepare_operation(
    run_key uuid, config_value jsonb, binding_value jsonb, payload_hash text, payload_size integer
) RETURNS TABLE(operation_id uuid, reused boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE w uuid := public.cr_workspace_id(); actor uuid := public.cr_actor_id();
    task_rec record; r record; b record; old record; new_id uuid;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL THEN
        RAISE EXCEPTION 'model prepare denied' USING ERRCODE='42501';
    END IF;
    IF NOT public.cr_model_config_valid(config_value) OR payload_hash !~ '^[0-9a-f]{64}$'
        OR payload_size NOT BETWEEN 1 AND 131072 THEN
        RAISE EXCEPTION 'model prepare input invalid' USING ERRCODE='23514';
    END IF;
    SELECT rt.* INTO task_rec FROM public.research_tasks rt
        JOIN public.research_runs rr ON rr.workspace_id=rt.workspace_id AND rr.task_id=rt.id
        WHERE rt.workspace_id=w AND rr.id=run_key AND rt.owner_id=actor FOR UPDATE OF rt;
    IF task_rec.id IS NULL THEN RAISE EXCEPTION 'model prepare owner denied' USING ERRCODE='42501'; END IF;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=run_key AND task_id=task_rec.id FOR UPDATE;
    SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id FOR UPDATE;
    IF r.id IS NULL OR task_rec.current_run_id<>r.id OR NOT task_rec.model_ledger_required OR NOT r.model_ledger_required
        OR r.graph_version<>'research-model-v2' OR b.run_id IS NULL
        OR b.authorized_by<>actor OR binding_value->>'workspace_id'<>w::text
        OR binding_value->>'task_id'<>task_rec.id::text OR binding_value->>'run_id'<>r.id::text
        OR binding_value->>'account_id'<>b.account_id::text OR binding_value->>'payload_sha256'<>payload_hash
        OR binding_value->>'config_sha256'<>public.cr_model_json_sha(config_value)
        OR binding_value->>'goal_sha256'<>encode(sha256(convert_to(task_rec.goal,'UTF8')),'hex') THEN
        RAISE EXCEPTION 'model prepare binding mismatch' USING ERRCODE='23514';
    END IF;
    SELECT * INTO old FROM public.tool_operations WHERE workspace_id=w AND task_id=task_rec.id
        AND operation_slot='report.generate.v1' FOR UPDATE;
    IF old.id IS NOT NULL THEN
        IF old.run_id<>r.id OR old.binding_sha256<>public.cr_model_json_sha(binding_value)
            OR old.payload_sha256<>payload_hash OR old.operation_config_json IS DISTINCT FROM config_value THEN
            RAISE EXCEPTION 'model operation conflict' USING ERRCODE='23505';
        END IF;
        RETURN QUERY SELECT old.id,true; RETURN;
    END IF;
    new_id := gen_random_uuid();
    INSERT INTO public.tool_operations(workspace_id,id,task_id,run_id,account_id,operation_slot,
        classification,status,plan_revision,plan_digest,binding_json,binding_sha256,payload_sha256,
        payload_bytes,provider,model,adapter_version,report_schema,config_sha256,operation_config_json)
    VALUES (w,new_id,task_rec.id,r.id,b.account_id,'report.generate.v1','paid_model','PREPARED',
        (binding_value->>'plan_revision')::integer,b.plan_digest,binding_value,
        public.cr_model_json_sha(binding_value),payload_hash,payload_size,'deepseek','deepseek-flash',
        'deepseek-strict-report-v1','research-report-v1',public.cr_model_json_sha(config_value),config_value);
    RETURN QUERY SELECT new_id,false;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_start_operation(
    run_key uuid, operation_key uuid, lease_owner text, lease_fence integer
) RETURNS TABLE(permit_id uuid, network_deadline timestamptz, payload_sha256 text, payload_bytes integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE w uuid := public.cr_workspace_id(); actor uuid := public.cr_actor_id();
    t record; r record; b record; a record; o record; cfg record; now_ts timestamptz;
    in_res bigint; out_res bigint; cost_num numeric; permit uuid; deadline timestamptz;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL OR lease_owner IS NULL OR lease_fence IS NULL THEN RAISE EXCEPTION 'model start denied' USING ERRCODE='42501'; END IF;
    SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=operation_key FOR UPDATE;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id AND owner_id=actor FOR UPDATE;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=run_key AND task_id=t.id FOR UPDATE;
    SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id FOR UPDATE;
    SELECT * INTO a FROM public.model_budget_accounts WHERE workspace_id=w AND id=b.account_id FOR UPDATE;
    IF o.id IS NULL OR t.id IS NULL OR r.id IS NULL OR b.run_id IS NULL OR a.id IS NULL
        OR t.current_run_id<>r.id OR o.run_id<>r.id OR o.status<>'PREPARED'
        OR NOT t.model_ledger_required OR NOT r.model_ledger_required OR r.graph_version<>'research-model-v2'
        OR r.status<>'running' OR r.lease_owner IS NULL OR r.lease_until<=clock_timestamp()
        OR r.lease_owner<>lease_owner OR r.fencing_token<>lease_fence
        OR t.cancel_requested OR t.pause_requested OR b.blocked OR a.blocked OR NOT a.enabled
        OR a.valid_from>clock_timestamp() OR a.expires_at<=clock_timestamp() THEN
        RAISE EXCEPTION 'model start authorization denied' USING ERRCODE='42501';
    END IF;
    in_res := b.input_token_limit; out_res := b.output_token_limit;
    cost_num := in_res::numeric*(a.pricing_json->>'input_rate_micro')::numeric
        + out_res::numeric*(a.pricing_json->>'output_rate_micro')::numeric
        + (a.pricing_json->>'fixed_micro')::numeric;
    IF cost_num>9223372036854775807 OR in_res<0 OR out_res<0 THEN RAISE EXCEPTION 'model reserve overflow' USING ERRCODE='22003'; END IF;
    IF b.requests_committed+1>b.request_limit OR b.input_tokens_committed+in_res>b.input_token_limit
        OR b.output_tokens_committed+out_res>b.output_token_limit OR b.held_cost_micro+cost_num::bigint>b.cost_limit_micro
        OR a.requests_committed+1>a.request_limit OR a.input_tokens_committed+in_res>a.input_token_limit
        OR a.output_tokens_committed+out_res>a.output_token_limit OR a.held_cost_micro+cost_num::bigint>a.cost_limit_micro THEN
        RAISE EXCEPTION 'model budget exhausted' USING ERRCODE='54000';
    END IF;
    now_ts := clock_timestamp(); deadline := now_ts + ((o.operation_config_json->>'total_timeout_ms')::integer * interval '1 millisecond');
    IF deadline>now_ts+interval '60 seconds' THEN RAISE EXCEPTION 'model deadline invalid' USING ERRCODE='23514'; END IF;
    permit := gen_random_uuid();
    INSERT INTO public.usage_ledger(workspace_id,operation_id,account_id,pricing_version,pricing_sha256,
        request_units,reserved_input_tokens,reserved_output_tokens,reserved_cost_micro,held_cost_micro,
        settled_cost_micro,cost_status)
    VALUES (w,o.id,a.id,a.pricing_version,a.pricing_sha256,1,in_res,out_res,cost_num::bigint,cost_num::bigint,0,'RESERVED');
    INSERT INTO public.tool_attempts(workspace_id,operation_id,attempt_no,run_id,owner,fencing_token,
        status,started_at,network_deadline)
    VALUES (w,o.id,1,r.id,r.lease_owner,r.fencing_token,'STARTED',now_ts,deadline);
    UPDATE public.tool_operations SET status='STARTED',version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND id=o.id AND status='PREPARED';
    UPDATE public.model_run_budgets SET requests_committed=requests_committed+1,input_tokens_committed=input_tokens_committed+in_res,
        output_tokens_committed=output_tokens_committed+out_res,held_cost_micro=held_cost_micro+cost_num::bigint,version=version+1 WHERE workspace_id=w AND run_id=r.id;
    UPDATE public.model_budget_accounts SET requests_committed=requests_committed+1,input_tokens_committed=input_tokens_committed+in_res,
        output_tokens_committed=output_tokens_committed+out_res,held_cost_micro=held_cost_micro+cost_num::bigint,version=version+1 WHERE workspace_id=w AND id=a.id;
    RETURN QUERY SELECT permit,deadline,o.payload_sha256::text,o.payload_bytes;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_finish_operation(
    operation_key uuid, lease_owner text, lease_fence integer, result_value jsonb, usage_value jsonb,
    http_code integer, provider_id text, response_hash text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE w uuid := public.cr_workspace_id(); actor uuid := public.cr_actor_id(); o record; r record; t record; u record; at record;
    input_n bigint; output_n bigint; estimate numeric;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL OR lease_owner IS NULL OR lease_fence IS NULL THEN RAISE EXCEPTION 'model finish denied' USING ERRCODE='42501'; END IF;
    SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=operation_key FOR UPDATE;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id AND owner_id=actor FOR UPDATE;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=o.run_id AND task_id=t.id FOR UPDATE;
    SELECT * INTO u FROM public.usage_ledger WHERE workspace_id=w AND operation_id=o.id FOR UPDATE;
    SELECT * INTO at FROM public.tool_attempts WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1 FOR UPDATE;
    IF o.status<>'STARTED' OR t.id IS NULL OR r.status<>'running' OR r.lease_owner<>lease_owner
        OR r.fencing_token<>lease_fence OR r.lease_until<=clock_timestamp() THEN
        RAISE EXCEPTION 'model finish fence denied' USING ERRCODE='42501';
    END IF;
    IF result_value IS NULL OR jsonb_typeof(result_value)<>'object' OR public.cr_model_json_sha(result_value) IS NULL
        OR usage_value IS NULL OR jsonb_typeof(usage_value)<>'object' THEN RAISE EXCEPTION 'model result invalid' USING ERRCODE='23514'; END IF;
    IF NOT (usage_value ? 'input_tokens' AND usage_value ? 'output_tokens')
        OR jsonb_typeof(usage_value->'input_tokens')<>'number' OR jsonb_typeof(usage_value->'output_tokens')<>'number' THEN
        RAISE EXCEPTION 'model usage invalid' USING ERRCODE='23514';
    END IF;
    input_n := (usage_value->>'input_tokens')::numeric; output_n := (usage_value->>'output_tokens')::numeric;
    IF input_n<0 OR output_n<0 OR input_n>u.reserved_input_tokens OR output_n>u.reserved_output_tokens THEN
        RAISE EXCEPTION 'model usage exceeds reserve' USING ERRCODE='54000';
    END IF;
    estimate := input_n*(SELECT (pricing_json->>'input_rate_micro')::numeric FROM model_budget_accounts WHERE workspace_id=w AND id=u.account_id)
        + output_n*(SELECT (pricing_json->>'output_rate_micro')::numeric FROM model_budget_accounts WHERE workspace_id=w AND id=u.account_id)
        + (SELECT (pricing_json->>'fixed_micro')::numeric FROM model_budget_accounts WHERE workspace_id=w AND id=u.account_id);
    IF estimate>9223372036854775807 OR estimate<0 THEN RAISE EXCEPTION 'model usage overflow' USING ERRCODE='22003'; END IF;
    UPDATE public.usage_ledger SET cost_status='REPORTED',reported_input_tokens=input_n,reported_output_tokens=output_n,
        reported_estimate_micro=estimate::bigint,updated_at=clock_timestamp(),version=version+1 WHERE workspace_id=w AND operation_id=o.id;
    UPDATE public.tool_attempts SET status='SUCCEEDED',ended_at=clock_timestamp(),http_status=http_code,
        provider_request_id=left(provider_id,128),response_sha256=response_hash WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
    UPDATE public.tool_operations SET status='SUCCEEDED',result_json=result_value,result_sha256=public.cr_model_json_sha(result_value),
        updated_at=clock_timestamp(),version=version+1 WHERE workspace_id=w AND id=o.id AND status='STARTED';
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_fail_operation(
    operation_key uuid, lease_owner text, lease_fence integer, error_value text, http_code integer
)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE w uuid:=public.cr_workspace_id(); o record; r record; t record;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR lease_owner IS NULL OR lease_fence IS NULL THEN RAISE EXCEPTION 'model failure denied' USING ERRCODE='42501'; END IF;
    SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=operation_key FOR UPDATE;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id AND owner_id=public.cr_actor_id() FOR UPDATE;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=o.run_id FOR UPDATE;
    IF o.status<>'STARTED' OR r.status<>'running' OR r.lease_owner<>lease_owner
        OR r.fencing_token<>lease_fence OR r.lease_until<=clock_timestamp() THEN
        RAISE EXCEPTION 'model failure fence denied' USING ERRCODE='42501';
    END IF;
    UPDATE public.usage_ledger SET cost_status='REPORTED',reported_input_tokens=0,reported_output_tokens=0,
        reported_estimate_micro=0,updated_at=clock_timestamp(),version=version+1 WHERE workspace_id=w AND operation_id=o.id;
    UPDATE public.tool_attempts SET status='FAILED',ended_at=clock_timestamp(),error_code=left(error_value,64),http_status=http_code
        WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
    UPDATE public.tool_operations SET status='FAILED',error_code=left(error_value,64),updated_at=clock_timestamp(),version=version+1
        WHERE workspace_id=w AND id=o.id AND status='STARTED';
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_unknown_operation(
    operation_key uuid, lease_owner text, lease_fence integer, error_value text
)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE w uuid:=public.cr_workspace_id(); o record; r record; t record;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR lease_owner IS NULL OR lease_fence IS NULL THEN RAISE EXCEPTION 'model unknown denied' USING ERRCODE='42501'; END IF;
    SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=operation_key FOR UPDATE;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id AND owner_id=public.cr_actor_id() FOR UPDATE;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=o.run_id FOR UPDATE;
    IF o.status<>'STARTED' OR r.status<>'running' OR r.lease_owner<>lease_owner
        OR r.fencing_token<>lease_fence THEN
        RAISE EXCEPTION 'model unknown fence denied' USING ERRCODE='42501';
    END IF;
    UPDATE public.usage_ledger SET cost_status='UNKNOWN',updated_at=clock_timestamp(),version=version+1 WHERE workspace_id=w AND operation_id=o.id;
    UPDATE public.tool_attempts SET status='UNKNOWN',ended_at=clock_timestamp(),error_code=left(error_value,64)
        WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
    UPDATE public.tool_operations SET status='UNKNOWN',error_code=left(error_value,64),updated_at=clock_timestamp(),version=version+1
        WHERE workspace_id=w AND id=o.id AND status='STARTED';
    UPDATE public.model_budget_accounts SET blocked=true,version=version+1 WHERE workspace_id=w AND id=o.account_id;
    UPDATE public.model_run_budgets SET blocked=true,version=version+1 WHERE workspace_id=w AND run_id=o.run_id;
    UPDATE public.research_runs SET status='reconciling',lease_owner=NULL,lease_until=NULL,error_code='model_result_unknown'
        WHERE workspace_id=w AND id=o.run_id AND status='running';
    UPDATE public.research_tasks SET status='reconciling',updated_at=clock_timestamp(),version=version+1
        WHERE workspace_id=w AND id=o.task_id AND status='running';
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_reuse_operation(operation_key uuid, binding_value jsonb, payload_hash text, config_value jsonb)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
    SELECT CASE WHEN o.status='SUCCEEDED' AND o.binding_sha256=public.cr_model_json_sha(binding_value)
        AND o.payload_sha256=payload_hash AND o.operation_config_json=config_value THEN o.result_json ELSE NULL END
    FROM public.tool_operations o WHERE o.workspace_id=public.cr_workspace_id() AND o.id=operation_key
      AND session_user='cr_app'
$$;

ALTER FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer) OWNER TO cr_model_ledger_executor;
ALTER FUNCTION public.cr_model_start_operation(uuid,uuid,text,integer) OWNER TO cr_model_ledger_executor;
ALTER FUNCTION public.cr_model_finish_operation(uuid,text,integer,jsonb,jsonb,integer,text,text) OWNER TO cr_model_ledger_executor;
ALTER FUNCTION public.cr_model_fail_operation(uuid,text,integer,text,integer) OWNER TO cr_model_ledger_executor;
ALTER FUNCTION public.cr_model_unknown_operation(uuid,text,integer,text) OWNER TO cr_model_ledger_executor;
ALTER FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer),public.cr_model_start_operation(uuid,uuid,text,integer),
    public.cr_model_finish_operation(uuid,text,integer,jsonb,jsonb,integer,text,text),public.cr_model_fail_operation(uuid,text,integer,text,integer),
    public.cr_model_unknown_operation(uuid,text,integer,text),public.cr_model_reuse_operation(uuid,jsonb,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer),public.cr_model_start_operation(uuid,uuid,text,integer),
    public.cr_model_finish_operation(uuid,text,integer,jsonb,jsonb,integer,text,text),public.cr_model_fail_operation(uuid,text,integer,text,integer),
    public.cr_model_unknown_operation(uuid,text,integer,text),public.cr_model_reuse_operation(uuid,jsonb,text,jsonb) TO cr_app;

GRANT INSERT,UPDATE ON public.tool_operations,public.tool_attempts,public.usage_ledger TO cr_model_ledger_executor;
GRANT UPDATE ON public.model_budget_accounts,public.model_run_budgets TO cr_model_ledger_executor;
GRANT UPDATE(status,version,updated_at,cancel_requested,pause_requested)
    ON public.research_tasks TO cr_model_ledger_executor;
GRANT UPDATE(status,lease_owner,lease_until,started_at,finished_at,error_code,fencing_token)
    ON public.research_runs TO cr_model_ledger_executor;
GRANT EXECUTE ON FUNCTION public.cr_model_json_sha(jsonb),public.cr_model_config_valid(jsonb),public.cr_model_binding_valid(jsonb)
    TO cr_model_ledger_executor;

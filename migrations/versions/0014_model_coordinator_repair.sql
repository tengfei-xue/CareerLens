-- R1b-R2: append-only repair; historical obligations are preserved.
CREATE OR REPLACE FUNCTION public.cr_model_ledger_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid := NEW.workspace_id; a record; b record; o record; usage_row record; at record; totals record;
    task_rec record; run_rec record; approval_op record; approval_account record; evidence_row record; evidence_state record; payload jsonb;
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
        IF o.status='SUCCEEDED' AND (at.status<>'SUCCEEDED' OR usage_row.cost_status NOT IN ('REPORTED','UNKNOWN')) THEN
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
    FOR evidence_row IN SELECT * FROM public.tool_operation_evidence WHERE workspace_id=w
        AND TG_TABLE_NAME='tool_operation_evidence' AND operation_id=(to_jsonb(NEW)->>'operation_id')::uuid
        AND ordinal=(to_jsonb(NEW)->>'ordinal')::integer LOOP
        SELECT v.content_hash,v.manifest_sha256,v.storage_format,v.index_status,c.content_hash chunk_hash,
            c.locator_json,src.status source_status INTO evidence_state FROM public.source_versions v
            JOIN public.chunks c ON c.workspace_id=v.workspace_id AND c.source_version_id=v.id
            JOIN public.sources src ON src.workspace_id=v.workspace_id AND src.id=v.source_id
            WHERE v.workspace_id=w AND v.id=evidence_row.source_version_id AND v.source_id=evidence_row.source_id AND c.id=evidence_row.chunk_id;
        IF evidence_state IS NULL OR evidence_state.storage_format<>'sha256-v1' OR evidence_state.index_status<>'ready'
            OR evidence_state.source_status<>'active' OR evidence_state.content_hash<>evidence_row.source_sha256
            OR evidence_state.manifest_sha256 IS DISTINCT FROM evidence_row.manifest_sha256 OR evidence_state.chunk_hash<>evidence_row.chunk_sha256
            OR evidence_state.locator_json<>evidence_row.locator_json THEN
            RAISE EXCEPTION 'model evidence binding mismatch' USING ERRCODE='23514';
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

-- v1 remains readable for history; actual wrapper sends require explicit v2.
ALTER FUNCTION public.cr_model_config_valid(jsonb) RENAME TO cr_model_config_v1_valid;
CREATE FUNCTION public.cr_model_config_valid(value jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path=pg_catalog,public AS $$
SELECT coalesce(public.cr_model_config_v1_valid(value) OR (
    value->>'config_version'='model-config-v2'
    AND public.cr_model_config_v1_valid(value - ARRAY['config_version','connect_timeout_ms','io_timeout_ms',
        'max_evidence','max_evidence_bytes','max_total_evidence_bytes','max_requests','max_input_bytes','max_output_tokens'])
    AND public.cr_model_uint(value->'connect_timeout_ms',1,10000)
    AND public.cr_model_uint(value->'io_timeout_ms',1,30000)
    AND public.cr_model_uint(value->'max_evidence',0,20)
    AND public.cr_model_uint(value->'max_evidence_bytes',1,16000)
    AND public.cr_model_uint(value->'max_total_evidence_bytes',1,64000)
    AND public.cr_model_uint(value->'max_requests',1,1)
    AND public.cr_model_uint(value->'max_input_bytes',1,131072)
    AND public.cr_model_uint(value->'max_output_tokens',1,4096)),false)
$$;
REVOKE ALL ON FUNCTION public.cr_model_config_valid(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_config_valid(jsonb) TO cr_app,cr_model_ledger_executor;
-- Rebind existing CHECK expressions to the versioned dispatcher, retaining v1 rows.
ALTER TABLE public.tool_operations DROP CONSTRAINT ck_model_operation_config;
ALTER TABLE public.tool_operations ADD CONSTRAINT ck_model_operation_config
    CHECK (operation_config_json IS NULL OR public.cr_model_config_valid(operation_config_json));
ALTER TABLE public.model_run_budgets DROP CONSTRAINT ck_model_run_config;
ALTER TABLE public.model_run_budgets ADD CONSTRAINT ck_model_run_config CHECK (
    plan_schema='profile-plan-v1' AND plan_revision>0 AND plan_digest ~ '^[0-9a-f]{64}$'
    AND authorization_digest ~ '^[0-9a-f]{64}$' AND config_sha256=public.cr_model_json_sha(config_json)
    AND public.cr_model_config_valid(config_json));

-- Column UPDATE grants support row locks only. No executor membership or general DML.
GRANT UPDATE(id) ON public.users,public.memberships,public.workspaces,public.sources,public.source_versions,public.chunks TO cr_model_ledger_executor;
GRANT SELECT ON public.sources,public.source_versions,public.chunks TO cr_model_ledger_executor;
GRANT INSERT ON public.tool_operation_evidence TO cr_model_ledger_executor;
CREATE POLICY model_executor_source ON public.sources FOR SELECT TO cr_model_ledger_executor
 USING (workspace_id=public.cr_workspace_id() AND EXISTS(SELECT 1 FROM public.workspaces WHERE id=public.cr_workspace_id()));
CREATE POLICY model_executor_version ON public.source_versions FOR SELECT TO cr_model_ledger_executor
 USING (workspace_id=public.cr_workspace_id() AND EXISTS(SELECT 1 FROM public.workspaces WHERE id=public.cr_workspace_id()));
CREATE POLICY model_executor_chunk ON public.chunks FOR SELECT TO cr_model_ledger_executor
 USING (workspace_id=public.cr_workspace_id() AND EXISTS(SELECT 1 FROM public.workspaces WHERE id=public.cr_workspace_id()));

CREATE FUNCTION public.cr_model_lock_context(run_key uuid) RETURNS public.research_runs
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id(); r public.research_runs; t public.research_tasks; account_key uuid;
BEGIN
 IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL THEN RAISE EXCEPTION 'model access denied' USING ERRCODE='42501'; END IF;
 PERFORM 1 FROM public.users WHERE id=actor AND status='active' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'model user denied' USING ERRCODE='42501'; END IF;
 PERFORM 1 FROM public.memberships WHERE workspace_id=w AND user_id=actor AND status='active' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'model membership denied' USING ERRCODE='42501'; END IF;
 PERFORM 1 FROM public.workspaces WHERE id=w AND status='active' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'model workspace denied' USING ERRCODE='42501'; END IF;
 SELECT rt.* INTO t FROM public.research_tasks rt WHERE rt.workspace_id=w AND rt.owner_id=actor
   AND rt.id=(SELECT task_id FROM public.research_runs WHERE workspace_id=w AND id=run_key) FOR UPDATE;
 IF t.id IS NULL THEN RAISE EXCEPTION 'model task denied' USING ERRCODE='42501'; END IF;
 SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=run_key AND task_id=t.id FOR UPDATE;
 SELECT account_id INTO account_key FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id;
 PERFORM 1 FROM public.model_budget_accounts WHERE workspace_id=w AND id=account_key FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'model account denied' USING ERRCODE='42501'; END IF;
 PERFORM 1 FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id FOR UPDATE;
 RETURN r;
END $$;

CREATE FUNCTION public.cr_model_check_evidence(operation_key uuid) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid:=public.cr_workspace_id(); e record; s record; v record; c record;
BEGIN
 -- Lock each class in sorted key order before inspecting the complete sealed list.
 PERFORM 1 FROM public.sources WHERE workspace_id=w AND id IN
   (SELECT source_id FROM public.tool_operation_evidence WHERE workspace_id=w AND operation_id=operation_key) ORDER BY id FOR SHARE;
 PERFORM 1 FROM public.source_versions WHERE workspace_id=w AND id IN
   (SELECT source_version_id FROM public.tool_operation_evidence WHERE workspace_id=w AND operation_id=operation_key) ORDER BY id FOR SHARE;
 PERFORM 1 FROM public.chunks WHERE workspace_id=w AND id IN
   (SELECT chunk_id FROM public.tool_operation_evidence WHERE workspace_id=w AND operation_id=operation_key) ORDER BY id FOR SHARE;
 FOR e IN SELECT * FROM public.tool_operation_evidence WHERE workspace_id=w AND operation_id=operation_key ORDER BY ordinal LOOP
   SELECT * INTO s FROM public.sources WHERE workspace_id=w AND id=e.source_id;
   SELECT * INTO v FROM public.source_versions WHERE workspace_id=w AND id=e.source_version_id AND source_id=e.source_id;
   SELECT * INTO c FROM public.chunks WHERE workspace_id=w AND id=e.chunk_id AND source_version_id=e.source_version_id;
   IF s.id IS NULL OR v.id IS NULL OR c.id IS NULL OR s.status<>'active' OR v.index_status<>'ready'
      OR v.published_at IS NULL OR v.storage_format<>'sha256-v1' OR v.content_hash<>e.source_sha256
      OR v.manifest_sha256 IS DISTINCT FROM e.manifest_sha256 OR c.content_hash<>e.chunk_sha256
      OR c.locator_json IS DISTINCT FROM e.locator_json OR public.cr_model_json_sha(c.locator_json)<>e.locator_sha256 THEN
      RAISE EXCEPTION 'model evidence unavailable' USING ERRCODE='42501';
   END IF;
 END LOOP;
END $$;

-- State events contain only identifiers, status and digest. Entry points hold the task lock.
GRANT SELECT,INSERT ON public.research_task_events TO cr_model_ledger_executor;
CREATE POLICY model_executor_event ON public.research_task_events FOR ALL TO cr_model_ledger_executor
 USING (workspace_id=public.cr_workspace_id() AND EXISTS(SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id() AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
 WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS(SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id() AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE FUNCTION public.cr_model_state_event() RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP='INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
   INSERT INTO public.research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
   SELECT NEW.workspace_id,NEW.task_id,coalesce(max(seq),0)+1,NEW.run_id,'model_operation_state',
     jsonb_build_object('operation_id',NEW.id,'status',NEW.status,'binding_sha256',NEW.binding_sha256)
   FROM public.research_task_events WHERE workspace_id=NEW.workspace_id AND task_id=NEW.task_id;
 END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.cr_model_state_event() FROM PUBLIC;
CREATE TRIGGER tool_operation_state_event AFTER INSERT OR UPDATE ON public.tool_operations
 FOR EACH ROW EXECUTE FUNCTION public.cr_model_state_event();

CREATE FUNCTION public.cr_model_assert_active(operation_key uuid, lease_owner text, lease_fence integer, original_attempt boolean, evidence_check boolean) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid:=public.cr_workspace_id(); o record; t record; r record; a record; b record; at public.tool_attempts;
BEGIN
 SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=operation_key;
 SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id AND owner_id=public.cr_actor_id();
 SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=o.run_id;
 SELECT * INTO a FROM public.model_budget_accounts WHERE workspace_id=w AND id=o.account_id;
 SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=o.run_id;
 IF o.id IS NULL OR t.id IS NULL OR r.id IS NULL OR a.id IS NULL OR b.run_id IS NULL
    OR t.current_run_id IS DISTINCT FROM r.id OR NOT t.model_ledger_required OR NOT r.model_ledger_required
    OR r.graph_version<>'research-model-v2' OR r.status<>'running' OR t.cancel_requested OR t.pause_requested
    OR r.lease_owner IS DISTINCT FROM lease_owner OR r.fencing_token IS DISTINCT FROM lease_fence
    OR lease_owner IS NULL OR lease_fence IS NULL OR r.lease_until IS NULL OR r.lease_until<=clock_timestamp()
    OR NOT a.enabled OR a.blocked OR b.blocked OR a.valid_from>clock_timestamp() OR a.expires_at<=clock_timestamp()
    OR a.owner_actor_id<>public.cr_actor_id() OR b.authorized_by<>public.cr_actor_id()
    OR o.operation_config_json IS DISTINCT FROM b.config_json OR o.config_sha256<>b.config_sha256 THEN
    RAISE EXCEPTION 'model authorization denied' USING ERRCODE='42501';
 END IF;
 IF original_attempt THEN
   SELECT * INTO at FROM public.tool_attempts WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
   IF at.operation_id IS NULL OR at.status<>'STARTED' OR at.owner IS DISTINCT FROM lease_owner
      OR at.fencing_token IS DISTINCT FROM lease_fence OR at.network_deadline<=clock_timestamp() THEN
      RAISE EXCEPTION 'model original attempt denied' USING ERRCODE='42501';
   END IF;
 END IF;
 IF evidence_check THEN PERFORM public.cr_model_check_evidence(o.id); END IF;
 -- clock_timestamp after all potentially blocking source locks.
 IF r.lease_until<=clock_timestamp() OR (original_attempt AND at.network_deadline<=clock_timestamp()) THEN
   RAISE EXCEPTION 'model deadline denied' USING ERRCODE='42501';
 END IF;
END $$;
CREATE OR REPLACE FUNCTION public.cr_model_prepare_operation(
 run_key uuid, config_value jsonb, binding_value jsonb, payload_hash text, payload_size integer, evidence_value jsonb
) RETURNS TABLE(operation_id uuid,reused boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); r record; t record; b record; old record; e record; new_id uuid;
BEGIN
 r:=public.cr_model_lock_context(run_key);
 SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=r.task_id;
 SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id;
 IF NOT public.cr_model_config_valid(config_value) OR payload_hash !~ '^[0-9a-f]{64}$' OR payload_size NOT BETWEEN 1 AND 131072
    OR config_value IS DISTINCT FROM b.config_json OR evidence_value IS NULL OR jsonb_typeof(evidence_value) IS DISTINCT FROM 'array' OR jsonb_array_length(evidence_value)>20
    OR t.current_run_id IS DISTINCT FROM r.id OR r.status<>'running' OR t.cancel_requested OR t.pause_requested
    OR r.lease_until IS NULL OR r.lease_until<=clock_timestamp() THEN
   RAISE EXCEPTION 'model prepare invalid' USING ERRCODE='23514';
 END IF;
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
 public.cr_model_json_sha(binding_value),payload_hash,payload_size,'deepseek','deepseek-flash','deepseek-strict-report-v1','research-report-v1',b.config_sha256,config_value);
 FOR e IN SELECT * FROM jsonb_to_recordset(evidence_value) AS x(ordinal integer,evidence_id text,source_id uuid,source_version_id uuid,chunk_id uuid,
 source_sha256 text,manifest_sha256 text,chunk_sha256 text,locator_sha256 text,locator_json jsonb) LOOP
   INSERT INTO public.tool_operation_evidence VALUES(w,new_id,e.ordinal,e.evidence_id,e.source_id,e.source_version_id,e.chunk_id,
     e.source_sha256,e.manifest_sha256,e.chunk_sha256,e.locator_sha256,e.locator_json);
 END LOOP;
 PERFORM public.cr_model_assert_active(new_id,r.lease_owner,r.fencing_token,false,true);
 RETURN QUERY SELECT new_id,false;
END $$;
-- Replace the old five-argument entry point with a wrapper using identical checks.
CREATE OR REPLACE FUNCTION public.cr_model_prepare_operation(run_key uuid,config_value jsonb,binding_value jsonb,payload_hash text,payload_size integer)
RETURNS TABLE(operation_id uuid,reused boolean) LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
 SELECT * FROM public.cr_model_prepare_operation(run_key,config_value,binding_value,payload_hash,payload_size,'[]'::jsonb)
$$;

CREATE OR REPLACE FUNCTION public.cr_model_start_operation(run_key uuid,operation_key uuid,lease_owner text,lease_fence integer)
RETURNS TABLE(permit_id uuid,network_deadline timestamptz,payload_sha256 text,payload_bytes integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); r record; a record; b record; o record; in_res bigint; out_res bigint; cost_num numeric; deadline timestamptz; now_ts timestamptz;
BEGIN
 r:=public.cr_model_lock_context(run_key);
 SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=operation_key AND run_id=r.id FOR UPDATE;
 PERFORM public.cr_model_assert_active(o.id,lease_owner,lease_fence,false,true);
 SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id;
 SELECT * INTO a FROM public.model_budget_accounts WHERE workspace_id=w AND id=b.account_id;
 IF o.id IS NULL OR o.status<>'PREPARED' THEN RAISE EXCEPTION 'model already consumed' USING ERRCODE='42501'; END IF;
 in_res:=(a.pricing_json->>'input_ceiling')::bigint; out_res:=(o.operation_config_json->>'max_tokens')::bigint;
 cost_num:=ceil((in_res::numeric*(a.pricing_json->>'input_rate_micro')::numeric+out_res::numeric*(a.pricing_json->>'output_rate_micro')::numeric)/1000000)
     +(a.pricing_json->>'fixed_micro')::numeric;
 IF cost_num>9223372036854775807 OR cost_num<0 THEN RAISE EXCEPTION 'model reserve overflow' USING ERRCODE='22003'; END IF;
 IF b.requests_committed::numeric+1>b.request_limit OR b.input_tokens_committed::numeric+in_res>b.input_token_limit
   OR b.output_tokens_committed::numeric+out_res>b.output_token_limit OR b.held_cost_micro::numeric+b.settled_cost_micro+cost_num>b.cost_limit_micro
   OR a.requests_committed::numeric+1>a.request_limit OR a.input_tokens_committed::numeric+in_res>a.input_token_limit
   OR a.output_tokens_committed::numeric+out_res>a.output_token_limit OR a.held_cost_micro::numeric+a.settled_cost_micro+cost_num>a.cost_limit_micro THEN
   RAISE EXCEPTION 'model budget exhausted' USING ERRCODE='54000';
 END IF;
 now_ts:=clock_timestamp(); deadline:=now_ts+((o.operation_config_json->>'total_timeout_ms')::integer*interval '1 millisecond');
 IF r.lease_until<deadline+interval '5 seconds' THEN RAISE EXCEPTION 'model lease too short' USING ERRCODE='42501'; END IF;
 INSERT INTO public.usage_ledger(workspace_id,operation_id,account_id,pricing_version,pricing_sha256,request_units,reserved_input_tokens,reserved_output_tokens,
 reserved_cost_micro,held_cost_micro,settled_cost_micro,cost_status) VALUES(w,o.id,a.id,a.pricing_version,a.pricing_sha256,1,in_res,out_res,cost_num::bigint,cost_num::bigint,0,'RESERVED');
 INSERT INTO public.tool_attempts(workspace_id,operation_id,attempt_no,run_id,owner,fencing_token,status,started_at,network_deadline)
 VALUES(w,o.id,1,r.id,lease_owner,lease_fence,'STARTED',now_ts,deadline);
 UPDATE public.model_budget_accounts SET requests_committed=requests_committed+1,input_tokens_committed=input_tokens_committed+in_res,
 output_tokens_committed=output_tokens_committed+out_res,held_cost_micro=held_cost_micro+cost_num::bigint,version=version+1 WHERE workspace_id=w AND id=a.id;
 UPDATE public.model_run_budgets SET requests_committed=requests_committed+1,input_tokens_committed=input_tokens_committed+in_res,
 output_tokens_committed=output_tokens_committed+out_res,held_cost_micro=held_cost_micro+cost_num::bigint,version=version+1 WHERE workspace_id=w AND run_id=r.id;
 UPDATE public.tool_operations SET status='STARTED',version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND id=o.id;
 RETURN QUERY SELECT gen_random_uuid(),deadline,o.payload_sha256::text,o.payload_bytes;
END $$;

CREATE FUNCTION public.cr_model_lock_operation(operation_key uuid) RETURNS public.tool_operations
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid:=public.cr_workspace_id(); o public.tool_operations; run_key uuid;
BEGIN
 SELECT run_id INTO run_key FROM public.tool_operations WHERE workspace_id=w AND id=operation_key;
 PERFORM public.cr_model_lock_context(run_key);
 SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=operation_key FOR UPDATE;
 PERFORM 1 FROM public.tool_attempts WHERE workspace_id=w AND operation_id=o.id FOR UPDATE;
 PERFORM 1 FROM public.usage_ledger WHERE workspace_id=w AND operation_id=o.id FOR UPDATE;
 RETURN o;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_finish_operation(operation_key uuid,lease_owner text,lease_fence integer,result_value jsonb,usage_value jsonb,
 http_code integer,provider_id text,response_hash text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); o record; u record; a record; input_n bigint; output_n bigint; estimate numeric; valid_usage boolean; breach boolean:=false;
BEGIN
 o:=public.cr_model_lock_operation(operation_key);
 PERFORM public.cr_model_assert_active(o.id,lease_owner,lease_fence,true,true);
 IF o.status<>'STARTED' OR result_value IS NULL OR jsonb_typeof(result_value)<>'object' THEN
   RAISE EXCEPTION 'model finish invalid' USING ERRCODE='23514';
 END IF;
 SELECT * INTO u FROM public.usage_ledger WHERE workspace_id=w AND operation_id=o.id;
 SELECT * INTO a FROM public.model_budget_accounts WHERE workspace_id=w AND id=o.account_id;
 valid_usage:=public.cr_model_keys(usage_value,ARRAY['input_tokens','output_tokens'])
   AND public.cr_model_uint(usage_value->'input_tokens',0,9223372036854775807) AND public.cr_model_uint(usage_value->'output_tokens',0,9223372036854775807);
 IF valid_usage THEN
   input_n:=(usage_value->>'input_tokens')::bigint; output_n:=(usage_value->>'output_tokens')::bigint;
   breach:=input_n>u.reserved_input_tokens OR output_n>u.reserved_output_tokens;
   estimate:=ceil((input_n::numeric*(a.pricing_json->>'input_rate_micro')::numeric+output_n::numeric*(a.pricing_json->>'output_rate_micro')::numeric)/1000000)
      +(a.pricing_json->>'fixed_micro')::numeric;
   IF estimate>9223372036854775807 THEN breach:=true; END IF;
 END IF;
 UPDATE public.usage_ledger SET cost_status=CASE WHEN valid_usage AND NOT breach THEN 'REPORTED' ELSE 'UNKNOWN' END,
 reported_input_tokens=CASE WHEN valid_usage AND NOT breach THEN input_n END,reported_output_tokens=CASE WHEN valid_usage AND NOT breach THEN output_n END,
 reported_estimate_micro=CASE WHEN valid_usage AND NOT breach THEN estimate::bigint END,version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND operation_id=o.id;
 IF breach THEN
   UPDATE public.model_budget_accounts SET breached=true,blocked=true,version=version+1 WHERE workspace_id=w AND id=o.account_id;
   UPDATE public.model_run_budgets SET breached=true,blocked=true,version=version+1 WHERE workspace_id=w AND run_id=o.run_id;
 END IF;
 UPDATE public.tool_attempts SET status='SUCCEEDED',ended_at=clock_timestamp(),http_status=http_code,
 provider_request_id=left(provider_id,128),response_sha256=response_hash,error_code=CASE WHEN breach THEN 'model_usage_exceeds_bound' END WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
 UPDATE public.tool_operations SET status='SUCCEEDED',result_json=result_value,result_sha256=public.cr_model_json_sha(result_value),version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND id=o.id;
 RETURN true;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_fail_operation(operation_key uuid,lease_owner text,lease_fence integer,error_value text,http_code integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); o record;
BEGIN
 o:=public.cr_model_lock_operation(operation_key);
 -- Negative evidence failure may be recorded after source revocation, never after lost actor/fence/control.
 PERFORM public.cr_model_assert_active(o.id,lease_owner,lease_fence,true,false);
 IF o.status<>'STARTED' THEN RAISE EXCEPTION 'model failure denied' USING ERRCODE='42501'; END IF;
 UPDATE public.usage_ledger SET cost_status='UNKNOWN',version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND operation_id=o.id;
 UPDATE public.tool_attempts SET status='FAILED',ended_at=clock_timestamp(),error_code=left(error_value,64),http_status=http_code WHERE workspace_id=w AND operation_id=o.id AND attempt_no=1;
 UPDATE public.tool_operations SET status='FAILED',error_code=left(error_value,64),version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND id=o.id;
 RETURN true;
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
 IF t.current_run_id=o.run_id AND NOT t.cancel_requested AND NOT t.pause_requested AND r.status='running' THEN
   UPDATE public.research_runs SET status='reconciling',lease_owner=NULL,lease_until=NULL,error_code='model_result_unknown' WHERE workspace_id=w AND id=o.run_id;
   UPDATE public.research_tasks SET status='reconciling',version=version+1,updated_at=clock_timestamp() WHERE workspace_id=w AND id=o.task_id;
 END IF;
 RETURN true;
END $$;

CREATE FUNCTION public.cr_model_before_send(operation_key uuid,lease_owner text,lease_fence integer,payload_hash text,payload_size integer,config_value jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE o record;
BEGIN
 o:=public.cr_model_lock_operation(operation_key);
 PERFORM public.cr_model_assert_active(o.id,lease_owner,lease_fence,true,true);
 IF o.status<>'STARTED' OR o.payload_sha256 IS DISTINCT FROM payload_hash OR o.payload_bytes IS DISTINCT FROM payload_size
   OR o.operation_config_json IS DISTINCT FROM config_value THEN RAISE EXCEPTION 'model send binding invalid' USING ERRCODE='23514'; END IF;
END $$;

DO $$ DECLARE f record; BEGIN
 FOR f IN SELECT oid::regprocedure signature,proname FROM pg_proc WHERE pronamespace='public'::regnamespace AND proname IN (
 'cr_model_lock_context','cr_model_check_evidence','cr_model_assert_active','cr_model_lock_operation','cr_model_before_send') LOOP
   EXECUTE format('ALTER FUNCTION %s OWNER TO cr_model_ledger_executor',f.signature);
   EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC,cr_app',f.signature);
 END LOOP;
END $$;
ALTER FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb),
 public.cr_model_before_send(uuid,text,integer,text,integer,jsonb) TO cr_app;
DO $$ DECLARE tab text; pred text; BEGIN
 FOREACH tab IN ARRAY ARRAY['users','memberships','workspaces','sources','source_versions','chunks'] LOOP
  pred:=CASE tab WHEN 'users' THEN 'id=public.cr_actor_id() AND status=''active'''
   WHEN 'memberships' THEN 'workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id() AND status=''active'''
   WHEN 'workspaces' THEN 'id=public.cr_workspace_id() AND status=''active'''
   ELSE 'workspace_id=public.cr_workspace_id() AND EXISTS(SELECT 1 FROM public.workspaces WHERE id=public.cr_workspace_id())' END;
  EXECUTE format('CREATE POLICY %I ON public.%I FOR UPDATE TO cr_model_ledger_executor USING (%s) WITH CHECK (%s)', 'model_executor_lock_'||tab,tab,pred,pred);
 END LOOP;
END $$;
-- Reuse requires an explicit current lease, never inferred ownership for a caller.
CREATE FUNCTION public.cr_model_reuse_operation(operation_key uuid,binding_value jsonb,payload_hash text,config_value jsonb,lease_owner text,lease_fence integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE o record;
BEGIN
 o:=public.cr_model_lock_operation(operation_key);
 IF o.status<>'SUCCEEDED' OR o.binding_sha256<>public.cr_model_json_sha(binding_value) OR o.payload_sha256<>payload_hash
   OR o.operation_config_json IS DISTINCT FROM config_value THEN RETURN NULL; END IF;
 PERFORM public.cr_model_assert_active(o.id,lease_owner,lease_fence,false,true);
 IF o.result_sha256 IS DISTINCT FROM public.cr_model_json_sha(o.result_json) THEN RAISE EXCEPTION 'model result digest invalid' USING ERRCODE='23514'; END IF;
 RETURN o.result_json;
END $$;
ALTER FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb,text,integer) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb,text,integer) TO cr_app;
DROP FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb);
CREATE FUNCTION public.cr_model_validate_start_binding(operation_key uuid,run_key uuid,binding_value jsonb,config_value jsonb,payload_hash text,payload_size integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE o record;
BEGIN
 o:=public.cr_model_lock_operation(operation_key);
 IF o.id IS NULL OR o.run_id IS DISTINCT FROM run_key OR o.binding_json IS DISTINCT FROM binding_value
   OR o.operation_config_json IS DISTINCT FROM config_value OR o.payload_sha256 IS DISTINCT FROM payload_hash
   OR o.payload_bytes IS DISTINCT FROM payload_size THEN
   RAISE EXCEPTION 'model start binding invalid' USING ERRCODE='23514';
 END IF;
END $$;
ALTER FUNCTION public.cr_model_validate_start_binding(uuid,uuid,jsonb,jsonb,text,integer) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_validate_start_binding(uuid,uuid,jsonb,jsonb,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_validate_start_binding(uuid,uuid,jsonb,jsonb,text,integer) TO cr_app;

-- Narrow transitions never permit changing an authorization or sealed input.
CREATE FUNCTION public.cr_model_history_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'model history immutable' USING ERRCODE='23514'; END IF;
 IF TG_TABLE_NAME IN ('tool_operation_evidence','approvals') AND TG_OP='UPDATE' THEN
   RAISE EXCEPTION 'model evidence and approvals immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='UPDATE' THEN
   IF TG_TABLE_NAME IN ('model_budget_accounts','model_run_budgets') THEN
     IF (TG_TABLE_NAME='model_budget_accounts' AND NOT (to_jsonb(OLD)->>'enabled')::boolean AND (to_jsonb(NEW)->>'enabled')::boolean)
       OR (to_jsonb(NEW)-ARRAY['requests_committed','input_tokens_committed','output_tokens_committed','held_cost_micro','settled_cost_micro','blocked','breached','version','enabled'])
        IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['requests_committed','input_tokens_committed','output_tokens_committed','held_cost_micro','settled_cost_micro','blocked','breached','version','enabled'])
       OR NEW.requests_committed<OLD.requests_committed OR NEW.input_tokens_committed<OLD.input_tokens_committed
       OR NEW.output_tokens_committed<OLD.output_tokens_committed OR NEW.held_cost_micro<OLD.held_cost_micro
       OR NEW.settled_cost_micro<>OLD.settled_cost_micro OR (OLD.blocked AND NOT NEW.blocked) OR (OLD.breached AND NOT NEW.breached) THEN
       RAISE EXCEPTION 'model authorization immutable' USING ERRCODE='23514';
     END IF;
   ELSIF TG_TABLE_NAME='tool_operations' THEN
     IF (to_jsonb(NEW)-ARRAY['status','result_json','result_sha256','error_code','version','updated_at'])
        IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','result_json','result_sha256','error_code','version','updated_at'])
       OR NOT ((OLD.status='PREPARED' AND NEW.status='STARTED') OR
               (OLD.status='STARTED' AND NEW.status IN ('SUCCEEDED','FAILED','UNKNOWN'))) THEN
       RAISE EXCEPTION 'model operation history immutable' USING ERRCODE='23514';
     END IF;
   ELSIF TG_TABLE_NAME='tool_attempts' THEN
     IF (to_jsonb(NEW)-ARRAY['status','ended_at','error_code','http_status','response_sha256','provider_request_id'])
        IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','ended_at','error_code','http_status','response_sha256','provider_request_id']) THEN
       RAISE EXCEPTION 'model attempt identity immutable' USING ERRCODE='23514';
     END IF;
   ELSIF TG_TABLE_NAME='usage_ledger' THEN
     IF (to_jsonb(NEW)-ARRAY['cost_status','reported_input_tokens','reported_output_tokens','reported_estimate_micro','version','updated_at'])
        IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['cost_status','reported_input_tokens','reported_output_tokens','reported_estimate_micro','version','updated_at']) THEN
       RAISE EXCEPTION 'model reservation immutable' USING ERRCODE='23514';
     END IF;
   END IF;
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.cr_model_history_guard() FROM PUBLIC;
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['model_budget_accounts','model_run_budgets','tool_operations','tool_operation_evidence','tool_attempts','usage_ledger','approvals'] LOOP
   EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.cr_model_history_guard()',tab||'_history_guard',tab);
 END LOOP;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_r1a_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
    -- Maintenance may revoke once, without altering the sealed authorization.
    IF TG_TABLE_NAME='model_budget_accounts' AND TG_OP='UPDATE' AND current_user<>'cr_model_ledger_executor'
       AND (to_jsonb(OLD)->>'enabled')::boolean AND NOT (to_jsonb(NEW)->>'enabled')::boolean
       AND (to_jsonb(NEW)-ARRAY['enabled','version'])=(to_jsonb(OLD)-ARRAY['enabled','version'])
       AND (to_jsonb(NEW)->>'version')::integer=(to_jsonb(OLD)->>'version')::integer+1 THEN RETURN NEW; END IF;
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

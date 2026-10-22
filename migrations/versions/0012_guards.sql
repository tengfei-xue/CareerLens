-- R1a intentionally has no runtime write entry points or HTTP permits.
CREATE FUNCTION cr_model_r1a_guard() RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
BEGIN
    IF TG_OP='DELETE' OR TG_OP='UPDATE' THEN
        -- Configuration and history are immutable in R1a. Later coordinators need
        -- separately reviewed transitions, not a session flag to bypass this guard.
        RAISE EXCEPTION 'model ledger mutation not enabled' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME IN ('tool_attempts','usage_ledger') THEN
        RAISE EXCEPTION 'model coordinator not enabled' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME='tool_operations' THEN
        IF NEW.status<>'PREPARED' OR NEW.result_json IS NOT NULL OR NEW.result_sha256 IS NOT NULL THEN
            RAISE EXCEPTION 'model coordinator not enabled' USING ERRCODE='23514';
        END IF;
    ELSIF TG_TABLE_NAME='approvals' THEN
        IF NEW.consumed_at IS NOT NULL THEN
            RAISE EXCEPTION 'model reconciliation not enabled' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION cr_model_publish_guard() RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME='research_tasks' THEN
        IF TG_OP='UPDATE' AND OLD.model_ledger_required THEN
            IF NOT NEW.model_ledger_required OR NEW.goal<>OLD.goal OR NEW.owner_id<>OLD.owner_id
                OR NEW.workspace_id<>OLD.workspace_id OR NEW.id<>OLD.id THEN
                RAISE EXCEPTION 'model task binding immutable' USING ERRCODE='23514';
            END IF;
        END IF;
        IF NEW.model_ledger_required THEN
            IF current_user IN ('cr_app','cr_model_ledger_executor') AND NEW.owner_id IS DISTINCT FROM public.cr_actor_id() THEN
                RAISE EXCEPTION 'model owner required' USING ERRCODE='42501';
            END IF;
            IF current_user IN ('cr_app','cr_model_ledger_executor') AND
                (TG_OP='INSERT' OR NOT OLD.model_ledger_required) THEN
                RAISE EXCEPTION 'model activation requires maintenance' USING ERRCODE='42501';
            END IF;
            IF NEW.status IN ('succeeded','partial') THEN
                RAISE EXCEPTION 'model finalize not enabled' USING ERRCODE='23514';
            END IF;
        END IF;
    ELSIF TG_TABLE_NAME='research_runs' THEN
        SELECT * INTO t FROM public.research_tasks WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
        IF TG_OP='UPDATE' AND OLD.model_ledger_required AND
            (NOT NEW.model_ledger_required OR NEW.workspace_id<>OLD.workspace_id OR NEW.id<>OLD.id
            OR NEW.task_id<>OLD.task_id OR NEW.input_snapshot<>OLD.input_snapshot
            OR NEW.graph_version<>OLD.graph_version OR NEW.budget<>OLD.budget OR NEW.generation<>OLD.generation) THEN
            RAISE EXCEPTION 'model run binding immutable' USING ERRCODE='23514';
        END IF;
        IF NEW.model_ledger_required OR coalesce(t.model_ledger_required,false)
            OR NEW.graph_version<>'research-v1' THEN
            IF NEW.status IN ('succeeded','partial') THEN
                RAISE EXCEPTION 'model finalize not enabled' USING ERRCODE='23514';
            END IF;
            IF current_user IN ('cr_app','cr_model_ledger_executor') AND
                (TG_OP='INSERT' OR (NEW.model_ledger_required AND NOT OLD.model_ledger_required)
                OR t.owner_id IS DISTINCT FROM public.cr_actor_id()) THEN
                RAISE EXCEPTION 'model run maintenance/owner required' USING ERRCODE='42501';
            END IF;
        END IF;
    ELSE
        -- Reports are final business artifacts, not a staging area for model output.
        SELECT * INTO t FROM public.research_tasks WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
        SELECT * INTO r FROM public.research_runs WHERE workspace_id=NEW.workspace_id AND id=NEW.run_id;
        IF coalesce(t.model_ledger_required,false) OR coalesce(r.model_ledger_required,false)
            OR r.graph_version IS DISTINCT FROM 'research-v1' THEN
            RAISE EXCEPTION 'model report finalize not enabled' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER model_task_guard BEFORE INSERT OR UPDATE ON research_tasks
    FOR EACH ROW EXECUTE FUNCTION cr_model_publish_guard();
CREATE TRIGGER model_run_guard BEFORE INSERT OR UPDATE ON research_runs
    FOR EACH ROW EXECUTE FUNCTION cr_model_publish_guard();
CREATE TRIGGER model_report_guard BEFORE INSERT ON research_reports
    FOR EACH ROW EXECUTE FUNCTION cr_model_publish_guard();

CREATE FUNCTION cr_model_ledger_consistent() RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
DECLARE w uuid := NEW.workspace_id; a record; b record; o record; e record;
    totals record; s record; task record; run record; payload jsonb;
BEGIN
    -- Deferred checks see the entire committed transaction, including its flags.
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
        SELECT * INTO task FROM public.research_tasks WHERE workspace_id=w AND id=b.task_id;
        SELECT * INTO run FROM public.research_runs WHERE workspace_id=w AND id=b.run_id;
        payload := jsonb_build_object('request',run.input_snapshot->'request',
            'revision',run.input_snapshot->'plan'->'revision','content',run.input_snapshot->'plan'->'content');
        IF a.id IS NULL OR task.id IS NULL OR run.id IS NULL OR NOT task.model_ledger_required
            OR NOT run.model_ledger_required OR task.owner_id<>a.owner_actor_id
            OR b.plan_schema IS DISTINCT FROM run.input_snapshot->>'schema_version'
            OR run.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed'
            OR b.plan_revision::text IS DISTINCT FROM run.input_snapshot->'plan'->>'revision'
            OR b.plan_digest IS DISTINCT FROM public.cr_model_json_sha(payload)
            OR b.authorized_by<>task.owner_id OR a.authorized_by<>task.owner_id
            OR b.request_limit>a.request_limit OR b.input_token_limit>a.input_token_limit
            OR b.output_token_limit>a.output_token_limit OR b.cost_limit_micro>a.cost_limit_micro
            OR b.authorized_at>a.expires_at OR b.authorized_at<a.valid_from
            OR (b.config_json->>'max_tokens')::numeric>(a.pricing_json->>'output_ceiling')::numeric THEN
            RAISE EXCEPTION 'model budget binding mismatch' USING ERRCODE='23514';
        END IF;
        SELECT coalesce(sum(u.request_units),0) req, coalesce(sum(u.reserved_input_tokens),0) inp,
            coalesce(sum(u.reserved_output_tokens),0) outp, coalesce(sum(u.held_cost_micro),0) held,
            coalesce(sum(u.settled_cost_micro),0) settled INTO totals FROM public.usage_ledger u
            JOIN public.tool_operations op ON op.workspace_id=u.workspace_id AND op.id=u.operation_id
            WHERE op.workspace_id=w AND op.run_id=b.run_id;
        IF (b.requests_committed,b.input_tokens_committed,b.output_tokens_committed,b.held_cost_micro,b.settled_cost_micro)
            IS DISTINCT FROM (totals.req,totals.inp,totals.outp,totals.held,totals.settled) THEN
            RAISE EXCEPTION 'model run totals mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    IF EXISTS (SELECT 1 FROM public.research_runs r JOIN public.research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
        WHERE r.workspace_id=w AND r.model_ledger_required AND (current_user<>'cr_app' OR t.owner_id=public.cr_actor_id())
        AND NOT EXISTS (SELECT 1 FROM public.model_run_budgets rb WHERE rb.workspace_id=w AND rb.run_id=r.id))
        OR EXISTS (SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=w AND t.model_ledger_required
            AND (current_user<>'cr_app' OR t.owner_id=public.cr_actor_id())
            AND NOT EXISTS (SELECT 1 FROM public.model_run_budgets rb WHERE rb.workspace_id=w
                AND rb.task_id=t.id AND rb.run_id=t.current_run_id)) THEN
        RAISE EXCEPTION 'model flags require matching budget' USING ERRCODE='23514';
    END IF;
    FOR o IN SELECT * FROM public.tool_operations WHERE workspace_id=w LOOP
        SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=o.run_id;
        SELECT * INTO task FROM public.research_tasks WHERE workspace_id=w AND id=o.task_id;
        SELECT * INTO run FROM public.research_runs WHERE workspace_id=w AND id=o.run_id;
        SELECT coalesce(jsonb_agg(jsonb_build_object('ordinal',ordinal,'evidence_id',evidence_id,
            'source_id',source_id,'source_version_id',source_version_id,'chunk_id',chunk_id,
            'source_sha256',source_sha256,'manifest_sha256',manifest_sha256,'chunk_sha256',chunk_sha256,
            'locator_sha256',locator_sha256,'locator_json',locator_json) ORDER BY ordinal),'[]'::jsonb)
            INTO payload FROM public.tool_operation_evidence WHERE workspace_id=w AND operation_id=o.id;
        IF b.run_id IS NULL OR run.graph_version<>'research-model-v2'
            OR (o.plan_revision,o.plan_digest,o.config_sha256) IS DISTINCT FROM (b.plan_revision,b.plan_digest,b.config_sha256)
            OR o.binding_json IS DISTINCT FROM jsonb_build_object('version','model-binding-v1',
                'workspace_id',w,'task_id',o.task_id,'run_id',o.run_id,'account_id',o.account_id,
                'goal_sha256',encode(sha256(convert_to(task.goal,'UTF8')),'hex'),
                'plan_revision',o.plan_revision,'plan_digest',o.plan_digest,'config_sha256',o.config_sha256,
                'payload_sha256',o.payload_sha256,'evidence_sha256',public.cr_model_json_sha(payload),
                'provider',o.provider,'model',o.model,'endpoint','deepseek-beta-chat-completions',
                'graph_version',run.graph_version) THEN
            RAISE EXCEPTION 'model operation binding mismatch' USING ERRCODE='23514';
        END IF;
        -- Post-PREPARED transitions are intentionally blocked in this unit.
        IF o.status<>'PREPARED' OR EXISTS (SELECT 1 FROM public.tool_attempts WHERE workspace_id=w AND operation_id=o.id)
            OR EXISTS (SELECT 1 FROM public.usage_ledger WHERE workspace_id=w AND operation_id=o.id) THEN
            RAISE EXCEPTION 'model coordinator not enabled' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR e IN SELECT * FROM public.tool_operation_evidence WHERE workspace_id=w
        AND TG_TABLE_NAME='tool_operation_evidence' AND operation_id=(to_jsonb(NEW)->>'operation_id')::uuid
        AND ordinal=(to_jsonb(NEW)->>'ordinal')::integer LOOP
        SELECT v.content_hash,v.manifest_sha256,v.storage_format,v.index_status,c.content_hash chunk_hash,
            c.locator_json,src.status source_status INTO s FROM public.source_versions v
            JOIN public.chunks c ON c.workspace_id=v.workspace_id AND c.source_version_id=v.id
            JOIN public.sources src ON src.workspace_id=v.workspace_id AND src.id=v.source_id
            WHERE v.workspace_id=w AND v.id=e.source_version_id AND v.source_id=e.source_id AND c.id=e.chunk_id;
        IF s IS NULL OR s.storage_format<>'sha256-v1' OR s.index_status<>'ready'
            OR s.source_status<>'active' OR s.content_hash<>e.source_sha256
            OR s.manifest_sha256 IS DISTINCT FROM e.manifest_sha256 OR s.chunk_hash<>e.chunk_sha256
            OR s.locator_json<>e.locator_json THEN
            RAISE EXCEPTION 'model evidence binding mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR e IN SELECT ap.* FROM public.approvals ap WHERE ap.workspace_id=w LOOP
        SELECT * INTO o FROM public.tool_operations WHERE workspace_id=w AND id=e.operation_id;
        SELECT * INTO a FROM public.model_budget_accounts WHERE workspace_id=w AND id=e.account_id;
        IF (e.binding_sha256,e.payload_sha256,e.plan_digest,e.operation_version,e.pricing_sha256,e.actor_id)
            IS DISTINCT FROM (o.binding_sha256,o.payload_sha256,o.plan_digest,o.version,a.pricing_sha256,a.owner_actor_id) THEN
            RAISE EXCEPTION 'model approval binding mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    RETURN NULL;
END $$;

DO $$ DECLARE tab text; pred text; BEGIN
    FOREACH tab IN ARRAY ARRAY['model_budget_accounts','model_run_budgets','tool_operations',
        'tool_operation_evidence','tool_attempts','usage_ledger','approvals'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',tab);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',tab);
        pred := 'workspace_id=public.cr_workspace_id() AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=public.cr_workspace_id()) AND ';
        IF tab='model_budget_accounts' THEN
            pred := pred||'owner_actor_id=public.cr_actor_id()';
        ELSIF tab IN ('model_run_budgets','tool_operations') THEN
            pred := pred||'EXISTS (SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id() AND t.id=task_id AND t.owner_id=public.cr_actor_id() AND t.model_ledger_required)';
        ELSE
            pred := pred||'EXISTS (SELECT 1 FROM public.tool_operations o WHERE o.workspace_id=public.cr_workspace_id() AND o.id=operation_id)';
        END IF;
        EXECUTE format('CREATE POLICY %I ON public.%I TO cr_app,cr_model_ledger_executor USING (%s) WITH CHECK (%s)',tab||'_owner',tab,pred,pred);
        EXECUTE format('GRANT SELECT ON public.%I TO cr_app,cr_model_ledger_executor',tab);
        EXECUTE format('CREATE TRIGGER %I BEFORE INSERT OR UPDATE OR DELETE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.cr_model_r1a_guard()',tab||'_r1a_guard',tab);
        EXECUTE format('CREATE CONSTRAINT TRIGGER %I AFTER INSERT OR UPDATE ON public.%I DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.cr_model_ledger_consistent()',tab||'_consistent',tab);
    END LOOP;
END $$;

CREATE CONSTRAINT TRIGGER model_task_consistent AFTER INSERT OR UPDATE ON research_tasks
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION cr_model_ledger_consistent();
CREATE CONSTRAINT TRIGGER model_run_consistent AFTER INSERT OR UPDATE ON research_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION cr_model_ledger_consistent();

-- Read-only validator is the only SECURITY DEFINER entry point in R1a.
GRANT USAGE ON SCHEMA public TO cr_model_ledger_executor;
GRANT SELECT ON users,memberships,workspaces,research_tasks,research_runs TO cr_model_ledger_executor;
GRANT EXECUTE ON FUNCTION cr_actor_id(),cr_workspace_id() TO cr_model_ledger_executor;
CREATE POLICY model_executor_membership ON memberships FOR SELECT TO cr_model_ledger_executor
    USING (workspace_id=cr_workspace_id() AND user_id=cr_actor_id() AND status='active');
CREATE POLICY model_executor_user ON users FOR SELECT TO cr_model_ledger_executor
    USING (id=cr_actor_id() AND status='active' AND EXISTS (SELECT 1 FROM memberships m
        WHERE m.workspace_id=cr_workspace_id() AND m.user_id=users.id));
CREATE POLICY model_executor_workspace ON workspaces FOR SELECT TO cr_model_ledger_executor
    USING (id=cr_workspace_id() AND status='active' AND EXISTS (SELECT 1 FROM memberships m
        JOIN users u ON u.id=m.user_id WHERE m.workspace_id=workspaces.id AND m.user_id=cr_actor_id()));
CREATE POLICY model_executor_task ON research_tasks FOR SELECT TO cr_model_ledger_executor
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id() AND EXISTS
        (SELECT 1 FROM workspaces WHERE id=cr_workspace_id()));
CREATE POLICY model_executor_run ON research_runs FOR SELECT TO cr_model_ledger_executor
    USING (workspace_id=cr_workspace_id() AND EXISTS (SELECT 1 FROM research_tasks t
        WHERE t.workspace_id=cr_workspace_id() AND t.id=task_id AND t.owner_id=cr_actor_id()));

CREATE FUNCTION cr_model_validate_budget(run_key uuid) RETURNS uuid LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE answer uuid;
BEGIN
    IF session_user<>'cr_app' OR public.cr_actor_id() IS NULL OR public.cr_workspace_id() IS NULL THEN
        RAISE EXCEPTION 'model budget access denied' USING ERRCODE='42501';
    END IF;
    SELECT b.account_id INTO answer FROM public.model_run_budgets b
        JOIN public.model_budget_accounts a ON a.workspace_id=b.workspace_id AND a.id=b.account_id
        JOIN public.research_runs r ON r.workspace_id=b.workspace_id AND r.id=b.run_id
        JOIN public.research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
        WHERE b.workspace_id=public.cr_workspace_id() AND b.run_id=run_key
        AND t.owner_id=public.cr_actor_id() AND t.current_run_id=r.id
        AND t.model_ledger_required AND r.model_ledger_required
        AND a.enabled AND NOT a.blocked AND NOT b.blocked
        AND a.valid_from<=clock_timestamp() AND a.expires_at>clock_timestamp();
    IF answer IS NULL THEN
        RAISE EXCEPTION 'model budget access denied' USING ERRCODE='42501';
    END IF;
    -- Validation is NOT a send permit, even for an enabled account.
    RETURN answer;
END $$;
ALTER FUNCTION cr_model_validate_budget(uuid) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION cr_model_validate_budget(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cr_model_validate_budget(uuid) TO cr_app;
REVOKE ALL ON FUNCTION cr_model_r1a_guard(),cr_model_publish_guard(),cr_model_ledger_consistent() FROM PUBLIC;

-- A v2 model run can only execute with exactly one budget and one consent.
-- cr_model_confirm_plan deliberately returns the existing receipt for a plan
-- that is already confirmed, so it cannot authorize a child generation. The
-- retry entrypoint below copies the parent authorization onto a new run while
-- preserving the confirmed plan, its hashes, and every submitted answer batch.

CREATE OR REPLACE FUNCTION public.cr_model_retry_task(
    task_key uuid,
    expected_version integer,
    parent_run_key uuid,
    request_key uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id();
    t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    b public.model_run_budgets%ROWTYPE; c public.model_run_consents%ROWTYPE;
    child uuid:=gen_random_uuid(); snapshot jsonb; plan jsonb; digest text;
    retry_count integer; outbox_key uuid; receipt jsonb; event_payload jsonb;
    answer record; batch_count integer;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL THEN
        RAISE EXCEPTION 'model retry access denied' USING ERRCODE='42501';
    END IF;
    IF task_key IS NULL OR parent_run_key IS NULL OR request_key IS NULL
       OR expected_version IS NULL OR expected_version<1 THEN
        RAISE EXCEPTION 'model retry request invalid' USING ERRCODE='23514';
    END IF;
    PERFORM 1 FROM public.users WHERE id=actor AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'model retry user denied' USING ERRCODE='42501'; END IF;
    PERFORM 1 FROM public.memberships
        WHERE workspace_id=w AND user_id=actor AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'model retry membership denied' USING ERRCODE='42501'; END IF;
    PERFORM 1 FROM public.workspaces WHERE id=w AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'model retry workspace denied' USING ERRCODE='42501'; END IF;

    SELECT * INTO t FROM public.research_tasks
        WHERE workspace_id=w AND id=task_key AND owner_id=actor FOR UPDATE;
    IF t.id IS NULL THEN RAISE EXCEPTION 'model retry task denied' USING ERRCODE='P0404'; END IF;
    IF t.version IS DISTINCT FROM expected_version THEN
        RAISE EXCEPTION 'model retry version conflict' USING ERRCODE='P0409';
    END IF;
    IF t.current_run_id IS DISTINCT FROM parent_run_key THEN
        RAISE EXCEPTION 'model retry run conflict' USING ERRCODE='P0409';
    END IF;
    SELECT * INTO r FROM public.research_runs
        WHERE workspace_id=w AND id=parent_run_key AND task_id=t.id FOR UPDATE;
    IF r.id IS NULL THEN RAISE EXCEPTION 'model retry run denied' USING ERRCODE='P0404'; END IF;

    -- The request id is the idempotency key. The first transaction wins; a
    -- replay returns the same child and never creates a second outbox row.
    SELECT e.payload INTO receipt FROM public.research_task_events e
        WHERE workspace_id=w AND task_id=t.id AND event_type='retry_scheduled'
          AND e.payload->>'request_id'=request_key::text
        ORDER BY e.seq DESC LIMIT 1;
    IF FOUND THEN
        IF (receipt->>'expected_version')::integer IS DISTINCT FROM expected_version
           OR (receipt->>'parent_run_id')::uuid IS DISTINCT FROM parent_run_key THEN
            RAISE EXCEPTION 'model retry request conflict' USING ERRCODE='P0409';
        END IF;
        RETURN jsonb_build_object('task_id',receipt->'task_id','run_id',receipt->'run_id',
            'generation',receipt->'generation','version',receipt->'version');
    END IF;

    IF t.status<>'failed' OR r.status<>'failed'
       OR t.cancel_requested OR t.pause_requested
       OR NOT t.model_ledger_required OR NOT r.model_ledger_required
       OR r.graph_version<>'research-model-v2'
       OR r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
       OR r.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed'
       OR public.cr_model_plan_valid(r.input_snapshot) IS NOT TRUE THEN
        RAISE EXCEPTION 'model retry not allowed' USING ERRCODE='23514';
    END IF;
    IF r.error_code IS NULL OR r.error_code IN ('model_result_unknown','model_state_write_failed') THEN
        RAISE EXCEPTION 'model retry outcome unknown' USING ERRCODE='23514';
    END IF;
    SELECT count(*) INTO retry_count FROM public.research_task_events
        WHERE workspace_id=w AND task_id=t.id AND event_type='retry_scheduled';
    IF retry_count>=2 THEN
        RAISE EXCEPTION 'model retry limit' USING ERRCODE='23514';
    END IF;

    IF EXISTS (SELECT 1 FROM public.research_reports
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id)
       OR EXISTS (SELECT 1 FROM public.tool_operations
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id)
       OR EXISTS (SELECT 1 FROM public.research_outbox_events
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id AND published_at IS NULL)
       OR EXISTS (SELECT 1 FROM public.task_user_questions
            WHERE workspace_id=w AND task_id=t.id AND run_id=r.id AND submitted_at IS NULL)
       OR EXISTS (SELECT 1 FROM public.research_reports
            WHERE workspace_id=w AND task_id=t.id) THEN
        RAISE EXCEPTION 'model retry not safe' USING ERRCODE='23514';
    END IF;

    SELECT * INTO b FROM public.model_run_budgets
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    SELECT * INTO c FROM public.model_run_consents
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id;
    digest:=public.cr_model_plan_digest(r.input_snapshot);
    IF b.run_id IS NULL OR c.run_id IS NULL
       OR b.account_id IS DISTINCT FROM c.account_id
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
        RAISE EXCEPTION 'model retry authorization mismatch' USING ERRCODE='23514';
    END IF;

    SELECT count(*) INTO batch_count FROM public.task_user_questions
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id AND owner_id=t.owner_id;
    IF batch_count<>(
        SELECT count(*) FROM public.task_user_questions
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id) THEN
        RAISE EXCEPTION 'model retry answer owner mismatch' USING ERRCODE='23514';
    END IF;
    FOR answer IN SELECT batch_no,plan_digest,questions_json,answers_json,
            submitted_request_id,submitted_at
        FROM public.task_user_questions
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id
        ORDER BY batch_no LOOP
        IF answer.submitted_at IS NULL THEN
            RAISE EXCEPTION 'model retry answers required' USING ERRCODE='23514';
        END IF;
    END LOOP;

    snapshot:=r.input_snapshot;
    INSERT INTO public.research_runs(
        workspace_id,id,task_id,parent_run_id,generation,status,graph_version,
        model_ledger_required,input_snapshot,budget)
    VALUES(w,child,t.id,r.id,r.generation+1,'queued',r.graph_version,
        r.model_ledger_required,snapshot,r.budget);

    FOR answer IN SELECT batch_no,plan_digest,questions_json,answers_json,
            submitted_request_id,submitted_at
        FROM public.task_user_questions
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id
        ORDER BY batch_no LOOP
        INSERT INTO public.task_user_questions(
            workspace_id,owner_id,task_id,run_id,batch_no,revision,plan_digest,
            questions_json,answers_json)
        VALUES(w,t.owner_id,t.id,child,answer.batch_no,1,answer.plan_digest,
            answer.questions_json,'[]'::jsonb);
        UPDATE public.task_user_questions SET
            answers_json=answer.answers_json,revision=2,
            submitted_request_id=answer.submitted_request_id,
            submitted_at=answer.submitted_at,updated_at=now()
        WHERE workspace_id=w AND run_id=child AND batch_no=answer.batch_no;
    END LOOP;

    INSERT INTO public.model_run_budgets(
        workspace_id,run_id,task_id,account_id,plan_schema,plan_revision,plan_digest,
        authorization_digest,authorized_by,authorized_at,config_json,config_sha256,
        request_limit,input_token_limit,output_token_limit,cost_limit_micro)
    VALUES(w,child,t.id,b.account_id,b.plan_schema,b.plan_revision,b.plan_digest,
        b.authorization_digest,b.authorized_by,b.authorized_at,b.config_json,
        b.config_sha256,b.request_limit,b.input_token_limit,b.output_token_limit,
        b.cost_limit_micro);
    INSERT INTO public.model_run_consents(
        workspace_id,run_id,task_id,account_id,plan_revision,plan_digest,
        consent_version,consent_json,consent_sha256,config_json,config_sha256,
        pricing_sha256,authorization_digest,valid_from,expires_at,confirmed_by,confirmed_at)
    VALUES(w,child,t.id,c.account_id,c.plan_revision,c.plan_digest,
        c.consent_version,c.consent_json,c.consent_sha256,c.config_json,c.config_sha256,
        c.pricing_sha256,c.authorization_digest,c.valid_from,c.expires_at,
        c.confirmed_by,c.confirmed_at);

    UPDATE public.research_tasks SET
        current_run_id=child,status='queued',cancel_requested=false,
        pause_requested=false,updated_at=now(),version=t.version+1
    WHERE workspace_id=w AND id=t.id AND current_run_id=r.id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'model retry task changed' USING ERRCODE='P0409';
    END IF;

    receipt:=jsonb_build_object('task_id',t.id,'run_id',child,
        'generation',r.generation+1,'version',t.version+1);
    event_payload:=receipt||jsonb_build_object('request_id',request_key,
        'expected_version',expected_version,'parent_run_id',r.id);
    INSERT INTO public.research_task_events(
        workspace_id,task_id,seq,run_id,event_type,payload)
    SELECT w,t.id,coalesce(max(seq),0)+1,child,'retry_scheduled',event_payload
    FROM public.research_task_events WHERE workspace_id=w AND task_id=t.id;
    INSERT INTO public.research_task_events(
        workspace_id,task_id,seq,run_id,event_type,payload)
    SELECT w,t.id,coalesce(max(seq),0)+1,child,'plan_confirmed',
        jsonb_build_object('task_id',t.id,'run_id',child,
            'plan_revision',snapshot->'plan'->'revision',
            'plan_digest',digest,'status','confirmed')
    FROM public.research_task_events WHERE workspace_id=w AND task_id=t.id;
    outbox_key:=gen_random_uuid();
    INSERT INTO public.research_outbox_events(
        id,workspace_id,task_id,run_id,event_type,payload)
    VALUES(outbox_key,w,t.id,child,'research.run',
        jsonb_build_object('workspace_id',w,'actor_id',t.owner_id,'task_id',t.id,
            'run_id',child,'generation',r.generation+1));
    RETURN receipt;
END $$;

ALTER FUNCTION public.cr_model_retry_task(uuid,integer,uuid,uuid)
    OWNER TO cr_model_consent_executor;
REVOKE ALL ON FUNCTION public.cr_model_retry_task(uuid,integer,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_retry_task(uuid,integer,uuid,uuid) TO cr_app;

GRANT SELECT,INSERT,UPDATE ON public.task_user_questions TO cr_model_consent_executor;
GRANT INSERT ON public.research_runs TO cr_model_consent_executor;
GRANT SELECT ON public.research_reports TO cr_model_consent_executor;
DROP POLICY IF EXISTS model_consent_retry_questions ON public.task_user_questions;
CREATE POLICY model_consent_retry_questions ON public.task_user_questions
    FOR ALL TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
DROP POLICY IF EXISTS model_consent_retry_report_read ON public.research_reports;
CREATE POLICY model_consent_retry_report_read ON public.research_reports
    FOR SELECT TO cr_model_consent_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));

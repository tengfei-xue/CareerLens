-- G1-A-U2-D3: preserve the complete deferred ledger checks while removing repeated
-- per-row association and aggregate queries.  Every trigger event still validates the
-- same workspace-wide sets and raises the same errors in the same logical stages.

CREATE OR REPLACE FUNCTION public.cr_model_ledger_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE w uuid := NEW.workspace_id; a record; b record; o record;
    evidence_row record; evidence_state record;
BEGIN
    -- Account totals are collected once, then checked for every account in the
    -- workspace.  The LEFT JOIN preserves the empty-aggregate result (all zeroes).
    FOR a IN
        WITH account_usage AS (
            SELECT workspace_id, account_id,
                coalesce(sum(request_units),0) req,
                coalesce(sum(reserved_input_tokens),0) inp,
                coalesce(sum(reserved_output_tokens),0) outp,
                coalesce(sum(held_cost_micro),0) held,
                coalesce(sum(settled_cost_micro),0) settled
            FROM public.usage_ledger
            WHERE workspace_id=w
            GROUP BY workspace_id, account_id
        )
        SELECT mb.*,
            coalesce(au.req,0) usage_req, coalesce(au.inp,0) usage_inp,
            coalesce(au.outp,0) usage_outp, coalesce(au.held,0) usage_held,
            coalesce(au.settled,0) usage_settled
        FROM public.model_budget_accounts mb
        LEFT JOIN account_usage au
          ON au.workspace_id=mb.workspace_id AND au.account_id=mb.id
        WHERE mb.workspace_id=w
    LOOP
        IF (a.requests_committed,a.input_tokens_committed,a.output_tokens_committed,
            a.held_cost_micro,a.settled_cost_micro)
            IS DISTINCT FROM (a.usage_req,a.usage_inp,a.usage_outp,
                a.usage_held,a.usage_settled) THEN
            RAISE EXCEPTION 'model account totals mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;

    -- Budget bindings and per-run totals are pre-associated.  Run usage is
    -- aggregated before joining so one budget row cannot multiply ledger values.
    FOR b IN
        WITH run_usage AS (
            SELECT x.workspace_id, x.run_id,
                coalesce(sum(ul.request_units),0) req,
                coalesce(sum(ul.reserved_input_tokens),0) inp,
                coalesce(sum(ul.reserved_output_tokens),0) outp,
                coalesce(sum(ul.held_cost_micro),0) held,
                coalesce(sum(ul.settled_cost_micro),0) settled
            FROM public.usage_ledger ul
            JOIN public.tool_operations x
              ON x.workspace_id=ul.workspace_id AND x.id=ul.operation_id
            WHERE x.workspace_id=w
            GROUP BY x.workspace_id, x.run_id
        )
        SELECT budget.*, account AS account_row, task_rec AS task_row,
            run_rec AS run_row,
            coalesce(ru.req,0) usage_req, coalesce(ru.inp,0) usage_inp,
            coalesce(ru.outp,0) usage_outp, coalesce(ru.held,0) usage_held,
            coalesce(ru.settled,0) usage_settled
        FROM public.model_run_budgets budget
        LEFT JOIN public.model_budget_accounts account
          ON account.workspace_id=budget.workspace_id
         AND account.id=budget.account_id
        LEFT JOIN public.research_tasks task_rec
          ON task_rec.workspace_id=budget.workspace_id
         AND task_rec.id=budget.task_id
        LEFT JOIN public.research_runs run_rec
          ON run_rec.workspace_id=budget.workspace_id
         AND run_rec.id=budget.run_id
        LEFT JOIN run_usage ru
          ON ru.workspace_id=budget.workspace_id AND ru.run_id=budget.run_id
        WHERE budget.workspace_id=w
    LOOP
        IF (b.account_row).id IS NULL OR (b.task_row).id IS NULL OR (b.run_row).id IS NULL
           OR NOT (b.task_row).model_ledger_required
           OR NOT (b.run_row).model_ledger_required
           OR (b.task_row).owner_id<>(b.account_row).owner_actor_id
           OR (b.task_row).owner_id<>b.authorized_by
           OR (b.plan_schema='profile-plan-v1'
               AND (b.account_row).authorized_by<>(b.task_row).owner_id)
           OR b.plan_schema IS DISTINCT FROM
              (b.run_row).input_snapshot->>'schema_version'
           OR (b.run_row).input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed'
           OR b.plan_revision::text IS DISTINCT FROM
              (b.run_row).input_snapshot->'plan'->>'revision'
           OR b.plan_digest IS DISTINCT FROM
              public.cr_model_plan_digest((b.run_row).input_snapshot)
           OR b.request_limit>(b.account_row).request_limit
           OR b.input_token_limit>(b.account_row).input_token_limit
           OR b.output_token_limit>(b.account_row).output_token_limit
           OR b.cost_limit_micro>(b.account_row).cost_limit_micro
           OR b.authorized_at>(b.account_row).expires_at
           OR b.authorized_at<(b.account_row).valid_from
           OR (b.config_json->>'max_tokens')::numeric>
              (((b.account_row).pricing_json)->>'output_ceiling')::numeric
           OR (b.plan_schema='profile-plan-v2' AND
               b.authorization_digest IS DISTINCT FROM
               public.cr_model_authorization_digest(b.account_row)) THEN
            RAISE EXCEPTION 'model budget binding mismatch' USING ERRCODE='23514';
        END IF;
        IF (b.requests_committed,b.input_tokens_committed,b.output_tokens_committed,
            b.held_cost_micro,b.settled_cost_micro)
            IS DISTINCT FROM (b.usage_req,b.usage_inp,b.usage_outp,
                b.usage_held,b.usage_settled) THEN
            RAISE EXCEPTION 'model run totals mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;

    -- Operations are joined to their binding, task, run, evidence aggregate,
    -- attempt and usage once.  The attempt and usage joins are one-to-one by
    -- their primary keys; LEFT JOIN keeps missing-state checks fail-closed.
    FOR o IN
        WITH evidence_usage AS (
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
        )
        SELECT operation.*, budget_rec AS budget_row, task_rec AS task_row,
            run_rec AS run_row, coalesce(evidence_usage.payload,'[]'::jsonb)
                AS evidence_payload,
            attempt_rec AS attempt_row, usage_rec AS usage_row
        FROM public.tool_operations operation
        LEFT JOIN public.model_run_budgets budget_rec
          ON budget_rec.workspace_id=operation.workspace_id
         AND budget_rec.run_id=operation.run_id
        LEFT JOIN public.research_tasks task_rec
          ON task_rec.workspace_id=operation.workspace_id
         AND task_rec.id=operation.task_id
        LEFT JOIN public.research_runs run_rec
          ON run_rec.workspace_id=operation.workspace_id
         AND run_rec.id=operation.run_id
        LEFT JOIN evidence_usage
          ON evidence_usage.operation_id=operation.id
        LEFT JOIN public.tool_attempts attempt_rec
          ON attempt_rec.workspace_id=operation.workspace_id
         AND attempt_rec.operation_id=operation.id
        LEFT JOIN public.usage_ledger usage_rec
          ON usage_rec.workspace_id=operation.workspace_id
         AND usage_rec.operation_id=operation.id
        WHERE operation.workspace_id=w
    LOOP
        IF (o.budget_row).run_id IS NULL
           OR (o.run_row).graph_version<>'research-model-v2'
           OR o.plan_revision IS DISTINCT FROM (o.budget_row).plan_revision
           OR o.plan_digest IS DISTINCT FROM (o.budget_row).plan_digest
           OR o.config_sha256 IS DISTINCT FROM (o.budget_row).config_sha256
           OR o.binding_json->>'version' IS DISTINCT FROM 'model-binding-v1'
           OR o.binding_json->>'workspace_id' IS DISTINCT FROM w::text
           OR o.binding_json->>'task_id' IS DISTINCT FROM o.task_id::text
           OR o.binding_json->>'run_id' IS DISTINCT FROM o.run_id::text
           OR o.binding_json->>'account_id' IS DISTINCT FROM o.account_id::text
           OR o.binding_json->>'goal_sha256' IS DISTINCT FROM
              encode(sha256(convert_to((o.task_row).goal,'UTF8')),'hex')
           OR o.binding_json->>'plan_revision' IS DISTINCT FROM o.plan_revision::text
           OR o.binding_json->>'plan_digest' IS DISTINCT FROM o.plan_digest
           OR o.binding_json->>'config_sha256' IS DISTINCT FROM o.config_sha256
           OR o.binding_json->>'payload_sha256' IS DISTINCT FROM o.payload_sha256
           OR o.binding_json->>'evidence_sha256' IS DISTINCT FROM
              public.cr_model_json_sha(o.evidence_payload)
           OR o.binding_json->>'provider' IS DISTINCT FROM o.provider
           OR o.binding_json->>'model' IS DISTINCT FROM o.model
           OR o.binding_json->>'endpoint' IS DISTINCT FROM
              'deepseek-beta-chat-completions'
           OR o.binding_json->>'graph_version' IS DISTINCT FROM (o.run_row).graph_version THEN
            RAISE EXCEPTION 'model operation binding mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='PREPARED' AND
           ((o.attempt_row).operation_id IS NOT NULL
            OR (o.usage_row).operation_id IS NOT NULL) THEN
            RAISE EXCEPTION 'prepared operation has consumption' USING ERRCODE='23514';
        END IF;
        IF o.status IN ('STARTED','SUCCEEDED','FAILED','UNKNOWN')
           AND ((o.attempt_row).operation_id IS NULL
                OR (o.usage_row).operation_id IS NULL) THEN
            RAISE EXCEPTION 'operation state missing attempt or usage' USING ERRCODE='23514';
        END IF;
        IF o.status='STARTED' AND
           ((o.attempt_row).status<>'STARTED' OR (o.usage_row).cost_status<>'RESERVED') THEN
            RAISE EXCEPTION 'started operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='SUCCEEDED' AND
           ((o.attempt_row).status<>'SUCCEEDED'
            OR (o.usage_row).cost_status NOT IN ('REPORTED','UNKNOWN')) THEN
            RAISE EXCEPTION 'succeeded operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='FAILED' AND (o.attempt_row).status<>'FAILED' THEN
            RAISE EXCEPTION 'failed operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status='UNKNOWN' AND
           ((o.attempt_row).status<>'UNKNOWN' OR (o.usage_row).cost_status<>'UNKNOWN') THEN
            RAISE EXCEPTION 'unknown operation state mismatch' USING ERRCODE='23514';
        END IF;
        IF o.status<>'PREPARED' AND o.operation_config_json IS NULL THEN
            RAISE EXCEPTION 'runtime operation config missing' USING ERRCODE='23514';
        END IF;
    END LOOP;

    -- Keep the targeted evidence check: it is already keyed to the row that
    -- caused this deferred event and verifies immutable source/chunk provenance.
    FOR evidence_row IN SELECT * FROM public.tool_operation_evidence WHERE workspace_id=w
        AND TG_TABLE_NAME='tool_operation_evidence'
        AND operation_id=(to_jsonb(NEW)->>'operation_id')::uuid
        AND ordinal=(to_jsonb(NEW)->>'ordinal')::integer LOOP
        SELECT v.content_hash,v.manifest_sha256,v.storage_format,v.index_status,
            c.content_hash chunk_hash,c.locator_json,src.status source_status
            INTO evidence_state FROM public.source_versions v
        JOIN public.chunks c ON c.workspace_id=v.workspace_id
          AND c.source_version_id=v.id
        JOIN public.sources src ON src.workspace_id=v.workspace_id
          AND src.id=v.source_id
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

    -- Approvals are joined to their operation and account once; the six-field
    -- binding comparison and its NULL behavior are unchanged.
    FOR evidence_row IN
        SELECT approval.*, operation AS operation_row, account AS account_row
        FROM public.approvals approval
        LEFT JOIN public.tool_operations operation
          ON operation.workspace_id=approval.workspace_id
         AND operation.id=approval.operation_id
        LEFT JOIN public.model_budget_accounts account
          ON account.workspace_id=approval.workspace_id
         AND account.id=approval.account_id
        WHERE approval.workspace_id=w
    LOOP
        IF (evidence_row.binding_sha256,evidence_row.payload_sha256,
            evidence_row.plan_digest,evidence_row.operation_version,
            evidence_row.pricing_sha256,evidence_row.actor_id)
           IS DISTINCT FROM ((evidence_row.operation_row).binding_sha256,
                (evidence_row.operation_row).payload_sha256,
                (evidence_row.operation_row).plan_digest,
                (evidence_row.operation_row).version,
                (evidence_row.account_row).pricing_sha256,
                (evidence_row.account_row).owner_actor_id) THEN
            RAISE EXCEPTION 'model approval binding mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;

    IF EXISTS (
        SELECT 1 FROM public.research_runs r JOIN public.research_tasks t
          ON t.workspace_id=r.workspace_id AND t.id=r.task_id
        WHERE r.workspace_id=w AND r.model_ledger_required
          AND (current_user<>'cr_app' OR t.owner_id=public.cr_actor_id())
          AND NOT EXISTS (SELECT 1 FROM public.model_run_budgets rb
                          WHERE rb.workspace_id=w AND rb.run_id=r.id)
    ) OR EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=w AND t.model_ledger_required
          AND (current_user<>'cr_app' OR t.owner_id=public.cr_actor_id())
          AND NOT EXISTS (SELECT 1 FROM public.model_run_budgets rb
                          WHERE rb.workspace_id=w AND rb.task_id=t.id
                            AND rb.run_id=t.current_run_id)
    ) THEN
        RAISE EXCEPTION 'model flags require matching budget' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

-- The readiness probe must recognize this exact migration as the single head.
-- All other checks, ownership, SECURITY DEFINER and ACLs from 0018 remain intact.
CREATE OR REPLACE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0019_model_ledger_set_checks' THEN RETURN false; END IF;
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
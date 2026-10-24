-- G1-C: restricted v2 final publication and recovery state transitions.
-- Historical 0012-0020 migrations remain unchanged.

DO $role$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname='cr_model_publish_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
    ) THEN
        RAISE EXCEPTION 'cr_model_publish_executor role is not ready' USING ERRCODE='55000';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_auth_members m
        JOIN pg_roles r ON r.oid=m.member
        WHERE r.rolname='cr_model_publish_executor'
    ) OR EXISTS (
        SELECT 1 FROM pg_auth_members m
        JOIN pg_roles r ON r.oid=m.roleid
        WHERE r.rolname='cr_model_publish_executor'
    ) OR EXISTS (
        SELECT 1 FROM pg_database d JOIN pg_roles r ON r.oid=d.datdba
        WHERE r.rolname='cr_model_publish_executor'
    ) OR EXISTS (
        SELECT 1 FROM pg_namespace n JOIN pg_roles r ON r.oid=n.nspowner
        WHERE r.rolname='cr_model_publish_executor'
    ) OR EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_roles r ON r.oid=c.relowner
        WHERE r.rolname='cr_model_publish_executor'
    ) THEN
        RAISE EXCEPTION 'cr_model_publish_executor must not own or inherit objects'
            USING ERRCODE='55000';
    END IF;
END
$role$;

CREATE TABLE public.model_report_publications (
    workspace_id uuid NOT NULL,
    run_id uuid NOT NULL,
    task_id uuid NOT NULL,
    operation_id uuid NOT NULL,
    report_id uuid NOT NULL,
    evidence_set_id uuid NOT NULL,
    plan_digest varchar(64) NOT NULL,
    result_sha256 varchar(64) NOT NULL,
    readback_sha256 varchar(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_model_report_publications PRIMARY KEY (workspace_id,run_id),
    CONSTRAINT uq_model_report_publications_report UNIQUE (workspace_id,report_id),
    CONSTRAINT uq_model_report_publications_operation UNIQUE (workspace_id,operation_id),
    CONSTRAINT fk_model_report_publications_run FOREIGN KEY (workspace_id,task_id,run_id)
        REFERENCES public.research_runs(workspace_id,task_id,id),
    CONSTRAINT fk_model_report_publications_report FOREIGN KEY (workspace_id,report_id)
        REFERENCES public.research_reports(workspace_id,id),
    CONSTRAINT fk_model_report_publications_operation FOREIGN KEY (workspace_id,operation_id)
        REFERENCES public.tool_operations(workspace_id,id),
    CONSTRAINT fk_model_report_publications_seal FOREIGN KEY (workspace_id,evidence_set_id)
        REFERENCES public.model_run_evidence_seals(workspace_id,id),
    CONSTRAINT ck_model_report_publications_digests CHECK (
        plan_digest ~ '^[0-9a-f]{64}$'
        AND result_sha256 ~ '^[0-9a-f]{64}$'
        AND readback_sha256 ~ '^[0-9a-f]{64}$'
    )
);

ALTER TABLE public.model_report_publications ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.model_report_publications FORCE ROW LEVEL SECURITY;

CREATE POLICY model_report_publication_read ON public.model_report_publications
    FOR SELECT TO cr_app USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_report_publication_executor_read ON public.model_report_publications
    FOR SELECT TO cr_model_publish_executor USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_report_publication_executor_insert ON public.model_report_publications
    FOR INSERT TO cr_model_publish_executor WITH CHECK (workspace_id=public.cr_workspace_id());

REVOKE ALL ON public.model_report_publications FROM PUBLIC;
GRANT SELECT ON public.model_report_publications TO cr_app;
GRANT SELECT,INSERT ON public.model_report_publications TO cr_model_publish_executor;

CREATE FUNCTION public.cr_model_report_publication_immutable() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
    RAISE EXCEPTION 'model report publication is immutable' USING ERRCODE='23514';
END $$;
REVOKE ALL ON FUNCTION public.cr_model_report_publication_immutable() FROM PUBLIC;
CREATE TRIGGER model_report_publication_immutable
    BEFORE UPDATE OR DELETE ON public.model_report_publications
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_report_publication_immutable();

-- The publish executor is a non-login, non-inheriting function identity. It
-- receives only the reads/locks and inserts needed by the exact publish entry.
GRANT USAGE ON SCHEMA public TO cr_model_publish_executor;
GRANT EXECUTE ON FUNCTION public.cr_actor_id(),public.cr_workspace_id()
    TO cr_model_publish_executor;
GRANT EXECUTE ON FUNCTION public.cr_model_canonical(jsonb),public.cr_model_json_sha(jsonb),
    public.cr_model_keys(jsonb,text[]),public.cr_model_uint(jsonb,numeric,numeric),
    public.cr_model_plan_digest(jsonb),public.cr_model_plan_valid(jsonb)
    TO cr_model_publish_executor;
GRANT EXECUTE ON FUNCTION public.cr_model_timestamp_json(jsonb),
    public.cr_model_plan_budget_json(jsonb),public.cr_model_profile_input_json(jsonb),
    public.cr_model_plan_content_json(jsonb),public.cr_model_config_v3_valid(jsonb),
    public.cr_model_consent_valid(jsonb),public.cr_model_sha_json(jsonb),
    public.cr_model_uuid_json(jsonb),public.cr_model_version_json(jsonb),
    public.cr_model_url_json(jsonb),public.cr_model_urls_json(jsonb),
    public.cr_model_question_list(jsonb),public.cr_model_price_valid(jsonb)
    TO cr_model_publish_executor;
GRANT EXECUTE ON FUNCTION public.cr_model_consent_ready() TO cr_model_publish_executor;
GRANT SELECT ON public.users,public.memberships,public.workspaces,public.research_tasks,
    public.research_runs,public.model_budget_accounts,public.model_run_budgets,
    public.model_run_consents,public.model_run_evidence_seals,
    public.model_run_evidence_seal_items,public.tool_operations,
    public.tool_attempts,public.usage_ledger,public.sources,public.source_versions,
    public.chunks,public.research_task_events
    TO cr_model_publish_executor;
GRANT SELECT,INSERT ON public.research_reports,public.research_claims,
    public.research_citations TO cr_model_publish_executor;
GRANT INSERT ON public.research_task_events TO cr_model_publish_executor;
GRANT UPDATE(status,lease_owner,lease_until,finished_at,error_code)
    ON public.research_runs TO cr_model_publish_executor;
GRANT UPDATE(status,version,updated_at) ON public.research_tasks
    TO cr_model_publish_executor;
GRANT UPDATE(run_id) ON public.model_run_budgets TO cr_model_publish_executor;
GRANT UPDATE(id) ON public.model_budget_accounts TO cr_model_publish_executor;
GRANT UPDATE(id) ON public.tool_operations TO cr_model_publish_executor;
GRANT UPDATE(operation_id) ON public.tool_attempts TO cr_model_publish_executor;
GRANT UPDATE(operation_id) ON public.usage_ledger TO cr_model_publish_executor;
GRANT UPDATE(id) ON public.users,public.memberships,public.workspaces,
    public.sources,public.source_versions,public.chunks
    TO cr_model_publish_executor;

CREATE POLICY model_publish_user ON public.users FOR SELECT TO cr_model_publish_executor
    USING (id=public.cr_actor_id() AND status='active');
CREATE POLICY model_publish_user_lock ON public.users FOR UPDATE TO cr_model_publish_executor
    USING (id=public.cr_actor_id() AND status='active')
    WITH CHECK (id=public.cr_actor_id() AND status='active');
CREATE POLICY model_publish_membership ON public.memberships FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id()
           AND status='active');
CREATE POLICY model_publish_membership_lock ON public.memberships FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id()
           AND status='active')
    WITH CHECK (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id()
                AND status='active');
CREATE POLICY model_publish_workspace ON public.workspaces FOR SELECT
    TO cr_model_publish_executor
    USING (id=public.cr_workspace_id() AND status='active');
CREATE POLICY model_publish_workspace_lock ON public.workspaces FOR UPDATE
    TO cr_model_publish_executor
    USING (id=public.cr_workspace_id() AND status='active')
    WITH CHECK (id=public.cr_workspace_id() AND status='active');
CREATE POLICY model_publish_task ON public.research_tasks FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
CREATE POLICY model_publish_task_update ON public.research_tasks FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
    WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
CREATE POLICY model_publish_run ON public.research_runs FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_publish_run_update ON public.research_runs FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()))
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_publish_account ON public.model_budget_accounts FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_account_lock ON public.model_budget_accounts FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_budget ON public.model_run_budgets FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_budget_lock ON public.model_run_budgets FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_consent ON public.model_run_consents FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_operation ON public.tool_operations FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_operation_lock ON public.tool_operations FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_attempt ON public.tool_attempts FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_attempt_lock ON public.tool_attempts FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_usage ON public.usage_ledger FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_usage_lock ON public.usage_ledger FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_seal ON public.model_run_evidence_seals FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_seal_item ON public.model_run_evidence_seal_items FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_source ON public.sources FOR SELECT TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_source_lock ON public.sources FOR UPDATE TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_version ON public.source_versions FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_version_lock ON public.source_versions FOR UPDATE
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_chunk ON public.chunks FOR SELECT TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_chunk_lock ON public.chunks FOR UPDATE TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id())
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_report ON public.research_reports FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_publish_report_insert ON public.research_reports FOR INSERT
    TO cr_model_publish_executor
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_publish_claim ON public.research_claims FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_claim_insert ON public.research_claims FOR INSERT
    TO cr_model_publish_executor
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_citation ON public.research_citations FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_citation_insert ON public.research_citations FOR INSERT
    TO cr_model_publish_executor
    WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_event ON public.research_task_events FOR SELECT
    TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_event_insert ON public.research_task_events FOR INSERT
    TO cr_model_publish_executor
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (
        SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=public.cr_workspace_id()
          AND t.id=task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_publish_publication ON public.model_report_publications
    FOR SELECT TO cr_model_publish_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_publish_publication_insert ON public.model_report_publications
    FOR INSERT TO cr_model_publish_executor
    WITH CHECK (workspace_id=public.cr_workspace_id());

-- Replaces the frozen 0012/0013 guard. Ordinary cr_app cannot write model
-- reports or terminal success; only the restricted publish executor may.
CREATE OR REPLACE FUNCTION public.cr_model_publish_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    publication public.model_report_publications%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME='research_tasks' THEN
        IF TG_OP='UPDATE' AND OLD.model_ledger_required AND
            (NOT NEW.model_ledger_required OR NEW.goal<>OLD.goal OR NEW.owner_id<>OLD.owner_id
             OR NEW.workspace_id<>OLD.workspace_id OR NEW.id<>OLD.id) THEN
            RAISE EXCEPTION 'model task binding immutable' USING ERRCODE='23514';
        END IF;
        IF NEW.model_ledger_required AND NEW.status IN ('succeeded','partial') THEN
            IF current_user<>'cr_model_publish_executor' OR NEW.status<>'succeeded' THEN
                RAISE EXCEPTION 'model finalize requires publish executor' USING ERRCODE='23514';
            END IF;
            SELECT * INTO publication FROM public.model_report_publications
                WHERE workspace_id=NEW.workspace_id AND task_id=NEW.id
                  AND run_id=NEW.current_run_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'model publication required' USING ERRCODE='23514';
            END IF;
        END IF;
    ELSIF TG_TABLE_NAME='research_runs' THEN
        SELECT * INTO t FROM public.research_tasks
            WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
        IF TG_OP='UPDATE' AND OLD.model_ledger_required AND
            (NOT NEW.model_ledger_required OR NEW.input_snapshot<>OLD.input_snapshot
             OR NEW.graph_version<>OLD.graph_version OR NEW.budget<>OLD.budget
             OR NEW.generation<>OLD.generation OR NEW.task_id<>OLD.task_id) THEN
            RAISE EXCEPTION 'model run binding immutable' USING ERRCODE='23514';
        END IF;
        IF (NEW.model_ledger_required OR coalesce(t.model_ledger_required,false)
            OR NEW.graph_version<>'research-v1') AND NEW.status IN ('succeeded','partial') THEN
            IF current_user<>'cr_model_publish_executor' OR NEW.status<>'succeeded' THEN
                RAISE EXCEPTION 'model finalize requires publish executor' USING ERRCODE='23514';
            END IF;
            SELECT * INTO publication FROM public.model_report_publications
                WHERE workspace_id=NEW.workspace_id AND run_id=NEW.id AND task_id=NEW.task_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'model publication required' USING ERRCODE='23514';
            END IF;
        END IF;
    ELSE
        SELECT * INTO t FROM public.research_tasks
            WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
        SELECT * INTO r FROM public.research_runs
            WHERE workspace_id=NEW.workspace_id AND id=NEW.run_id;
        IF coalesce(t.model_ledger_required,false) OR coalesce(r.model_ledger_required,false)
            OR r.graph_version IS DISTINCT FROM 'research-v1' THEN
            IF current_user<>'cr_model_publish_executor' THEN
                RAISE EXCEPTION 'model report finalize requires publish executor'
                    USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;

-- Deferred reverse validation: model report, publication and successful terminal
-- state must agree exactly with the sealed operation and result draft.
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
       OR report.body_json->>'adapter'<>'deepseek-strict-profile-report-v2'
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

CREATE CONSTRAINT TRIGGER model_publication_consistent
    AFTER INSERT ON public.model_report_publications
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_publication_consistent();
CREATE CONSTRAINT TRIGGER model_publication_report_consistent
    AFTER INSERT ON public.research_reports
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_publication_consistent();
CREATE CONSTRAINT TRIGGER model_publication_task_consistent
    AFTER UPDATE ON public.research_tasks
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_publication_consistent();
CREATE CONSTRAINT TRIGGER model_publication_run_consistent
    AFTER UPDATE ON public.research_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_publication_consistent();
CREATE CONSTRAINT TRIGGER model_publication_claim_consistent
    AFTER INSERT ON public.research_claims
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_publication_consistent();
CREATE CONSTRAINT TRIGGER model_publication_citation_consistent
    AFTER INSERT ON public.research_citations
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.cr_model_publication_consistent();

-- Replaces 0020's consent validator. The confirmed branch preserves all existing
-- bindings, allows exactly one current operation, and checks attempts/usage by
-- operation state. A PREPARED operation has no attempt or consumption.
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
            AND o.adapter_version='deepseek-strict-profile-report-v2'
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

-- The publish executor may perform only the terminal running -> succeeded
-- transition after the input snapshot has already been sealed.  All other
-- profile-plan maintenance remains restricted by the original guard.
CREATE OR REPLACE FUNCTION public.cr_model_plan_guard() RETURNS trigger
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
    IF current_user='cr_model_publish_executor'
       AND TG_OP='UPDATE' AND old_v2 AND new_v2
       AND new_snapshot IS NOT DISTINCT FROM old_snapshot
       AND OLD.status='running' AND NEW.status='succeeded'
       AND NEW.lease_owner IS NULL AND NEW.lease_until IS NULL
       AND NEW.error_code IS NULL
       AND OLD.model_ledger_required AND NEW.model_ledger_required
       AND OLD.graph_version='research-model-v2'
       AND NEW.graph_version='research-model-v2' THEN
        RETURN NEW;
    END IF;
    IF current_user='cr_model_ledger_executor'
       AND TG_OP='UPDATE' AND old_v2 AND new_v2
       AND new_snapshot IS NOT DISTINCT FROM old_snapshot
       AND OLD.status='running' AND NEW.status='reconciling'
       AND NEW.lease_owner IS NULL AND NEW.lease_until IS NULL
       AND NEW.error_code='model_result_unknown'
       AND OLD.model_ledger_required AND NEW.model_ledger_required
       AND OLD.graph_version='research-model-v2'
       AND NEW.graph_version='research-model-v2' THEN
        RETURN NEW;
    END IF;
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

-- SECURITY DEFINER: load the sealed operation result, rebuild/validate every
-- claim and citation, then atomically create publication/report/terminal state.
CREATE FUNCTION public.cr_model_publish_report(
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
       OR o.adapter_version<>'deepseek-strict-profile-report-v2'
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
       OR NOT public.cr_model_keys(result_draft,ARRAY['schema_version','adapter','goal',
           'claims','unknowns'])
       OR result_draft->>'schema_version'<>'research-report-v1'
       OR result_draft->>'adapter'<>'deepseek-strict-profile-report-v2'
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

    body:=jsonb_build_object('schema_version',result_draft->>'schema_version',
        'adapter',result_draft->>'adapter','goal',result_draft->>'goal',
        'claims',result_draft->'claims','unknowns',result_draft->'unknowns');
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

ALTER FUNCTION public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)
    OWNER TO cr_model_publish_executor;
REVOKE ALL ON FUNCTION public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)
    TO cr_app;

-- Readiness remains bound to the exact current Alembic head.
CREATE OR REPLACE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure; publish_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0021_model_recovery_publish' THEN RETURN false; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE rolname='cr_model_consent_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE rolname='cr_model_publish_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    ) OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_app') THEN RETURN false; END IF;
    IF to_regclass('public.model_run_consents') IS NULL
       OR to_regclass('public.model_run_evidence_seals') IS NULL
       OR to_regclass('public.model_run_evidence_seal_items') IS NULL
       OR to_regclass('public.model_report_publications') IS NULL THEN RETURN false; END IF;
    confirm_function:=to_regprocedure('public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)');
    publish_function:=to_regprocedure(
        'public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)');
    IF confirm_function IS NULL OR publish_function IS NULL OR NOT EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
        WHERE p.oid=confirm_function AND p.prosecdef AND r.rolname='cr_model_consent_executor'
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
        WHERE p.oid=publish_function AND p.prosecdef
          AND r.rolname='cr_model_publish_executor'
    ) THEN RETURN false; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_run_consents'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_run_evidence_seals'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_run_evidence_seal_items'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid='public.model_report_publications'::regclass
          AND c.relrowsecurity AND c.relforcerowsecurity
    ) THEN RETURN false; END IF;
    IF has_table_privilege('cr_model_consent_executor','model_run_consents','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','UPDATE')
       OR has_table_privilege('cr_model_consent_executor','model_run_consents','DELETE')
       OR has_table_privilege('cr_model_consent_executor','model_run_budgets','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','model_run_budgets','UPDATE')
       OR has_column_privilege('cr_model_consent_executor','model_run_budgets','run_id','UPDATE') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','research_task_events','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','research_outbox_events','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_consent_executor','tool_attempts','INSERT')
       OR has_table_privilege('cr_model_consent_executor','usage_ledger','INSERT')
       OR has_table_privilege('cr_model_consent_executor','approvals','INSERT')
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','UPDATE')
       OR has_table_privilege('cr_model_publish_executor','model_report_publications','DELETE')
       OR has_table_privilege('cr_model_publish_executor','research_reports','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','research_reports','UPDATE')
       OR has_table_privilege('cr_model_publish_executor','research_claims','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','research_citations','INSERT') IS NOT TRUE
       OR has_table_privilege('cr_model_publish_executor','tool_attempts','INSERT')
       OR has_table_privilege('cr_model_publish_executor','usage_ledger','INSERT')
       OR has_table_privilege('cr_app','model_run_consents','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seals','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seal_items','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_report_publications','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seals','INSERT')
       OR has_table_privilege('cr_app','model_run_evidence_seal_items','INSERT')
       OR has_table_privilege('cr_app','model_report_publications','INSERT')
       OR has_function_privilege('cr_app',confirm_function,'EXECUTE') IS NOT TRUE
       OR has_function_privilege('cr_app',publish_function,'EXECUTE') IS NOT TRUE THEN
        RETURN false;
    END IF;
    RETURN true;
END $$;

REVOKE ALL ON FUNCTION public.cr_model_publication_consistent(),
    public.cr_model_report_publication_immutable() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_publication_consistent()
    TO cr_model_publish_executor;

-- D2: preserve all existing outbox history; defaults represent initial messages.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles r WHERE rolname='cr_model_resume_executor'
        AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
        AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
        AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE has_schema_privilege(r.oid,oid,'CREATE'))
        AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
        AND NOT has_function_privilege(r.oid,
            'public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)','EXECUTE')
        AND NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
              AND (has_table_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')))) THEN
        RAISE EXCEPTION 'restricted resume executor required' USING ERRCODE='42501';
    END IF;
    IF EXISTS (SELECT 1 FROM public.research_outbox_events WHERE event_type='research.run.resume') THEN
        RAISE EXCEPTION 'unexpected pre-migration resume history' USING ERRCODE='23514';
    END IF;
END $$;
ALTER TABLE public.research_runs ADD COLUMN resume_no integer NOT NULL DEFAULT 0;
ALTER TABLE public.research_runs ADD CONSTRAINT ck_research_runs_resume_no CHECK (resume_no>=0);
ALTER TABLE public.research_outbox_events ADD COLUMN resume_no integer NOT NULL DEFAULT 0;
ALTER TABLE public.research_outbox_events ADD COLUMN resume_key text;
ALTER TABLE public.research_outbox_events ADD COLUMN resume_actor_id uuid;
ALTER TABLE public.research_outbox_events DROP CONSTRAINT uq_research_outbox_run;
ALTER TABLE public.research_outbox_events ADD CONSTRAINT uq_research_outbox_run
    UNIQUE(workspace_id,run_id,event_type,resume_no);
ALTER TABLE public.research_outbox_events ADD CONSTRAINT uq_research_outbox_resume_key
    UNIQUE(workspace_id,resume_actor_id,resume_key);
ALTER TABLE public.research_outbox_events ADD CONSTRAINT fk_research_outbox_resume_actor
    FOREIGN KEY(workspace_id,resume_actor_id) REFERENCES public.memberships(workspace_id,user_id);
ALTER TABLE public.research_outbox_events ADD CONSTRAINT ck_research_outbox_resume CHECK (
    (event_type<>'research.run.resume' AND resume_no=0 AND resume_key IS NULL AND resume_actor_id IS NULL)
    OR (event_type='research.run.resume' AND resume_no>0 AND resume_key IS NOT NULL
        AND btrim(resume_key)<>'' AND char_length(resume_key)<=128 AND resume_actor_id IS NOT NULL));

GRANT USAGE ON SCHEMA public TO cr_model_resume_executor;
GRANT EXECUTE ON FUNCTION public.cr_actor_id(),public.cr_workspace_id(),
    public.cr_model_consent_ready(),public.cr_model_canonical(jsonb),public.cr_model_json_sha(jsonb),
    public.cr_model_keys(jsonb,text[]),public.cr_model_uint(jsonb,numeric,numeric),
    public.cr_model_price_valid(jsonb),public.cr_model_config_v1_valid(jsonb),
    public.cr_model_config_valid(jsonb),public.cr_model_sha_json(jsonb),public.cr_model_uuid_json(jsonb),
    public.cr_model_version_json(jsonb),public.cr_model_timestamp_json(jsonb),public.cr_model_url_json(jsonb),
    public.cr_model_urls_json(jsonb),public.cr_model_question_list(jsonb),
    public.cr_model_plan_budget_json(jsonb),public.cr_model_profile_input_json(jsonb),
    public.cr_model_plan_content_json(jsonb),public.cr_model_config_v3_valid(jsonb),
    public.cr_model_consent_valid(jsonb),public.cr_model_plan_valid(jsonb),
    public.cr_model_plan_payload(jsonb),public.cr_model_plan_digest(jsonb),
    public.cr_model_authorization_digest(public.model_budget_accounts)
    TO cr_model_resume_executor;
-- Full workspace read closure for the existing set validators. No ledger writes.
GRANT SELECT ON public.users,public.memberships,public.workspaces,public.research_tasks,
    public.research_runs,public.research_outbox_events,public.research_task_events,
    public.model_budget_accounts,public.model_run_budgets,public.model_run_consents,
    public.tool_operations,public.tool_operation_evidence,public.tool_attempts,public.usage_ledger,
    public.approvals,public.model_run_evidence_seals,public.model_run_evidence_seal_items,
    public.model_report_publications TO cr_model_resume_executor;
GRANT UPDATE(status,version,updated_at) ON public.research_tasks TO cr_model_resume_executor;
GRANT UPDATE(status,finished_at,error_code,resume_no) ON public.research_runs TO cr_model_resume_executor;
GRANT INSERT ON public.research_outbox_events,public.research_task_events TO cr_model_resume_executor;
-- Principal locks serialize revocation with authorization checks.
GRANT UPDATE(id) ON public.users,public.memberships,public.workspaces TO cr_model_resume_executor;
CREATE POLICY model_resume_user ON public.users FOR SELECT TO cr_model_resume_executor
    USING (id=public.cr_actor_id() AND status='active');
CREATE POLICY model_resume_member ON public.memberships FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id() AND status='active');
CREATE POLICY model_resume_workspace ON public.workspaces FOR SELECT TO cr_model_resume_executor
    USING (id=public.cr_workspace_id() AND status='active');
CREATE POLICY model_resume_user_lock ON public.users FOR UPDATE TO cr_model_resume_executor
    USING (id=public.cr_actor_id() AND status='active') WITH CHECK (id=public.cr_actor_id() AND status='active');
CREATE POLICY model_resume_member_lock ON public.memberships FOR UPDATE TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id() AND status='active')
    WITH CHECK (workspace_id=public.cr_workspace_id() AND user_id=public.cr_actor_id() AND status='active');
CREATE POLICY model_resume_workspace_lock ON public.workspaces FOR UPDATE TO cr_model_resume_executor
    USING (id=public.cr_workspace_id() AND status='active')
    WITH CHECK (id=public.cr_workspace_id() AND status='active');
CREATE POLICY model_resume_read ON public.research_tasks FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.research_runs FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.research_outbox_events FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.research_task_events FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.model_budget_accounts FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.model_run_budgets FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.model_run_consents FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.tool_operations FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.tool_operation_evidence FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.tool_attempts FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.usage_ledger FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.approvals FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.model_run_evidence_seals FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.model_run_evidence_seal_items FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_read ON public.model_report_publications FOR SELECT TO cr_model_resume_executor
    USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_resume_update ON public.research_tasks FOR UPDATE TO cr_model_resume_executor USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()) WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
CREATE POLICY model_resume_update ON public.research_runs FOR UPDATE TO cr_model_resume_executor USING (workspace_id=public.cr_workspace_id() AND EXISTS (SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=research_runs.workspace_id AND t.id=research_runs.task_id AND t.owner_id=public.cr_actor_id())) WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (SELECT 1 FROM public.research_tasks t WHERE t.workspace_id=research_runs.workspace_id AND t.id=research_runs.task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_resume_insert ON public.research_outbox_events FOR INSERT TO cr_model_resume_executor
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=research_outbox_events.workspace_id AND t.id=research_outbox_events.task_id AND t.owner_id=public.cr_actor_id()));
CREATE POLICY model_resume_insert ON public.research_task_events FOR INSERT TO cr_model_resume_executor
    WITH CHECK (workspace_id=public.cr_workspace_id() AND EXISTS (SELECT 1 FROM public.research_tasks t
        WHERE t.workspace_id=research_task_events.workspace_id AND t.id=research_task_events.task_id AND t.owner_id=public.cr_actor_id()));

CREATE OR REPLACE FUNCTION public.cr_model_plan_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE old_v2 boolean:=false; new_v2 boolean:=false; old_snapshot jsonb;
    new_snapshot jsonb; owner_id uuid; run_key uuid; run_snapshot jsonb;
BEGIN
    IF TG_TABLE_NAME='research_tasks' THEN
        IF current_user='cr_model_resume_executor' THEN
            IF TG_OP='UPDATE' AND OLD.status='retry_wait' AND NEW.status='queued'
               AND NEW.owner_id=public.cr_actor_id() AND NEW.workspace_id=public.cr_workspace_id()
               AND OLD.model_ledger_required AND NEW.version=OLD.version+1
               AND NOT OLD.cancel_requested AND NOT OLD.pause_requested
               AND (to_jsonb(NEW)-ARRAY['status','version','updated_at'])
                   IS NOT DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','version','updated_at']) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'resume task transition denied' USING ERRCODE='42501';
        END IF;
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
    IF current_user='cr_model_resume_executor' THEN
        IF TG_OP='UPDATE' AND old_v2 AND new_v2
           AND OLD.status='retry_wait' AND NEW.status='queued'
           AND OLD.lease_owner IS NULL AND OLD.lease_until IS NULL
           AND NEW.finished_at IS NULL AND NEW.error_code IS NULL
           AND OLD.model_ledger_required AND OLD.graph_version='research-model-v2'
           AND NEW.resume_no=OLD.resume_no+1
           AND (to_jsonb(NEW)-ARRAY['status','finished_at','error_code','resume_no'])
               IS NOT DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','finished_at','error_code','resume_no']) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'resume run transition denied' USING ERRCODE='42501';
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


-- Global guards run before the legacy outbox fast path too.
CREATE FUNCTION public.cr_model_resume_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE r public.research_runs%ROWTYPE; t public.research_tasks%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME='research_runs' THEN
        IF TG_OP='INSERT' THEN
            IF NEW.resume_no<>0 THEN RAISE EXCEPTION 'initial resume generation invalid' USING ERRCODE='23514'; END IF;
        ELSIF NEW.resume_no IS DISTINCT FROM OLD.resume_no
           AND current_user<>'cr_model_resume_executor' THEN
            RAISE EXCEPTION 'resume generation requires executor' USING ERRCODE='42501';
        END IF;
        -- retry_wait is a durable gate, not a label that cr_app may clear or
        -- route through paused/failed/running. Freeze the stopped run, including
        -- its error/lease metadata, until the dedicated executor resumes it.
        IF TG_OP='UPDATE' AND OLD.status='retry_wait' AND NEW IS DISTINCT FROM OLD
           AND OLD.input_snapshot->>'schema_version'='profile-plan-v2'
           AND current_user<>'cr_model_resume_executor' THEN
            RAISE EXCEPTION 'model resume requires executor' USING ERRCODE='42501';
        END IF;
    ELSIF TG_TABLE_NAME='research_tasks' THEN
        SELECT * INTO r FROM public.research_runs WHERE workspace_id=OLD.workspace_id AND id=OLD.current_run_id;
        -- Request flags/version updates remain legal while the task stays put.
        IF OLD.status='retry_wait' AND NEW.status IS DISTINCT FROM OLD.status
           AND r.input_snapshot->>'schema_version'='profile-plan-v2'
           AND current_user<>'cr_model_resume_executor' THEN
            RAISE EXCEPTION 'model resume requires executor' USING ERRCODE='42501';
        END IF;
    ELSE
        IF NEW.event_type='model_publish_resumed' THEN
            IF current_user<>'cr_model_resume_executor' THEN
                RAISE EXCEPTION 'resume event requires executor' USING ERRCODE='42501';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.cr_model_resume_guard() FROM PUBLIC;
CREATE TRIGGER model_resume_run_guard BEFORE INSERT OR UPDATE ON public.research_runs
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_resume_guard();
CREATE TRIGGER model_resume_task_guard BEFORE UPDATE ON public.research_tasks
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_resume_guard();
CREATE TRIGGER model_resume_event_guard BEFORE INSERT ON public.research_task_events
    FOR EACH ROW EXECUTE FUNCTION public.cr_model_resume_guard();

CREATE OR REPLACE FUNCTION public.cr_model_outbox_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    expected_payload jsonb; w uuid; task_key uuid; run_key uuid; recovery boolean;
BEGIN
    IF TG_OP='INSERT' THEN w:=NEW.workspace_id; task_key:=NEW.task_id; run_key:=NEW.run_id;
    ELSE w:=OLD.workspace_id; task_key:=OLD.task_id; run_key:=OLD.run_id; END IF;
    recovery:=CASE WHEN TG_OP='INSERT' THEN NEW.event_type='research.run.resume'
                   ELSE OLD.event_type='research.run.resume' END;
    IF recovery AND TG_OP='DELETE' THEN
        RAISE EXCEPTION 'model outbox immutable' USING ERRCODE='23514';
    END IF;
    IF TG_OP='INSERT' AND recovery AND current_user<>'cr_model_resume_executor' THEN
        RAISE EXCEPTION 'resume outbox requires executor' USING ERRCODE='42501';
    END IF;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=task_key;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=run_key AND task_id=task_key;
    IF recovery AND (r.id IS NULL OR r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2') THEN
        RAISE EXCEPTION 'resume outbox requires v2' USING ERRCODE='23514';
    END IF;
    IF NOT recovery AND (r.id IS NULL OR r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2') THEN
        IF TG_OP='DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
    END IF;
    IF r.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed' THEN
        RAISE EXCEPTION 'model outbox requires confirmed plan' USING ERRCODE='23514';
    END IF;
    expected_payload:=jsonb_build_object('workspace_id',w,'actor_id',t.owner_id,'task_id',t.id,
                                        'run_id',r.id,'generation',r.generation);
    IF recovery THEN
        expected_payload:=expected_payload||jsonb_build_object('resume_no',CASE WHEN TG_OP='INSERT' THEN NEW.resume_no ELSE OLD.resume_no END);
    END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.payload IS DISTINCT FROM expected_payload OR (NOT recovery AND NEW.event_type<>'research.run') THEN
            RAISE EXCEPTION 'model outbox binding mismatch' USING ERRCODE='23514';
        END IF;
        IF recovery AND (NEW.resume_actor_id IS DISTINCT FROM public.cr_actor_id()
            OR t.owner_id IS DISTINCT FROM public.cr_actor_id() OR t.current_run_id IS DISTINCT FROM r.id
            OR t.status<>'queued' OR r.status<>'queued' OR NEW.resume_no<>r.resume_no
            OR NEW.attempts<>0 OR NEW.published_at IS NOT NULL OR NEW.claim_owner IS NOT NULL OR NEW.claim_until IS NOT NULL) THEN
            RAISE EXCEPTION 'resume outbox state mismatch' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    ELSIF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'model outbox immutable' USING ERRCODE='23514';
    END IF;
    IF (to_jsonb(NEW)-ARRAY['attempts','claim_owner','claim_until','published_at','next_attempt_at'])
        IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['attempts','claim_owner','claim_until','published_at','next_attempt_at'])
        OR NEW.attempts<OLD.attempts OR (OLD.published_at IS NOT NULL AND NEW.published_at IS NULL)
        OR NEW.payload IS DISTINCT FROM expected_payload THEN
        RAISE EXCEPTION 'model outbox history immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.cr_model_resume_consistent() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE r public.research_runs%ROWTYPE; t public.research_tasks%ROWTYPE; key_run uuid; n bigint; hi integer;
BEGIN
    IF TG_TABLE_NAME='research_tasks' THEN key_run:=NEW.current_run_id;
    ELSIF TG_TABLE_NAME='research_runs' THEN key_run:=NEW.id;
    ELSE key_run:=NEW.run_id; END IF;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=NEW.workspace_id AND id=key_run;
    IF r.id IS NULL THEN RETURN NULL; END IF;
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=r.workspace_id AND id=r.task_id;
    SELECT count(*),coalesce(max(resume_no),0) INTO n,hi FROM public.research_outbox_events
        WHERE workspace_id=r.workspace_id AND run_id=r.id AND event_type='research.run.resume';
    IF n<>r.resume_no OR hi<>r.resume_no OR EXISTS (
        SELECT 1 FROM public.research_outbox_events o
        WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id AND o.event_type='research.run.resume'
          AND (o.task_id<>t.id OR o.resume_actor_id<>t.owner_id OR o.payload IS DISTINCT FROM jsonb_build_object(
                'workspace_id',r.workspace_id,'actor_id',t.owner_id,'task_id',t.id,'run_id',r.id,
                'generation',r.generation,'resume_no',o.resume_no)
            OR (SELECT count(*) FROM public.research_task_events e WHERE e.workspace_id=o.workspace_id
                AND e.task_id=o.task_id AND e.run_id=o.run_id AND e.event_type='model_publish_resumed'
                AND e.payload=jsonb_build_object('event_id',o.id,'resume_no',o.resume_no))<>1))
       OR EXISTS (SELECT 1 FROM public.research_task_events e
           WHERE e.workspace_id=r.workspace_id AND e.run_id=r.id AND e.event_type='model_publish_resumed'
           AND NOT EXISTS (SELECT 1 FROM public.research_outbox_events o WHERE o.workspace_id=e.workspace_id
               AND o.run_id=e.run_id AND o.task_id=e.task_id AND o.event_type='research.run.resume'
               AND e.payload=jsonb_build_object('event_id',o.id,'resume_no',o.resume_no))) THEN
        RAISE EXCEPTION 'model resume history mismatch' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME='research_runs' AND TG_OP='UPDATE' THEN
        IF NEW.resume_no IS DISTINCT FROM OLD.resume_no AND
           (NEW.resume_no<>OLD.resume_no+1 OR OLD.status<>'retry_wait' OR NEW.status<>'queued'
            OR NEW.lease_owner IS NOT NULL OR NEW.lease_until IS NOT NULL
            OR NEW.finished_at IS NOT NULL OR NEW.error_code IS NOT NULL) THEN
            RAISE EXCEPTION 'model resume transition mismatch' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.cr_model_resume_consistent() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER model_resume_run_consistent AFTER INSERT OR UPDATE ON public.research_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.cr_model_resume_consistent();
CREATE CONSTRAINT TRIGGER model_resume_task_consistent AFTER UPDATE ON public.research_tasks
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.cr_model_resume_consistent();
CREATE CONSTRAINT TRIGGER model_resume_outbox_consistent AFTER INSERT OR UPDATE ON public.research_outbox_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.cr_model_resume_consistent();
CREATE CONSTRAINT TRIGGER model_resume_event_consistent AFTER INSERT ON public.research_task_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.cr_model_resume_consistent();

CREATE FUNCTION public.cr_model_resume_publish_run(task_key uuid,run_key uuid,resume_key text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id();
    t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
    previous public.research_outbox_events%ROWTYPE; event_key uuid; next_no integer; seq_no bigint;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL OR task_key IS NULL OR run_key IS NULL THEN
        RAISE EXCEPTION 'resume access denied' USING ERRCODE='P0404';
    END IF;
    IF resume_key IS NULL OR btrim(resume_key)='' OR char_length(resume_key)>128 THEN
        RAISE EXCEPTION 'resume key invalid' USING ERRCODE='P0425';
    END IF;
    IF public.cr_model_consent_ready() IS NOT TRUE THEN
        RAISE EXCEPTION 'resume schema not ready' USING ERRCODE='55000';
    END IF;
    PERFORM 1 FROM public.users WHERE id=actor AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'resume actor denied' USING ERRCODE='P0404'; END IF;
    PERFORM 1 FROM public.memberships WHERE workspace_id=w AND user_id=actor AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'resume membership denied' USING ERRCODE='P0404'; END IF;
    PERFORM 1 FROM public.workspaces WHERE id=w AND status='active' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'resume workspace denied' USING ERRCODE='P0404'; END IF;
    -- Serialize equal keys even when callers name different tasks.
    PERFORM pg_advisory_xact_lock(hashtextextended(w::text||':'||actor::text||':'||resume_key,0));
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=task_key FOR UPDATE;
    IF t.id IS NULL OR t.owner_id IS DISTINCT FROM actor THEN
        RAISE EXCEPTION 'resume task denied' USING ERRCODE='P0404';
    END IF;
    PERFORM 1 FROM public.research_runs WHERE workspace_id=w AND id=run_key AND task_id=t.id;
    IF NOT FOUND THEN RAISE EXCEPTION 'resume run denied' USING ERRCODE='P0404'; END IF;
    SELECT * INTO previous FROM public.research_outbox_events o
        WHERE o.workspace_id=w AND o.resume_actor_id=actor AND o.resume_key=cr_model_resume_publish_run.resume_key;
    IF FOUND THEN
        IF previous.task_id<>task_key OR previous.run_id<>run_key THEN
            RAISE EXCEPTION 'resume key conflict' USING ERRCODE='P0409';
        END IF;
        RETURN jsonb_build_object('event_id',previous.id,'task_id',task_key,'run_id',run_key,'resume_no',previous.resume_no);
    END IF;
    SELECT * INTO r FROM public.research_runs WHERE workspace_id=w AND id=run_key AND task_id=t.id FOR UPDATE;
    IF t.current_run_id IS DISTINCT FROM r.id OR t.status<>'retry_wait' OR r.status<>'retry_wait'
       OR r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
       OR r.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed'
       OR NOT t.model_ledger_required OR NOT r.model_ledger_required OR r.graph_version<>'research-model-v2'
       OR r.lease_owner IS NOT NULL OR r.lease_until IS NOT NULL
       OR NOT EXISTS (SELECT 1 FROM public.tool_operations o WHERE o.workspace_id=w AND o.task_id=t.id
           AND o.run_id=r.id AND o.operation_slot='report.generate.v1' AND o.status='SUCCEEDED'
           AND o.result_json IS NOT NULL AND o.result_sha256 IS NOT NULL)
       OR EXISTS (SELECT 1 FROM public.model_report_publications WHERE workspace_id=w AND run_id=r.id) THEN
        RAISE EXCEPTION 'model resume not eligible' USING ERRCODE='P0422';
    END IF;
    IF t.cancel_requested THEN RAISE EXCEPTION 'task cancelled' USING ERRCODE='P0423'; END IF;
    IF t.pause_requested THEN RAISE EXCEPTION 'task paused' USING ERRCODE='P0424'; END IF;
    next_no:=r.resume_no+1; event_key:=gen_random_uuid();
    UPDATE public.research_runs SET status='queued',finished_at=NULL,error_code=NULL,resume_no=next_no
        WHERE workspace_id=w AND id=r.id;
    UPDATE public.research_tasks SET status='queued',version=version+1,updated_at=now()
        WHERE workspace_id=w AND id=t.id;
    INSERT INTO public.research_outbox_events(id,workspace_id,task_id,run_id,event_type,payload,
        resume_no,resume_key,resume_actor_id) VALUES (event_key,w,t.id,r.id,'research.run.resume',
        jsonb_build_object('workspace_id',w,'actor_id',actor,'task_id',t.id,'run_id',r.id,
                           'generation',r.generation,'resume_no',next_no),next_no,resume_key,actor);
    SELECT coalesce(max(seq),0)+1 INTO seq_no FROM public.research_task_events WHERE workspace_id=w AND task_id=t.id;
    INSERT INTO public.research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
        VALUES (w,t.id,seq_no,r.id,'model_publish_resumed',jsonb_build_object('event_id',event_key,'resume_no',next_no));
    -- Execute all deferred validators while still inside the restricted owner;
    -- an error aborts the entire function/transaction, never a partial queued run.
    SET CONSTRAINTS ALL IMMEDIATE;
    SET CONSTRAINTS ALL DEFERRED;
    RETURN jsonb_build_object('event_id',event_key,'task_id',t.id,'run_id',r.id,'resume_no',next_no);
END $$;
ALTER FUNCTION public.cr_model_resume_publish_run(uuid,uuid,text) OWNER TO cr_model_resume_executor;
REVOKE ALL ON FUNCTION public.cr_model_resume_publish_run(uuid,uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_resume_publish_run(uuid,uuid,text) TO cr_app;

-- Pin the installed CR contract, not unrelated auxiliary triggers. In particular,
-- owner-installed fault/delay probes must reach the real atomicity validators.
-- Removing/replacing/disabling any CR trigger still changes this fingerprint.
DO $install$ DECLARE expected text; definition text; BEGIN
    SELECT (SELECT md5(coalesce(jsonb_agg(v ORDER BY k),'[]'::jsonb)::text) FROM (
    SELECT 'relation:'||c.oid::regclass::text k,
        jsonb_build_array(c.oid::regclass::text,c.relowner::regrole::text,c.relrowsecurity,
                          c.relforcerowsecurity,c.relacl::text) v FROM pg_class c WHERE c.oid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'column:'||a.attrelid::regclass::text||':'||a.attnum,
        jsonb_build_array(a.attname,a.atttypid::regtype::text,a.attnotnull,a.attacl::text,
            pg_get_expr(d.adbin,d.adrelid)) FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass) AND a.attnum>0 AND NOT a.attisdropped
    UNION ALL SELECT 'policy:'||p.polrelid::regclass::text||':'||p.polname,
        jsonb_build_array(p.polname,p.polcmd,p.polpermissive,
            (SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_roles r WHERE r.oid=ANY(p.polroles)),
            pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid))
        FROM pg_policy p WHERE p.polrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'constraint:'||c.conrelid::regclass::text||':'||c.conname,
        jsonb_build_array(c.conname,pg_get_constraintdef(c.oid),c.convalidated)
        FROM pg_constraint c WHERE c.conrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'index:'||i.indexrelid::regclass::text,
        jsonb_build_array(pg_get_indexdef(i.indexrelid),i.indisvalid,i.indisready)
        FROM pg_index i WHERE i.indrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass)
    UNION ALL SELECT 'trigger:'||t.tgrelid::regclass::text||':'||t.tgname,
        jsonb_build_array(pg_get_triggerdef(t.oid),t.tgenabled)
        FROM pg_trigger t WHERE t.tgrelid IN ('public.users'::regclass,'public.memberships'::regclass,'public.workspaces'::regclass,'public.research_tasks'::regclass,'public.research_runs'::regclass,'public.research_outbox_events'::regclass,'public.research_task_events'::regclass,'public.model_budget_accounts'::regclass,'public.model_run_budgets'::regclass,'public.model_run_consents'::regclass,'public.tool_operations'::regclass,'public.tool_operation_evidence'::regclass,'public.tool_attempts'::regclass,'public.usage_ledger'::regclass,'public.approvals'::regclass,'public.model_run_evidence_seals'::regclass,'public.model_run_evidence_seal_items'::regclass,'public.model_report_publications'::regclass) AND NOT t.tgisinternal
        AND t.tgfoid IN (SELECT oid FROM pg_proc WHERE proname LIKE 'cr_%' AND pronamespace='public'::regnamespace)
    UNION ALL SELECT 'function:'||p.oid::regprocedure::text,
        jsonb_build_array(pg_get_functiondef(p.oid),p.proowner::regrole::text,p.proacl::text)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
          AND p.proname LIKE 'cr_%' AND p.proname NOT IN ('cr_model_resume_ready','cr_model_consent_ready')
) manifest) INTO expected;
    definition:='CREATE FUNCTION public.cr_model_resume_ready() RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $ready$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles r WHERE rolname=''cr_model_resume_executor''
        AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
        AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
        AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
        AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE has_schema_privilege(r.oid,oid,''CREATE''))
        AND NOT has_database_privilege(r.oid,current_database(),''CREATE'')
        AND (SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=1) THEN RETURN false; END IF;
    RETURN (SELECT md5(coalesce(jsonb_agg(v ORDER BY k),''[]''::jsonb)::text) FROM (
    SELECT ''relation:''||c.oid::regclass::text k,
        jsonb_build_array(c.oid::regclass::text,c.relowner::regrole::text,c.relrowsecurity,
                          c.relforcerowsecurity,c.relacl::text) v FROM pg_class c WHERE c.oid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''column:''||a.attrelid::regclass::text||'':''||a.attnum,
        jsonb_build_array(a.attname,a.atttypid::regtype::text,a.attnotnull,a.attacl::text,
            pg_get_expr(d.adbin,d.adrelid)) FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass) AND a.attnum>0 AND NOT a.attisdropped
    UNION ALL SELECT ''policy:''||p.polrelid::regclass::text||'':''||p.polname,
        jsonb_build_array(p.polname,p.polcmd,p.polpermissive,
            (SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_roles r WHERE r.oid=ANY(p.polroles)),
            pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid))
        FROM pg_policy p WHERE p.polrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''constraint:''||c.conrelid::regclass::text||'':''||c.conname,
        jsonb_build_array(c.conname,pg_get_constraintdef(c.oid),c.convalidated)
        FROM pg_constraint c WHERE c.conrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''index:''||i.indexrelid::regclass::text,
        jsonb_build_array(pg_get_indexdef(i.indexrelid),i.indisvalid,i.indisready)
        FROM pg_index i WHERE i.indrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass)
    UNION ALL SELECT ''trigger:''||t.tgrelid::regclass::text||'':''||t.tgname,
        jsonb_build_array(pg_get_triggerdef(t.oid),t.tgenabled)
        FROM pg_trigger t WHERE t.tgrelid IN (''public.users''::regclass,''public.memberships''::regclass,''public.workspaces''::regclass,''public.research_tasks''::regclass,''public.research_runs''::regclass,''public.research_outbox_events''::regclass,''public.research_task_events''::regclass,''public.model_budget_accounts''::regclass,''public.model_run_budgets''::regclass,''public.model_run_consents''::regclass,''public.tool_operations''::regclass,''public.tool_operation_evidence''::regclass,''public.tool_attempts''::regclass,''public.usage_ledger''::regclass,''public.approvals''::regclass,''public.model_run_evidence_seals''::regclass,''public.model_run_evidence_seal_items''::regclass,''public.model_report_publications''::regclass) AND NOT t.tgisinternal
        AND t.tgfoid IN (SELECT oid FROM pg_proc WHERE proname LIKE ''cr_%'' AND pronamespace=''public''::regnamespace)
    UNION ALL SELECT ''function:''||p.oid::regprocedure::text,
        jsonb_build_array(pg_get_functiondef(p.oid),p.proowner::regrole::text,p.proacl::text)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=''public''
          AND p.proname LIKE ''cr_%'' AND p.proname NOT IN (''cr_model_resume_ready'',''cr_model_consent_ready'')
) manifest) = EXPECTED;
END $ready$';
    definition:=replace(definition,'EXPECTED',quote_literal(expected));
    EXECUTE definition;
END $install$;
REVOKE ALL ON FUNCTION public.cr_model_resume_ready() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_resume_ready() TO cr_app,cr_model_resume_executor,
    cr_model_consent_executor,cr_model_publish_executor,cr_model_ledger_executor;

CREATE OR REPLACE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure; publish_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0023_model_resume_dispatch' THEN RETURN false; END IF;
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
    IF NOT EXISTS (
        SELECT 1 FROM pg_proc p
        WHERE p.oid=to_regprocedure('public.cr_model_checkpoint_access(uuid,text)')
          AND NOT p.prosecdef
          AND has_function_privilege('cr_app',p.oid,'EXECUTE')
    ) OR (SELECT count(*) FROM pg_policy p
        WHERE p.polrelid IN ('public.checkpoints'::regclass,
            'public.checkpoint_blobs'::regclass,'public.checkpoint_writes'::regclass)
          AND p.polname IN ('checkpoints_model_owner','checkpoint_blobs_model_owner',
              'checkpoint_writes_model_owner')
          AND NOT p.polpermissive AND p.polcmd='*'
          AND p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='cr_app')]
          AND pg_get_expr(p.polqual,p.polrelid) IN (
              'cr_model_checkpoint_access(workspace_id, thread_id)',
              'public.cr_model_checkpoint_access(workspace_id, thread_id)')
          AND pg_get_expr(p.polwithcheck,p.polrelid) IN (
              'cr_model_checkpoint_access(workspace_id, thread_id)',
              'public.cr_model_checkpoint_access(workspace_id, thread_id)'))<>3 THEN
        RETURN false;
    END IF;
    RETURN public.cr_model_resume_ready();
END $$;

CREATE TABLE personal_data_fences (
    workspace_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    last_erased_at timestamptz,
    PRIMARY KEY (workspace_id,owner_id),
    CONSTRAINT fk_personal_data_fences_owner FOREIGN KEY (workspace_id,owner_id)
        REFERENCES memberships(workspace_id,user_id)
);
ALTER TABLE personal_data_fences ENABLE ROW LEVEL SECURITY;
ALTER TABLE personal_data_fences FORCE ROW LEVEL SECURITY;
CREATE POLICY personal_data_fences_read ON personal_data_fences FOR SELECT TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
CREATE POLICY personal_data_fences_executor ON personal_data_fences TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT ON personal_data_fences TO cr_app;
GRANT SELECT,INSERT ON personal_data_fences TO cr_personal_data_executor;
GRANT USAGE ON SCHEMA public TO cr_personal_data_executor;
GRANT SELECT ON users,memberships,workspaces TO cr_personal_data_executor;
GRANT EXECUTE ON FUNCTION cr_workspace_id(),cr_actor_id() TO cr_personal_data_executor;
-- A row lock needs one UPDATE column privilege. This role has no login, members,
-- public entry accepting data, or routine capable of changing this column.
GRANT UPDATE(last_erased_at) ON personal_data_fences TO cr_personal_data_executor;
CREATE POLICY personal_fence_membership ON memberships FOR SELECT TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id() AND user_id=cr_actor_id() AND status='active');
CREATE POLICY personal_fence_user ON users FOR SELECT TO cr_personal_data_executor
    USING (id=cr_actor_id() AND status='active' AND EXISTS (SELECT 1 FROM memberships m
        WHERE m.workspace_id=cr_workspace_id() AND m.user_id=users.id));
CREATE POLICY personal_fence_workspace ON workspaces FOR SELECT TO cr_personal_data_executor
    USING (id=cr_workspace_id() AND status='active' AND EXISTS (SELECT 1 FROM memberships m
        JOIN users u ON u.id=m.user_id WHERE m.workspace_id=workspaces.id AND m.user_id=cr_actor_id()));

CREATE FUNCTION cr_personal_data_write_lock() RETURNS void LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); actor uuid:=public.cr_actor_id(); cutoff timestamptz;
BEGIN
    IF session_user<>'cr_app' OR w IS NULL OR actor IS NULL
       OR NOT EXISTS (SELECT 1 FROM public.workspaces WHERE id=w) THEN
        RAISE EXCEPTION 'personal data access denied' USING ERRCODE='42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.personal_data_fences WHERE workspace_id=w AND owner_id=actor) THEN
        INSERT INTO public.personal_data_fences(workspace_id,owner_id) VALUES(w,actor)
            ON CONFLICT DO NOTHING;
    END IF;
    SELECT last_erased_at INTO cutoff FROM public.personal_data_fences
        WHERE workspace_id=w AND owner_id=actor FOR SHARE;
    IF NOT FOUND OR cutoff>=transaction_timestamp() THEN
        RAISE EXCEPTION 'personal data transaction is stale' USING ERRCODE='40001';
    END IF;
END $$;
ALTER FUNCTION cr_personal_data_write_lock() OWNER TO cr_personal_data_executor;
REVOKE ALL ON FUNCTION cr_personal_data_write_lock() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cr_personal_data_write_lock() TO cr_app,cr_model_ledger_executor,
    cr_model_consent_executor,cr_model_publish_executor,cr_model_resume_executor;

-- This statement gate covers direct SQL / checkpoint writes as well as services.
-- Application transactions ALSO acquire the same lock before their first read;
-- that boundary prevents a read before erasure followed by a stale new write.
CREATE FUNCTION cr_personal_data_write_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
    IF session_user='cr_app' THEN PERFORM public.cr_personal_data_write_lock(); END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION cr_personal_data_write_guard() FROM PUBLIC;

DO $gates$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['profile_versions','role_versions','interview_preparation_plans',
        'saved_resources','user_preferences','preparation_schedules','research_tasks','research_runs',
        'research_task_events','research_outbox_events','research_reports','research_claims',
        'research_citations','checkpoints','checkpoint_blobs','checkpoint_writes',
        'model_budget_accounts','model_run_budgets','tool_operations','tool_operation_evidence',
        'tool_attempts','approvals','usage_ledger','model_run_consents','model_run_evidence_seals',
        'model_run_evidence_seal_items','model_report_publications'] LOOP
        EXECUTE format('CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.%I FOR EACH STATEMENT EXECUTE FUNCTION public.cr_personal_data_write_guard()',tab);
    END LOOP;
    IF to_regclass('cr_memory.facts') IS NOT NULL THEN
        EXECUTE 'CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON cr_memory.facts FOR EACH STATEMENT EXECUTE FUNCTION public.cr_personal_data_write_guard()';
    END IF;
END $gates$;

CREATE FUNCTION cr_personal_data_ready() RETURNS boolean LANGUAGE sql STABLE
SET search_path=pg_catalog,public AS $$
SELECT EXISTS (SELECT 1 FROM pg_roles r WHERE rolname='cr_personal_data_executor'
    AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE oid<>pg_my_temp_schema()
        AND has_schema_privilege(r.oid,oid,'CREATE'))
    AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
    AND (SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=1
    AND EXISTS (SELECT 1 FROM pg_proc p WHERE p.oid='public.cr_personal_data_write_lock()'::regprocedure
        AND p.prosecdef AND p.proowner=r.oid))
$$;
REVOKE ALL ON FUNCTION cr_personal_data_ready() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cr_personal_data_ready() TO cr_app;

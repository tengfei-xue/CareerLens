-- The executor has no login, members or caller-supplied target entrypoint. Its
-- private helper must see the target fence when legacy tasks are workspace-shared.
ALTER POLICY personal_data_fences_executor ON personal_data_fences
    USING (workspace_id=cr_workspace_id() AND EXISTS
        (SELECT 1 FROM workspaces w WHERE w.id=cr_workspace_id()))
    WITH CHECK (workspace_id=cr_workspace_id() AND EXISTS
        (SELECT 1 FROM workspaces w WHERE w.id=cr_workspace_id()));
GRANT SELECT ON research_tasks,research_runs,research_reports TO cr_personal_data_executor;
DO $policies$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['research_tasks','research_runs','research_reports'] LOOP
        EXECUTE format('CREATE POLICY personal_task_owner_lookup ON public.%I
            FOR SELECT TO cr_personal_data_executor USING (workspace_id=cr_workspace_id()
            AND EXISTS (SELECT 1 FROM workspaces w WHERE w.id=cr_workspace_id()))',tab);
    END LOOP;
END $policies$;

CREATE FUNCTION cr_personal_data_lock_owner(target uuid) RETURNS void LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); cutoff timestamptz;
BEGIN
    IF session_user<>'cr_app' OR target IS NULL OR w IS NULL
        OR NOT EXISTS (SELECT 1 FROM public.workspaces WHERE id=w) THEN
        RAISE EXCEPTION 'personal data access denied' USING ERRCODE='42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.personal_data_fences WHERE workspace_id=w AND owner_id=target) THEN
        INSERT INTO public.personal_data_fences(workspace_id,owner_id) VALUES(w,target)
            ON CONFLICT DO NOTHING;
    END IF;
    SELECT last_erased_at INTO cutoff FROM public.personal_data_fences
        WHERE workspace_id=w AND owner_id=target FOR SHARE;
    IF NOT FOUND OR cutoff>=transaction_timestamp() THEN
        RAISE EXCEPTION 'personal data transaction is stale' USING ERRCODE='40001';
    END IF;
END $$;
ALTER FUNCTION cr_personal_data_lock_owner(uuid) OWNER TO cr_personal_data_executor;
REVOKE ALL ON FUNCTION cr_personal_data_lock_owner(uuid) FROM PUBLIC;

CREATE FUNCTION cr_personal_task_owner_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE item jsonb; previous jsonb; target uuid; task_key uuid; w uuid:=public.cr_workspace_id();
BEGIN
    IF session_user='cr_app' THEN
        -- UPDATE checks both old and new bindings. No caller-settable bypass flag.
        IF TG_OP IN ('UPDATE','DELETE') THEN previous:=to_jsonb(OLD); END IF;
        IF TG_OP<>'DELETE' THEN item:=to_jsonb(NEW); ELSE item:=previous; previous:=NULL; END IF;
        FOR item IN SELECT value FROM jsonb_array_elements(jsonb_build_array(previous,item))
            WHERE value<>'null'::jsonb LOOP
            IF (item->>'workspace_id')::uuid IS DISTINCT FROM w THEN
                RAISE EXCEPTION 'personal data workspace mismatch' USING ERRCODE='42501';
            END IF;
            target:=NULL;
            IF TG_TABLE_NAME='research_tasks' THEN
                target:=(item->>'owner_id')::uuid;
            ELSE
                task_key:=NULL;
                IF TG_TABLE_NAME IN ('checkpoints','checkpoint_blobs','checkpoint_writes') THEN
                    SELECT task_id INTO task_key FROM public.research_runs
                        WHERE workspace_id=w AND id::text=item->>'thread_id';
                ELSIF TG_TABLE_NAME IN ('research_claims','research_citations') THEN
                    SELECT task_id INTO task_key FROM public.research_reports
                        WHERE workspace_id=w AND id=(item->>'report_id')::uuid;
                ELSE task_key:=(item->>'task_id')::uuid; END IF;
                SELECT owner_id INTO target FROM public.research_tasks
                    WHERE workspace_id=w AND id=task_key;
            END IF;
            -- Missing parents remain subject to the original FK / lease guards.
            IF target IS NOT NULL THEN PERFORM public.cr_personal_data_lock_owner(target); END IF;
        END LOOP;
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END $$;
ALTER FUNCTION cr_personal_task_owner_guard() OWNER TO cr_personal_data_executor;
REVOKE ALL ON FUNCTION cr_personal_task_owner_guard() FROM PUBLIC;

DO $gates$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['research_tasks','research_runs','research_task_events',
        'research_outbox_events','research_reports','research_claims','research_citations',
        'checkpoints','checkpoint_blobs','checkpoint_writes'] LOOP
        EXECUTE format('CREATE TRIGGER a_personal_task_owner_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.%I FOR EACH ROW EXECUTE FUNCTION public.cr_personal_task_owner_guard()',tab);
    END LOOP;
END $gates$;

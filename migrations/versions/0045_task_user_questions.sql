CREATE TABLE task_user_questions (
    workspace_id uuid NOT NULL,
    task_id uuid NOT NULL,
    run_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    revision integer NOT NULL DEFAULT 1,
    plan_digest varchar(64) NOT NULL,
    questions_json jsonb NOT NULL,
    answers_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    submitted_request_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    submitted_at timestamptz,
    PRIMARY KEY (workspace_id,run_id),
    CONSTRAINT fk_task_questions_run FOREIGN KEY (workspace_id,task_id,run_id)
        REFERENCES research_runs(workspace_id,task_id,id),
    CONSTRAINT fk_task_questions_owner FOREIGN KEY (workspace_id,owner_id)
        REFERENCES memberships(workspace_id,user_id),
    CONSTRAINT ck_task_questions_revision CHECK (revision BETWEEN 1 AND 100001),
    CONSTRAINT ck_task_questions_digest CHECK (plan_digest ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_task_questions_questions CHECK (jsonb_typeof(questions_json)='array'
        AND jsonb_array_length(questions_json) BETWEEN 1 AND 8),
    CONSTRAINT ck_task_questions_answers CHECK (jsonb_typeof(answers_json)='array'
        AND jsonb_array_length(answers_json)<=8 AND octet_length(answers_json::text)<=150000),
    CONSTRAINT ck_task_questions_submission CHECK ((submitted_at IS NULL)=(submitted_request_id IS NULL))
);
ALTER TABLE task_user_questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_user_questions FORCE ROW LEVEL SECURITY;
CREATE POLICY task_questions_owner ON task_user_questions TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT,INSERT,UPDATE ON task_user_questions TO cr_app;
GRANT SELECT,DELETE ON task_user_questions TO cr_personal_data_executor;
CREATE POLICY task_questions_erasure ON task_user_questions FOR DELETE TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id()
        AND public.cr_personal_deletion_authorized());
CREATE POLICY task_questions_erasure_read ON task_user_questions FOR SELECT TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());

CREATE FUNCTION cr_task_user_questions_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE task_owner uuid;
BEGIN
    IF TG_OP='DELETE' THEN
        IF current_user='cr_personal_data_executor' AND public.cr_personal_deletion_authorized()
            THEN RETURN OLD; END IF;
        RAISE EXCEPTION 'task answers cannot be deleted' USING ERRCODE='42501';
    END IF;
    PERFORM public.cr_personal_data_write_lock();
    SELECT owner_id INTO task_owner FROM public.research_tasks
        WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
    IF task_owner IS DISTINCT FROM NEW.owner_id THEN
        RAISE EXCEPTION 'task answer owner mismatch' USING ERRCODE='23514';
    END IF;
    IF TG_OP='UPDATE' AND (OLD.submitted_at IS NOT NULL
        OR (NEW.workspace_id,NEW.task_id,NEW.run_id,NEW.owner_id,NEW.plan_digest,
            NEW.questions_json,NEW.created_at) IS DISTINCT FROM
           (OLD.workspace_id,OLD.task_id,OLD.run_id,OLD.owner_id,OLD.plan_digest,
            OLD.questions_json,OLD.created_at) OR NEW.revision<>OLD.revision+1) THEN
        RAISE EXCEPTION 'task answer revision or immutable binding changed' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER task_user_questions_guard BEFORE INSERT OR UPDATE OR DELETE ON task_user_questions
    FOR EACH ROW EXECUTE FUNCTION cr_task_user_questions_guard();

ALTER TABLE public.task_user_questions
    ADD COLUMN batch_no integer NOT NULL DEFAULT 1;
ALTER TABLE public.task_user_questions
    DROP CONSTRAINT task_user_questions_pkey;
ALTER TABLE public.task_user_questions
    ADD CONSTRAINT task_user_questions_pkey PRIMARY KEY (workspace_id,run_id,batch_no);
ALTER TABLE public.task_user_questions
    ADD CONSTRAINT ck_task_user_questions_batch_no CHECK (batch_no BETWEEN 1 AND 3);
CREATE UNIQUE INDEX uq_task_user_questions_submitted_request
    ON public.task_user_questions(workspace_id,run_id,submitted_request_id)
    WHERE submitted_request_id IS NOT NULL;

CREATE FUNCTION public.cr_task_user_question_followups(
    questions jsonb, answers jsonb, next_batch integer
) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE result jsonb;
BEGIN
    IF next_batch NOT IN (2,3)
        OR public.cr_task_user_question_batch_valid(questions,answers) IS NOT TRUE THEN
        RETURN '[]'::jsonb;
    END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'id',left(encode(sha256(convert_to(
            'background-follow-up-v1:'||next_batch::text||':'||(q.value->>'id')||':'||
            (q.value->>'requirement'), 'UTF8')),'hex'),24),
        'requirement_line',q.value->'requirement_line',
        'requirement',q.value->'requirement',
        'prompt',CASE next_batch
            WHEN 2 THEN '你在这段经历中具体承担了哪些职责，又采取了哪些行动？'
            WHEN 3 THEN '这项工作带来了什么结果？如有数字或可展示成果，也请一并说明。'
        END,
        'reason','background_follow_up','can_skip',true
    ) ORDER BY q.ordinal), '[]'::jsonb) INTO result
    FROM jsonb_array_elements(questions) WITH ORDINALITY q(value,ordinal)
    JOIN jsonb_array_elements(answers) a(value)
      ON a.value->>'question_id'=q.value->>'id'
    WHERE a.value->>'status'='has_experience';
    RETURN result;
END
$$;
REVOKE ALL ON FUNCTION public.cr_task_user_question_followups(jsonb,jsonb,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_task_user_question_followups(jsonb,jsonb,integer) TO cr_app;

CREATE FUNCTION public.cr_task_user_question_batch_valid(questions jsonb, answers jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE q jsonb; a jsonb; n integer:=0; ids text[]:='{}'; lines text[]:='{}'; detail text;
BEGIN
    IF jsonb_typeof(questions) IS DISTINCT FROM 'array'
        OR jsonb_typeof(answers) IS DISTINCT FROM 'array'
        OR jsonb_array_length(questions) NOT BETWEEN 1 AND 8
        OR jsonb_array_length(answers)<>jsonb_array_length(questions) THEN RETURN false; END IF;
    FOR q IN SELECT value FROM jsonb_array_elements(questions) LOOP
        a:=answers->n;
        IF public.cr_model_keys(q,ARRAY['id','requirement_line','requirement','prompt','reason','can_skip']) IS NOT TRUE
            OR jsonb_typeof(q->'id') IS DISTINCT FROM 'string' OR q->>'id' !~ '^[0-9a-f]{24}$'
            OR q->>'id'=ANY(ids) OR q->>'requirement_line'=ANY(lines)
            OR public.cr_model_uint(q->'requirement_line',1,2147483647) IS NOT TRUE
            OR jsonb_typeof(q->'requirement') IS DISTINCT FROM 'string'
            OR length(btrim(q->>'requirement')) NOT BETWEEN 1 AND 12000
            OR jsonb_typeof(q->'prompt') IS DISTINCT FROM 'string'
            OR length(btrim(q->>'prompt')) NOT BETWEEN 1 AND 12500
            OR q->>'reason' NOT IN ('background_not_mentioned','background_follow_up')
            OR q->'can_skip' IS DISTINCT FROM 'true'::jsonb
            OR public.cr_model_keys(a,ARRAY['question_id','status','detail']) IS NOT TRUE
            OR a->'question_id' IS DISTINCT FROM q->'id'
            OR a->>'status' NOT IN ('has_experience','no_experience','unsure','skipped')
            OR jsonb_typeof(a->'detail') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
        detail:=a->>'detail';
        IF length(detail)>4000 OR detail<>btrim(detail)
            OR (a->>'status'='has_experience' AND detail='')
            OR (a->>'status'='skipped' AND detail<>'')
            OR detail ~* '-----BEGIN .*PRIVATE KEY|m(password|api_key|secret_key)s*[:=]|msk-[A-Za-z0-9]{20,}'
            THEN RETURN false; END IF;
        ids:=array_append(ids,q->>'id');
        lines:=array_append(lines,q->>'requirement_line');
        n:=n+1;
    END LOOP;
    RETURN true;
END $$;
REVOKE ALL ON FUNCTION public.cr_task_user_question_batch_valid(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_task_user_question_batch_valid(jsonb,jsonb) TO cr_app;

CREATE OR REPLACE FUNCTION public.cr_task_user_questions_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE task_owner uuid; previous public.task_user_questions%ROWTYPE;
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
    IF TG_OP='INSERT' THEN
        IF NEW.revision<>1 OR NEW.submitted_at IS NOT NULL OR NEW.submitted_request_id IS NOT NULL
            OR NEW.answers_json IS DISTINCT FROM '[]'::jsonb THEN
            RAISE EXCEPTION 'new question batch must begin as a draft' USING ERRCODE='23514';
        END IF;
        IF NEW.batch_no=1 THEN
            IF EXISTS (SELECT 1 FROM public.task_user_questions
                WHERE workspace_id=NEW.workspace_id AND run_id=NEW.run_id) THEN
                RAISE EXCEPTION 'initial question batch already exists' USING ERRCODE='23514';
            END IF;
        ELSE
            SELECT * INTO previous FROM public.task_user_questions
                WHERE workspace_id=NEW.workspace_id AND task_id=NEW.task_id
                  AND run_id=NEW.run_id AND owner_id=NEW.owner_id
                  AND batch_no=NEW.batch_no-1 FOR UPDATE;
            IF NEW.batch_no NOT BETWEEN 2 AND 3 OR NOT FOUND OR previous.submitted_at IS NULL
                OR (previous.workspace_id,previous.task_id,previous.run_id,previous.owner_id,
                    previous.plan_digest) IS DISTINCT FROM
                   (NEW.workspace_id,NEW.task_id,NEW.run_id,NEW.owner_id,NEW.plan_digest)
                OR public.cr_task_user_question_followups(
                    previous.questions_json,previous.answers_json,NEW.batch_no
                ) IS DISTINCT FROM NEW.questions_json
                OR EXISTS (SELECT 1 FROM public.task_user_questions
                    WHERE workspace_id=NEW.workspace_id AND run_id=NEW.run_id
                      AND batch_no>previous.batch_no) THEN
                RAISE EXCEPTION 'question batch sequence or content invalid' USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    IF TG_OP='UPDATE' AND (OLD.submitted_at IS NOT NULL
        OR (NEW.workspace_id,NEW.task_id,NEW.run_id,NEW.owner_id,NEW.batch_no,NEW.plan_digest,
            NEW.questions_json,NEW.created_at) IS DISTINCT FROM
           (OLD.workspace_id,OLD.task_id,OLD.run_id,OLD.owner_id,OLD.batch_no,OLD.plan_digest,
            OLD.questions_json,OLD.created_at) OR NEW.revision<>OLD.revision+1) THEN
        RAISE EXCEPTION 'task answer revision or immutable binding changed' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;

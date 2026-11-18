-- A round is bounded, complete, ordered and digest-bound; no inference of mastery.
CREATE FUNCTION public.cr_preparation_answer_round_valid(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE q jsonb; a jsonb; n integer:=0; ids text[]:='{}'; lines text[]:='{}'; detail text;
BEGIN
 IF public.cr_model_keys(value,ARRAY['schema_version','round_id','questions_digest',
     'answers_digest','questions','answers']) IS NOT TRUE
    OR value->>'schema_version' IS DISTINCT FROM 'preparation-answer-round-v1'
    OR public.cr_model_uuid_json(value->'round_id') IS NOT TRUE
    OR jsonb_typeof(value->'questions') IS DISTINCT FROM 'array'
    OR jsonb_typeof(value->'answers') IS DISTINCT FROM 'array' THEN RETURN false; END IF;
 IF jsonb_array_length(value->'questions') NOT BETWEEN 1 AND 8
    OR jsonb_array_length(value->'answers')<>jsonb_array_length(value->'questions')
    OR public.cr_model_json_sha(value->'questions') IS DISTINCT FROM value->>'questions_digest'
    OR public.cr_model_json_sha(value->'answers') IS DISTINCT FROM value->>'answers_digest' THEN RETURN false; END IF;
 FOR q IN SELECT item FROM jsonb_array_elements(value->'questions') item LOOP
   a:=value->'answers'->n;
   IF public.cr_model_keys(q,ARRAY['id','requirement_line','requirement','prompt','reason','can_skip']) IS NOT TRUE
      OR jsonb_typeof(q->'id') IS DISTINCT FROM 'string' OR q->>'id' !~ '^[0-9a-f]{24}$'
      OR q->>'id'=ANY(ids) OR q->>'requirement_line'=ANY(lines)
      OR public.cr_model_uint(q->'requirement_line',1,2147483647) IS NOT TRUE
      OR jsonb_typeof(q->'requirement') IS DISTINCT FROM 'string'
      OR length(btrim(q->>'requirement')) NOT BETWEEN 1 AND 12000
      OR jsonb_typeof(q->'prompt') IS DISTINCT FROM 'string'
      OR length(btrim(q->>'prompt')) NOT BETWEEN 1 AND 12500
      OR q->>'reason' IS DISTINCT FROM 'background_not_mentioned'
      OR q->'can_skip' IS DISTINCT FROM 'true'::jsonb
      OR public.cr_model_keys(a,ARRAY['question_id','status','detail']) IS NOT TRUE
      OR a->'question_id' IS DISTINCT FROM q->'id'
      OR jsonb_typeof(a->'status') IS DISTINCT FROM 'string'
      OR a->>'status' NOT IN ('has_experience','no_experience','unsure','skipped')
      OR jsonb_typeof(a->'detail') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
   detail:=a->>'detail';
   IF length(detail)>4000 OR detail<>btrim(detail)
      OR (a->>'status'='has_experience' AND detail='')
      OR (a->>'status'='skipped' AND detail<>'')
      OR detail ~* '-----BEGIN .*PRIVATE KEY|m(password|api_key|secret_key)s*[:=]|msk-[A-Za-z0-9]{20,}'
      THEN RETURN false; END IF;
   ids:=array_append(ids,q->>'id'); lines:=array_append(lines,q->>'requirement_line'); n:=n+1;
 END LOOP;
 RETURN true;
END $$;

CREATE FUNCTION public.cr_preparation_item_answer_valid(snapshot jsonb,focus jsonb,item jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE a jsonb; q jsonb; n integer:=0; expected jsonb;
BEGIN
 IF snapshot->'plan'->'model_consent'->'processing'->>'adapter_version'
      IS DISTINCT FROM 'deepseek-strict-preparation-report-v4' THEN
   RETURN NOT item ? 'answer_status';
 END IF;
 IF snapshot ? 'answer_round' THEN
   FOR q IN SELECT value FROM jsonb_array_elements(snapshot->'answer_round'->'questions') LOOP
     IF q->'requirement_line'=focus->'line' THEN
       expected:=snapshot->'answer_round'->'answers'->n->'status'; EXIT;
     END IF;
     n:=n+1;
   END LOOP;
 END IF;
 RETURN item->'answer_status' IS NOT DISTINCT FROM expected;
END $$;

-- Validate the original focus and stored immutable answers at the transaction boundary.
CREATE FUNCTION public.cr_preparation_answer_snapshot_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
DECLARE s jsonb:=NEW.input_snapshot; saved jsonb; focus jsonb; q jsonb; round_value jsonb;
    expected_questions jsonb:='[]'; stored record; n integer:=0; owner_key uuid;
BEGIN
 IF s->'plan'->'model_consent'->'processing'->>'adapter_version'
      IS DISTINCT FROM 'deepseek-strict-preparation-report-v4' THEN RETURN NEW; END IF;
 IF TG_OP='UPDATE' AND OLD.input_snapshot ? 'answer_round'
    AND s->'answer_round' IS DISTINCT FROM OLD.input_snapshot->'answer_round' THEN
    RAISE EXCEPTION 'completed answer round immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='UPDATE' AND s->'answer_round' IS DISTINCT FROM OLD.input_snapshot->'answer_round'
    AND (OLD.model_ledger_required OR OLD.input_snapshot->'plan'->>'status'<>'pending_confirmation'
      OR (s->'plan'->>'revision')::integer<>(OLD.input_snapshot->'plan'->>'revision')::integer+1) THEN
    RAISE EXCEPTION 'answer round needs new pending revision' USING ERRCODE='23514';
 END IF;
 SELECT owner_id INTO owner_key FROM public.research_tasks WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id;
 IF NEW.workspace_id IS DISTINCT FROM public.cr_workspace_id() OR owner_key IS DISTINCT FROM public.cr_actor_id() THEN
    RAISE EXCEPTION 'answer round owner denied' USING ERRCODE='42501';
 END IF;
 SELECT snapshot_json INTO saved FROM public.interview_preparation_plans
   WHERE workspace_id=NEW.workspace_id AND owner_id=owner_key AND id=(s->'preparation'->>'draft_id')::uuid;
 IF saved IS NULL THEN RAISE EXCEPTION 'answer original unavailable' USING ERRCODE='23514'; END IF;
 FOR focus IN SELECT value FROM jsonb_array_elements(saved->'preparation_focus') LOOP
   IF focus->>'status'='not_mentioned' AND n<8 THEN
     q:=jsonb_build_object(
       'id',left(encode(sha256(convert_to('background-question-v1:'||(focus->>'line')||':'||(focus->>'role_requirement'),'UTF8')),'hex'),24),
       'requirement_line',focus->'line','requirement',focus->'role_requirement',
       'prompt','关于「'||(focus->>'role_requirement')||'」，你是否有相关工作、项目或学习经历？有的话，请描述你实际做过的事情；没有或暂不确定也可以直接选择。',
       'reason','background_not_mentioned','can_skip',true);
     expected_questions:=expected_questions||jsonb_build_array(q); n:=n+1;
   END IF;
 END LOOP;
 round_value:=s->'answer_round';
 IF round_value IS NOT NULL THEN
   SELECT * INTO stored FROM public.task_user_questions WHERE workspace_id=NEW.workspace_id AND run_id=NEW.id AND owner_id=owner_key;
   IF n=0 OR public.cr_preparation_answer_round_valid(round_value) IS NOT TRUE
      OR round_value->'questions' IS DISTINCT FROM expected_questions
      OR stored.submitted_at IS NULL OR stored.task_id IS DISTINCT FROM NEW.task_id
      OR stored.plan_digest IS DISTINCT FROM s->'preparation'->>'draft_digest'
      OR stored.questions_json IS DISTINCT FROM round_value->'questions'
      OR stored.answers_json IS DISTINCT FROM round_value->'answers'
      OR stored.submitted_request_id::text IS DISTINCT FROM round_value->>'round_id' THEN
      RAISE EXCEPTION 'answer round snapshot mismatch' USING ERRCODE='23514';
   END IF;
 ELSIF n>0 AND s->'plan'->>'status'='confirmed' THEN
   RAISE EXCEPTION 'complete background questions before consent' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.cr_preparation_answer_snapshot_guard() FROM PUBLIC;
CREATE TRIGGER preparation_answer_snapshot_guard BEFORE INSERT OR UPDATE ON public.research_runs
 FOR EACH ROW EXECUTE FUNCTION public.cr_preparation_answer_snapshot_guard();

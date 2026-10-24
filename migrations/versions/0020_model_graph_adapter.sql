-- G1-B: v2 evidence seal, ID-only graph binding and adapter dispatch.

CREATE TABLE public.model_run_evidence_seals (
    workspace_id uuid NOT NULL,
    id uuid NOT NULL,
    task_id uuid NOT NULL,
    run_id uuid NOT NULL,
    plan_revision integer NOT NULL,
    plan_digest varchar(64) NOT NULL,
    source_scope_json jsonb NOT NULL,
    source_scope_sha256 varchar(64) NOT NULL,
    manifest_sha256 varchar(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_model_run_evidence_seals PRIMARY KEY (workspace_id,id),
    CONSTRAINT uq_model_run_evidence_seals_run UNIQUE (workspace_id,run_id),
    CONSTRAINT fk_model_run_evidence_seals_run FOREIGN KEY (workspace_id,task_id,run_id)
        REFERENCES public.research_runs(workspace_id,task_id,id),
    CONSTRAINT ck_model_run_evidence_seals_json CHECK (
        jsonb_typeof(source_scope_json)='array' AND jsonb_array_length(source_scope_json) BETWEEN 1 AND 3
        AND source_scope_sha256 ~ '^[0-9a-f]{64}$'
        AND manifest_sha256 ~ '^[0-9a-f]{64}$'
        AND source_scope_sha256=public.cr_model_json_sha(source_scope_json)
    )
);

CREATE TABLE public.model_run_evidence_seal_items (
    workspace_id uuid NOT NULL,
    seal_id uuid NOT NULL,
    ordinal integer NOT NULL,
    evidence_id varchar(8) NOT NULL,
    source_id uuid NOT NULL,
    source_version_id uuid NOT NULL,
    chunk_id uuid NOT NULL,
    source_sha256 varchar(64) NOT NULL,
    manifest_sha256 varchar(64) NOT NULL,
    chunk_sha256 varchar(64) NOT NULL,
    locator_sha256 varchar(64) NOT NULL,
    locator_json jsonb NOT NULL,
    CONSTRAINT pk_model_run_evidence_seal_items PRIMARY KEY (workspace_id,seal_id,ordinal),
    CONSTRAINT uq_model_run_evidence_seal_items_chunk UNIQUE (workspace_id,seal_id,chunk_id),
    CONSTRAINT uq_model_run_evidence_seal_items_id UNIQUE (workspace_id,seal_id,evidence_id),
    CONSTRAINT fk_model_run_evidence_seal_items_seal FOREIGN KEY (workspace_id,seal_id)
        REFERENCES public.model_run_evidence_seals(workspace_id,id),
    CONSTRAINT fk_model_run_evidence_seal_items_version FOREIGN KEY (workspace_id,source_id,source_version_id)
        REFERENCES public.source_versions(workspace_id,source_id,id),
    CONSTRAINT fk_model_run_evidence_seal_items_chunk FOREIGN KEY (workspace_id,source_version_id,chunk_id)
        REFERENCES public.chunks(workspace_id,source_version_id,id),
    CONSTRAINT ck_model_run_evidence_seal_items_shape CHECK (
        ordinal BETWEEN 1 AND 20 AND evidence_id='e'||ordinal::text
        AND source_sha256 ~ '^[0-9a-f]{64}$'
        AND manifest_sha256 ~ '^[0-9a-f]{64}$'
        AND chunk_sha256 ~ '^[0-9a-f]{64}$'
        AND locator_sha256=public.cr_model_json_sha(locator_json)
        AND jsonb_typeof(locator_json)='object'
    )
);

ALTER TABLE public.model_run_evidence_seals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.model_run_evidence_seals FORCE ROW LEVEL SECURITY;
ALTER TABLE public.model_run_evidence_seal_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.model_run_evidence_seal_items FORCE ROW LEVEL SECURITY;

CREATE POLICY model_evidence_seal_read ON public.model_run_evidence_seals
    FOR SELECT TO cr_app USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_evidence_seal_item_read ON public.model_run_evidence_seal_items
    FOR SELECT TO cr_app USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_evidence_seal_executor_read ON public.model_run_evidence_seals
    FOR SELECT TO cr_model_ledger_executor USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_evidence_seal_item_executor_read ON public.model_run_evidence_seal_items
    FOR SELECT TO cr_model_ledger_executor USING (workspace_id=public.cr_workspace_id());
CREATE POLICY model_evidence_seal_executor_insert ON public.model_run_evidence_seals
    FOR INSERT TO cr_model_ledger_executor WITH CHECK (workspace_id=public.cr_workspace_id());
CREATE POLICY model_evidence_seal_item_executor_insert ON public.model_run_evidence_seal_items
    FOR INSERT TO cr_model_ledger_executor WITH CHECK (workspace_id=public.cr_workspace_id());

REVOKE ALL ON public.model_run_evidence_seals,public.model_run_evidence_seal_items FROM PUBLIC;
GRANT SELECT ON public.model_run_evidence_seals,public.model_run_evidence_seal_items TO cr_app;
GRANT SELECT,INSERT ON public.model_run_evidence_seals,public.model_run_evidence_seal_items TO cr_model_ledger_executor;

CREATE OR REPLACE FUNCTION public.cr_model_config_valid(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public AS $$
    SELECT coalesce(public.cr_model_config_v1_valid(value) OR public.cr_model_config_v3_valid(value) OR (
        value->>'config_version'='model-config-v2'
        AND public.cr_model_config_v1_valid(value - ARRAY['config_version','connect_timeout_ms','io_timeout_ms',
            'max_evidence','max_evidence_bytes','max_total_evidence_bytes','max_requests','max_input_bytes','max_output_tokens'])
        AND public.cr_model_uint(value->'connect_timeout_ms',1,10000)
        AND public.cr_model_uint(value->'io_timeout_ms',1,30000)
        AND public.cr_model_uint(value->'max_evidence',0,20)
        AND public.cr_model_uint(value->'max_evidence_bytes',1,16000)
        AND public.cr_model_uint(value->'max_total_evidence_bytes',1,64000)
        AND public.cr_model_uint(value->'max_requests',1,1)
        AND public.cr_model_uint(value->'max_input_bytes',1,131072)
        AND public.cr_model_uint(value->'max_output_tokens',1,4096)
    ),false)
$$;

ALTER TABLE public.tool_operations DROP CONSTRAINT ck_model_operation_identity;
ALTER TABLE public.tool_operations ADD CONSTRAINT ck_model_operation_identity CHECK (
    operation_slot='report.generate.v1' AND classification='paid_model'
    AND provider='deepseek' AND model='deepseek-flash'
    AND report_schema='research-report-v1'
    AND payload_bytes BETWEEN 1 AND 131072 AND plan_revision>0 AND version>0
    AND payload_sha256 ~ '^[0-9a-f]{64}$' AND config_sha256 ~ '^[0-9a-f]{64}$'
    AND plan_digest ~ '^[0-9a-f]{64}$'
    AND (
        (adapter_version='deepseek-strict-report-v1'
            AND operation_config_json->>'config_version' IN ('model-config-v2','model-config-v1'))
        OR
        (adapter_version='deepseek-strict-profile-report-v2'
            AND operation_config_json->>'config_version'='model-config-v3'
            AND operation_config_json->>'payload_version'='profile-report-payload-v2')
    )
);

CREATE OR REPLACE FUNCTION public.cr_model_seal_evidence(
    run_key uuid, lease_owner text, lease_fence integer,
    source_scope jsonb, manifest_hash text, items jsonb
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); r record; t record; old record; seal_id uuid:=gen_random_uuid(); item record;
BEGIN
    IF session_user<>'cr_app' OR source_scope IS NULL OR jsonb_typeof(source_scope) IS DISTINCT FROM 'array'
       OR jsonb_array_length(source_scope) NOT BETWEEN 1 AND 3 OR manifest_hash !~ '^[0-9a-f]{64}$'
       OR items IS NULL OR jsonb_typeof(items) IS DISTINCT FROM 'array' OR jsonb_array_length(items) NOT BETWEEN 1 AND 20
       OR manifest_hash IS DISTINCT FROM public.cr_model_json_sha(items) THEN
        RAISE EXCEPTION 'model evidence seal invalid' USING ERRCODE='23514';
    END IF;
    r:=public.cr_model_lock_context(run_key);
    SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=r.task_id;
    IF t.id IS NULL OR t.current_run_id IS DISTINCT FROM r.id OR NOT t.model_ledger_required
       OR NOT r.model_ledger_required OR r.graph_version IS DISTINCT FROM 'research-model-v2'
       OR r.status<>'running' OR t.cancel_requested OR t.pause_requested
       OR r.lease_owner IS DISTINCT FROM lease_owner OR r.fencing_token IS DISTINCT FROM lease_fence
       OR r.lease_until IS NULL OR r.lease_until<=clock_timestamp() THEN
        RAISE EXCEPTION 'model evidence seal denied' USING ERRCODE='42501';
    END IF;
    IF EXISTS (
        SELECT 1 FROM jsonb_array_elements(items) WITH ORDINALITY x(value,n)
        WHERE NOT public.cr_model_keys(x.value,ARRAY['ordinal','evidence_id','source_id','source_version_id','chunk_id',
            'source_sha256','manifest_sha256','chunk_sha256','locator_sha256','locator_json'])
          OR (x.value->>'ordinal')::numeric<>x.n
          OR x.value->>'evidence_id'<>('e'||x.n::text)
    ) THEN
        RAISE EXCEPTION 'model evidence seal item invalid' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM jsonb_array_elements(source_scope) x(value)
        WHERE NOT public.cr_model_keys(x.value,ARRAY['source_id','source_version_id','canonical_uri','commit_sha'])
           OR (x.value->>'source_id')::uuid IS NULL
           OR (x.value->>'source_version_id')::uuid IS NULL
           OR btrim(x.value->>'canonical_uri')=''
           OR btrim(x.value->>'commit_sha')=''
    ) THEN
        RAISE EXCEPTION 'model evidence source scope invalid' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM jsonb_array_elements(source_scope) x(value)
        GROUP BY x.value->>'source_id', x.value->>'source_version_id'
        HAVING count(*) > 1
    ) OR EXISTS (
        SELECT 1
        FROM jsonb_array_elements(source_scope) x(value)
        WHERE NOT EXISTS (
            SELECT 1
            FROM jsonb_array_elements(items) y(value)
            WHERE y.value->>'source_id' = x.value->>'source_id'
              AND y.value->>'source_version_id' = x.value->>'source_version_id'
        )
    ) THEN
        RAISE EXCEPTION 'model evidence source scope mismatch' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM jsonb_array_elements(source_scope) x(value)
        LEFT JOIN public.sources src
          ON src.workspace_id=w AND src.id=(x.value->>'source_id')::uuid
        LEFT JOIN public.source_versions v
          ON v.workspace_id=w AND v.source_id=src.id
         AND v.id=(x.value->>'source_version_id')::uuid
        WHERE src.id IS NULL OR v.id IS NULL
           OR src.canonical_uri IS DISTINCT FROM x.value->>'canonical_uri'
           OR v.commit_sha IS DISTINCT FROM x.value->>'commit_sha'
           OR strpos(src.canonical_uri,'#')=0
           OR split_part(src.canonical_uri,'#',2)=''
           OR NOT EXISTS (
               SELECT 1
               FROM jsonb_array_elements_text(
                   r.input_snapshot->'plan'->'content'->'source_urls'
               ) u(url)
               WHERE regexp_replace(u.url, '^[a-z][a-z0-9+.-]*://[^/]+/', '')
                     = regexp_replace(split_part(src.canonical_uri,'#',1),
                                      '^[a-z][a-z0-9+.-]*://[^/]+/', '')
                       || '/' || v.commit_sha || '/' || split_part(src.canonical_uri,'#',2)
           )
    ) THEN
        RAISE EXCEPTION 'model evidence source unconfirmed' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM jsonb_array_elements(items) x(value)
        WHERE NOT EXISTS (
            SELECT 1
            FROM public.source_versions v
            JOIN public.sources src ON src.workspace_id=v.workspace_id AND src.id=v.source_id
            JOIN public.chunks c ON c.workspace_id=v.workspace_id AND c.source_version_id=v.id
            WHERE v.workspace_id=w AND v.source_id=(x.value->>'source_id')::uuid
              AND v.id=(x.value->>'source_version_id')::uuid
              AND c.id=(x.value->>'chunk_id')::uuid
              AND v.storage_format='sha256-v1' AND v.index_status='ready' AND v.published_at IS NOT NULL
              AND src.status='active'
              AND v.content_hash=x.value->>'source_sha256'
              AND v.manifest_sha256=x.value->>'manifest_sha256'
              AND c.content_hash=x.value->>'chunk_sha256'
              AND c.locator_json IS NOT DISTINCT FROM x.value->'locator_json'
              AND public.cr_model_json_sha(c.locator_json)=x.value->>'locator_sha256'
              AND EXISTS (
                  SELECT 1 FROM jsonb_array_elements(source_scope) scope(value)
                  WHERE (scope.value->>'source_id')::uuid=v.source_id
                    AND (scope.value->>'source_version_id')::uuid=v.id
                    AND scope.value->>'canonical_uri'=src.canonical_uri
                    AND scope.value->>'commit_sha'=v.commit_sha
              )
        )
    ) THEN
        RAISE EXCEPTION 'model evidence source mismatch' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.model_run_evidence_seals(workspace_id,id,task_id,run_id,plan_revision,plan_digest,
        source_scope_json,source_scope_sha256,manifest_sha256)
    VALUES(w,seal_id,t.id,r.id,(r.input_snapshot->'plan'->>'revision')::integer,
        public.cr_model_plan_digest(r.input_snapshot),source_scope,public.cr_model_json_sha(source_scope),manifest_hash)
    ON CONFLICT (workspace_id,run_id) DO NOTHING;
    IF FOUND THEN
        FOR item IN SELECT * FROM jsonb_to_recordset(items) AS x(ordinal integer,evidence_id text,source_id uuid,
            source_version_id uuid,chunk_id uuid,source_sha256 text,manifest_sha256 text,chunk_sha256 text,
            locator_sha256 text,locator_json jsonb) LOOP
            INSERT INTO public.model_run_evidence_seal_items VALUES(w,seal_id,item.ordinal,item.evidence_id,
                item.source_id,item.source_version_id,item.chunk_id,item.source_sha256,item.manifest_sha256,
                item.chunk_sha256,item.locator_sha256,item.locator_json);
        END LOOP;
        RETURN seal_id;
    END IF;
    SELECT * INTO old FROM public.model_run_evidence_seals WHERE workspace_id=w AND run_id=r.id;
    IF old.id IS NULL THEN
        RAISE EXCEPTION 'model evidence seal unavailable' USING ERRCODE='40001';
    END IF;
    IF old.source_scope_sha256 IS DISTINCT FROM public.cr_model_json_sha(source_scope)
       OR old.manifest_sha256 IS DISTINCT FROM manifest_hash
       OR EXISTS (
           SELECT 1 FROM (
               SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY (x->>'ordinal')::integer),'[]'::jsonb) value
               FROM jsonb_array_elements(items) x
           ) incoming
           WHERE incoming.value IS DISTINCT FROM (
               SELECT coalesce(jsonb_agg(jsonb_build_object(
                   'ordinal',i.ordinal,'evidence_id',i.evidence_id,'source_id',i.source_id,
                   'source_version_id',i.source_version_id,'chunk_id',i.chunk_id,
                   'source_sha256',i.source_sha256,'manifest_sha256',i.manifest_sha256,
                   'chunk_sha256',i.chunk_sha256,'locator_sha256',i.locator_sha256,
                   'locator_json',i.locator_json) ORDER BY i.ordinal),'[]'::jsonb)
               FROM public.model_run_evidence_seal_items i
               WHERE i.workspace_id=w AND i.seal_id=old.id
           )
       ) THEN
        RAISE EXCEPTION 'model evidence seal conflict' USING ERRCODE='23505';
    END IF;
    RETURN old.id;
END $$;

ALTER FUNCTION public.cr_model_seal_evidence(uuid,text,integer,jsonb,text,jsonb) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_seal_evidence(uuid,text,integer,jsonb,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_seal_evidence(uuid,text,integer,jsonb,text,jsonb) TO cr_app;

CREATE OR REPLACE FUNCTION public.cr_model_prepare_operation(
 run_key uuid, config_value jsonb, binding_value jsonb, payload_hash text, payload_size integer, evidence_value jsonb
) RETURNS TABLE(operation_id uuid,reused boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE w uuid:=public.cr_workspace_id(); r record; t record; b record; old record; e record; new_id uuid; adapter text;
BEGIN
 r:=public.cr_model_lock_context(run_key);
 SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=r.task_id;
 SELECT * INTO b FROM public.model_run_budgets WHERE workspace_id=w AND run_id=r.id;
 IF NOT public.cr_model_config_valid(config_value) OR payload_hash !~ '^[0-9a-f]{64}$' OR payload_size NOT BETWEEN 1 AND 131072
    OR config_value IS DISTINCT FROM b.config_json OR evidence_value IS NULL OR jsonb_typeof(evidence_value) IS DISTINCT FROM 'array'
    OR jsonb_array_length(evidence_value)>20 OR t.current_run_id IS DISTINCT FROM r.id OR r.status<>'running'
    OR t.cancel_requested OR t.pause_requested OR r.lease_until IS NULL OR r.lease_until<=clock_timestamp() THEN
   RAISE EXCEPTION 'model prepare invalid' USING ERRCODE='23514';
 END IF;
 adapter:=CASE WHEN config_value->>'config_version'='model-config-v3' THEN 'deepseek-strict-profile-report-v2' ELSE 'deepseek-strict-report-v1' END;
 IF adapter='deepseek-strict-profile-report-v2' AND (
    jsonb_array_length(evidence_value)=0 OR NOT EXISTS (
        SELECT 1
        FROM public.model_run_evidence_seals s
        WHERE s.workspace_id=w AND s.run_id=r.id
          AND evidence_value IS NOT DISTINCT FROM (
              SELECT coalesce(jsonb_agg(jsonb_build_object(
                  'ordinal',ordinal,'evidence_id',evidence_id,'source_id',source_id,
                  'source_version_id',source_version_id,'chunk_id',chunk_id,
                  'source_sha256',source_sha256,'manifest_sha256',manifest_sha256,
                  'chunk_sha256',chunk_sha256,'locator_sha256',locator_sha256,
                  'locator_json',locator_json) ORDER BY ordinal),'[]'::jsonb)
              FROM public.model_run_evidence_seal_items i
              WHERE i.workspace_id=w AND i.seal_id=s.id
          )
    )
 ) THEN RAISE EXCEPTION 'model evidence seal required' USING ERRCODE='23514'; END IF;
 FOR e IN SELECT value item, ordinality n FROM jsonb_array_elements(evidence_value) WITH ORDINALITY LOOP
   IF NOT coalesce(public.cr_model_keys(e.item,ARRAY['ordinal','evidence_id','source_id','source_version_id','chunk_id','source_sha256','manifest_sha256','chunk_sha256','locator_sha256','locator_json'])
     AND public.cr_model_uint(e.item->'ordinal',1,20) AND (e.item->>'ordinal')::numeric=e.n
     AND e.item->>'evidence_id'='e'||e.n::text,false) THEN
     RAISE EXCEPTION 'model evidence shape invalid' USING ERRCODE='23514';
   END IF;
 END LOOP;
 SELECT * INTO old FROM public.tool_operations WHERE workspace_id=w AND task_id=t.id AND operation_slot='report.generate.v1' FOR UPDATE;
 IF old.id IS NOT NULL THEN
   IF old.run_id<>r.id OR old.binding_sha256<>public.cr_model_json_sha(binding_value) OR old.payload_sha256<>payload_hash
      OR old.payload_bytes<>payload_size OR old.operation_config_json IS DISTINCT FROM config_value THEN
     RAISE EXCEPTION 'model operation conflict' USING ERRCODE='23505';
   END IF;
   RETURN QUERY SELECT old.id,true; RETURN;
 END IF;
 new_id:=gen_random_uuid();
 INSERT INTO public.tool_operations(workspace_id,id,task_id,run_id,account_id,operation_slot,classification,status,plan_revision,plan_digest,
 binding_json,binding_sha256,payload_sha256,payload_bytes,provider,model,adapter_version,report_schema,config_sha256,operation_config_json)
 VALUES(w,new_id,t.id,r.id,b.account_id,'report.generate.v1','paid_model','PREPARED',b.plan_revision,b.plan_digest,binding_value,
 public.cr_model_json_sha(binding_value),payload_hash,payload_size,'deepseek','deepseek-flash',adapter,'research-report-v1',b.config_sha256,config_value);
 FOR e IN SELECT * FROM jsonb_to_recordset(evidence_value) AS x(ordinal integer,evidence_id text,source_id uuid,source_version_id uuid,chunk_id uuid,
 source_sha256 text,manifest_sha256 text,chunk_sha256 text,locator_sha256 text,locator_json jsonb) LOOP
   INSERT INTO public.tool_operation_evidence VALUES(w,new_id,e.ordinal,e.evidence_id,e.source_id,e.source_version_id,e.chunk_id,
     e.source_sha256,e.manifest_sha256,e.chunk_sha256,e.locator_sha256,e.locator_json);
 END LOOP;
 PERFORM public.cr_model_assert_active(new_id,r.lease_owner,r.fencing_token,false,true);
 RETURN QUERY SELECT new_id,false;
END $$;

CREATE OR REPLACE FUNCTION public.cr_model_prepare_operation(run_key uuid,config_value jsonb,binding_value jsonb,payload_hash text,payload_size integer)
RETURNS TABLE(operation_id uuid,reused boolean) LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on AS $$
 SELECT * FROM public.cr_model_prepare_operation(run_key,config_value,binding_value,payload_hash,payload_size,'[]'::jsonb)
$$;

-- G1-B narrow extension of the 0017 consent function: preserve every
-- existing check and allow at most one fully bound PREPARED report operation.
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
    ELSIF TG_TABLE_NAME='model_run_budgets' THEN
        task_key:=NEW.task_id; run_key:=NEW.run_id;
    ELSIF TG_TABLE_NAME='model_run_consents' THEN
        task_key:=NEW.task_id; run_key:=NEW.run_id;
    ELSIF TG_TABLE_NAME IN ('research_outbox_events','research_task_events') THEN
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
            AND o.account_id=b.account_id
            AND o.operation_slot='report.generate.v1'
            AND o.status='PREPARED'
            AND o.adapter_version='deepseek-strict-profile-report-v2'
            AND o.report_schema='research-report-v1'
            AND o.plan_revision=b.plan_revision AND o.plan_digest=b.plan_digest
            AND o.config_sha256=b.config_sha256
            AND o.operation_config_json IS NOT DISTINCT FROM b.config_json
            AND o.operation_config_json->>'config_version'='model-config-v3'
            AND o.operation_config_json->>'payload_version'='profile-report-payload-v2'
            AND o.provider='deepseek' AND o.model='deepseek-flash'
            AND o.binding_json->>'version'='model-binding-v1'
            AND o.binding_json->>'workspace_id'=w::text
            AND o.binding_json->>'task_id'=t.id::text
            AND o.binding_json->>'run_id'=r.id::text
            AND o.binding_json->>'account_id'=b.account_id::text
            AND o.binding_json->>'plan_revision'=o.plan_revision::text
            AND o.binding_json->>'plan_digest'=o.plan_digest
            AND o.binding_json->>'config_sha256'=o.config_sha256
            AND o.binding_json->>'payload_sha256'=o.payload_sha256
            AND o.binding_json->>'provider'=o.provider
            AND o.binding_json->>'model'=o.model
            AND o.binding_json->>'endpoint'='deepseek-beta-chat-completions'
            AND o.binding_json->>'graph_version'=r.graph_version
            AND jsonb_array_length(coalesce(ev.payload,'[]'::jsonb)) BETWEEN 1 AND 20
            AND ev.payload IS NOT DISTINCT FROM seal.payload
            AND o.binding_json->>'evidence_sha256'=
                public.cr_model_json_sha(coalesce(ev.payload,'[]'::jsonb))
            AND seal.id IS NOT NULL
            AND seal.plan_revision=o.plan_revision
            AND seal.plan_digest=o.plan_digest
            AND seal.manifest_sha256=public.cr_model_json_sha(seal.payload)
            AND NOT EXISTS (
                SELECT 1 FROM public.tool_attempts a
                WHERE a.workspace_id=w AND a.operation_id=o.id
            )
            AND NOT EXISTS (
                SELECT 1 FROM public.usage_ledger u
                WHERE u.workspace_id=w AND u.operation_id=o.id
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
            RAISE EXCEPTION 'confirmed profile consent mismatch' USING ERRCODE='23514';
        END IF;
    ELSE
        RAISE EXCEPTION 'profile plan status invalid' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;

ALTER FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb) TO cr_app;

-- Keep readiness tied to the actual single Alembic head after adding the seal.
CREATE OR REPLACE FUNCTION public.cr_model_consent_ready() RETURNS boolean
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE confirm_function regprocedure;
BEGIN
    IF (SELECT version_num FROM public.alembic_version)
       IS DISTINCT FROM '0020_model_graph_adapter' THEN RETURN false; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE rolname='cr_model_consent_executor'
          AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
          AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
    ) OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_app') THEN RETURN false; END IF;
    IF to_regclass('public.model_run_consents') IS NULL
       OR to_regclass('public.model_run_evidence_seals') IS NULL
       OR to_regclass('public.model_run_evidence_seal_items') IS NULL THEN RETURN false; END IF;
    confirm_function:=to_regprocedure('public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)');
    IF confirm_function IS NULL OR NOT EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
        WHERE p.oid=confirm_function AND p.prosecdef AND r.rolname='cr_model_consent_executor'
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
       OR has_table_privilege('cr_app','model_run_consents','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seals','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seal_items','SELECT') IS NOT TRUE
       OR has_table_privilege('cr_app','model_run_evidence_seals','INSERT')
       OR has_table_privilege('cr_app','model_run_evidence_seal_items','INSERT')
       OR has_function_privilege('cr_app',confirm_function,'EXECUTE') IS NOT TRUE THEN RETURN false; END IF;
    RETURN true;
END $$;

CREATE TABLE saved_resources (
    workspace_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    id uuid NOT NULL,
    revision integer NOT NULL,
    title varchar(160) NOT NULL,
    url text,
    category varchar(48) NOT NULL DEFAULT '',
    note text NOT NULL DEFAULT '',
    tags jsonb NOT NULL DEFAULT '[]'::jsonb,
    source_id uuid,
    source_version_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz,
    PRIMARY KEY (workspace_id, owner_id, id),
    CONSTRAINT fk_saved_resources_owner FOREIGN KEY (workspace_id, owner_id)
        REFERENCES memberships(workspace_id, user_id),
    CONSTRAINT fk_saved_resources_source_version FOREIGN KEY (workspace_id, source_id, source_version_id)
        REFERENCES source_versions(workspace_id, source_id, id),
    CONSTRAINT ck_saved_resources_revision CHECK (revision BETWEEN 1 AND 100001),
    CONSTRAINT ck_saved_resources_title CHECK (btrim(title) <> ''),
    CONSTRAINT ck_saved_resources_content CHECK (length(note) <= 12000 AND (url IS NOT NULL OR btrim(note) <> '')),
    CONSTRAINT ck_saved_resources_url CHECK (url IS NULL OR (length(url) <= 2048
        AND url ~ '^https?://' AND url !~ '^https?://[^/]*@')),
    CONSTRAINT ck_saved_resources_source_pair CHECK ((source_id IS NULL) = (source_version_id IS NULL)),
    CONSTRAINT ck_saved_resources_tags CHECK (jsonb_typeof(tags) = 'array' AND jsonb_array_length(tags) <= 8)
);
CREATE INDEX ix_saved_resources_owner_updated ON saved_resources(workspace_id, owner_id, updated_at);
CREATE UNIQUE INDEX uq_saved_resources_owner_url ON saved_resources(workspace_id, owner_id, url)
    WHERE removed_at IS NULL AND url IS NOT NULL;
ALTER TABLE saved_resources ENABLE ROW LEVEL SECURITY;
ALTER TABLE saved_resources FORCE ROW LEVEL SECURITY;
CREATE POLICY saved_resources_owner ON saved_resources TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT, INSERT, UPDATE ON saved_resources TO cr_app;

CREATE FUNCTION saved_resource_guard_row() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE tag jsonb;
BEGIN
    IF TG_OP = 'UPDATE' AND (OLD.removed_at IS NOT NULL
        OR (NEW.workspace_id, NEW.owner_id, NEW.id, NEW.created_at, NEW.source_id, NEW.source_version_id)
        IS DISTINCT FROM (OLD.workspace_id, OLD.owner_id, OLD.id, OLD.created_at, OLD.source_id, OLD.source_version_id)
        OR NEW.revision <> OLD.revision + 1) THEN
        RAISE EXCEPTION 'saved resource update violates revision or immutable metadata' USING ERRCODE='23514';
    END IF;
    FOR tag IN SELECT value FROM jsonb_array_elements(NEW.tags) LOOP
        IF jsonb_typeof(tag) <> 'string' OR length(btrim(tag #>> '{}')) NOT BETWEEN 1 AND 32 THEN
            RAISE EXCEPTION 'invalid resource tag' USING ERRCODE='23514';
        END IF;
    END LOOP;
    RETURN NEW;
END $$;
CREATE TRIGGER saved_resources_guard BEFORE INSERT OR UPDATE ON saved_resources
    FOR EACH ROW EXECUTE FUNCTION saved_resource_guard_row();

DO $readiness$
DECLARE definition text;
BEGIN
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0030_interview_preparation_plans' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready migration contract';
    END IF;
    definition := replace(definition, '0030_interview_preparation_plans', '0031_saved_resources');
    IF position('RETURN public.cr_model_resume_ready();' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready readiness contract';
    END IF;
    definition := replace(definition,
        'RETURN public.cr_model_resume_ready();',
        $patch$IF NOT (SELECT c.relrowsecurity AND c.relforcerowsecurity
            FROM pg_class c WHERE c.oid='public.saved_resources'::regclass)
           OR has_table_privilege('cr_app','saved_resources','SELECT') IS NOT TRUE
           OR has_table_privilege('cr_app','saved_resources','INSERT') IS NOT TRUE
           OR has_table_privilege('cr_app','saved_resources','UPDATE') IS NOT TRUE
           OR has_table_privilege('cr_app','saved_resources','DELETE') IS TRUE
           OR NOT EXISTS (SELECT 1 FROM pg_policy p
               WHERE p.polrelid='public.saved_resources'::regclass AND p.polname='saved_resources_owner'
                 AND p.polcmd='*' AND p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='cr_app')]
                 AND pg_get_expr(p.polqual,p.polrelid)='((workspace_id = cr_workspace_id()) AND (owner_id = cr_actor_id()))'
                 AND pg_get_expr(p.polwithcheck,p.polrelid)='((workspace_id = cr_workspace_id()) AND (owner_id = cr_actor_id()))')
           OR NOT EXISTS (SELECT 1 FROM pg_trigger t WHERE t.tgrelid='public.saved_resources'::regclass
               AND t.tgname='saved_resources_guard' AND t.tgenabled='O'
               AND t.tgfoid='public.saved_resource_guard_row()'::regprocedure)
        THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();$patch$);
    EXECUTE definition;
END $readiness$;

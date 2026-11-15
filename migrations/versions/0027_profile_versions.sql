CREATE TABLE profile_versions (
    id uuid PRIMARY KEY, workspace_id uuid NOT NULL, owner_id uuid NOT NULL, revision integer NOT NULL,
    schema_version varchar(32) NOT NULL, content_json jsonb NOT NULL,
    content_sha256 varchar(64) NOT NULL, request_id uuid NOT NULL, source_version_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_profile_versions_workspace_id UNIQUE (workspace_id, id),
    CONSTRAINT uq_profile_versions_owner_revision UNIQUE (workspace_id, owner_id, revision),
    CONSTRAINT uq_profile_versions_owner_request UNIQUE (workspace_id, owner_id, request_id),
    CONSTRAINT fk_profile_versions_owner FOREIGN KEY (workspace_id, owner_id)
        REFERENCES memberships(workspace_id, user_id),
    CONSTRAINT fk_profile_versions_source FOREIGN KEY (workspace_id, source_version_id)
        REFERENCES source_versions(workspace_id, id),
    CONSTRAINT ck_profile_versions_schema CHECK (schema_version = 'interview-profile-v1'),
    CONSTRAINT ck_profile_versions_content CHECK
        (jsonb_typeof(content_json) = 'object' AND content_json <> '{}'::jsonb),
    CONSTRAINT ck_profile_versions_content_sha256 CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_profile_versions_revision CHECK (revision > 0),
    CONSTRAINT ck_profile_versions_revision_limit CHECK (revision <= 100000)
);

CREATE INDEX ix_profile_versions_source ON profile_versions(workspace_id, source_version_id);

ALTER TABLE profile_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE profile_versions FORCE ROW LEVEL SECURITY;

CREATE POLICY profile_versions_owner ON profile_versions TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());

GRANT SELECT, INSERT ON profile_versions TO cr_app;

DO $readiness$
DECLARE
    ready_definition text;
BEGIN
    ready_definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF length(ready_definition) - length(replace(ready_definition,
        '0026_research_delivery', '')) <> length('0026_research_delivery') THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready migration contract';
    END IF;
    ready_definition := replace(ready_definition, '0026_research_delivery', '0027_profile_versions');
    IF position('RETURN public.cr_model_resume_ready();' IN ready_definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready readiness contract';
    END IF;
    ready_definition := replace(ready_definition,
        'RETURN public.cr_model_resume_ready();',
        $patch$IF NOT (SELECT c.relrowsecurity AND c.relforcerowsecurity
            FROM pg_class c WHERE c.oid='public.profile_versions'::regclass)
           OR has_table_privilege('cr_app','profile_versions','SELECT') IS NOT TRUE
           OR has_table_privilege('cr_app','profile_versions','INSERT') IS NOT TRUE
           OR has_table_privilege('cr_app','profile_versions','UPDATE') IS TRUE
           OR has_table_privilege('cr_app','profile_versions','DELETE') IS TRUE
        THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();$patch$);
    EXECUTE ready_definition;
END $readiness$;

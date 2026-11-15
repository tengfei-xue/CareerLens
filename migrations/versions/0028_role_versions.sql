CREATE TABLE role_versions (
    id uuid PRIMARY KEY, workspace_id uuid NOT NULL, owner_id uuid NOT NULL, role_id uuid NOT NULL,
    revision integer NOT NULL, request_id uuid NOT NULL, title varchar(120) NOT NULL,
    company varchar(120), location varchar(120), source_kind varchar(24) NOT NULL,
    source_url text, description text NOT NULL, content_sha256 varchar(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_role_versions_workspace_id UNIQUE (workspace_id, id),
    CONSTRAINT uq_role_versions_owner_revision UNIQUE (workspace_id, owner_id, role_id, revision),
    CONSTRAINT uq_role_versions_owner_request UNIQUE (workspace_id, owner_id, request_id),
    CONSTRAINT fk_role_versions_owner FOREIGN KEY (workspace_id, owner_id)
        REFERENCES memberships(workspace_id, user_id),
    CONSTRAINT ck_role_versions_revision CHECK (revision > 0 AND revision <= 100000),
    CONSTRAINT ck_role_versions_title CHECK (btrim(title) <> ''),
    CONSTRAINT ck_role_versions_description CHECK (btrim(description) <> '' AND length(description) <= 12000),
    CONSTRAINT ck_role_versions_source_kind CHECK (source_kind IN ('manual', 'user_url', 'platform')),
    CONSTRAINT ck_role_versions_content_sha256 CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_role_versions_source_url CHECK (source_url IS NULL OR (source_url ~ '^https?://' AND source_url !~ '^https?://[^/]*@'))
);

CREATE INDEX ix_role_versions_owner ON role_versions(workspace_id, owner_id, created_at);
ALTER TABLE role_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE role_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY role_versions_owner ON role_versions TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT, INSERT ON role_versions TO cr_app;

DO $readiness$
DECLARE definition text;
BEGIN
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0027_profile_versions' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready migration contract';
    END IF;
    definition := replace(definition, '0027_profile_versions', '0028_role_versions');
    IF position('RETURN public.cr_model_resume_ready();' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready readiness contract';
    END IF;
    definition := replace(definition,
        'RETURN public.cr_model_resume_ready();',
        $patch$IF NOT (SELECT c.relrowsecurity AND c.relforcerowsecurity
            FROM pg_class c WHERE c.oid='public.role_versions'::regclass)
           OR has_table_privilege('cr_app','role_versions','SELECT') IS NOT TRUE
           OR has_table_privilege('cr_app','role_versions','INSERT') IS NOT TRUE
           OR has_table_privilege('cr_app','role_versions','UPDATE') IS TRUE
           OR has_table_privilege('cr_app','role_versions','DELETE') IS TRUE
        THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();$patch$);
    EXECUTE definition;
END $readiness$;

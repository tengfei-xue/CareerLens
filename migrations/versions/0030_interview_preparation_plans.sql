ALTER TABLE profile_versions
    ADD CONSTRAINT uq_profile_versions_owner_id_revision
    UNIQUE (workspace_id, owner_id, id, revision);

CREATE TABLE interview_preparation_plans (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    request_id uuid NOT NULL,
    role_id uuid NOT NULL,
    role_revision integer NOT NULL,
    role_sha256 varchar(64) NOT NULL,
    profile_version_id uuid NOT NULL,
    profile_revision integer NOT NULL,
    profile_sha256 varchar(64) NOT NULL,
    deliverables_json jsonb NOT NULL,
    time_budget_seconds integer NOT NULL,
    snapshot_json jsonb NOT NULL,
    snapshot_sha256 varchar(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_preparation_plans_owner_request UNIQUE (workspace_id, owner_id, request_id),
    CONSTRAINT fk_preparation_plans_owner FOREIGN KEY (workspace_id, owner_id)
        REFERENCES memberships(workspace_id, user_id),
    CONSTRAINT fk_preparation_plans_role_version FOREIGN KEY (workspace_id, owner_id, role_id, role_revision)
        REFERENCES role_versions(workspace_id, owner_id, role_id, revision),
    CONSTRAINT fk_preparation_plans_profile_version FOREIGN KEY
        (workspace_id, owner_id, profile_version_id, profile_revision)
        REFERENCES profile_versions(workspace_id, owner_id, id, revision),
    CONSTRAINT ck_preparation_plans_revisions CHECK (role_revision > 0 AND profile_revision > 0),
    CONSTRAINT ck_preparation_plans_input_hashes CHECK (
        role_sha256 ~ '^[0-9a-f]{64}$' AND profile_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_preparation_plans_deliverables CHECK (
        jsonb_typeof(deliverables_json) = 'array' AND jsonb_array_length(deliverables_json) BETWEEN 1 AND 3
        AND deliverables_json <@ '["gap_report","skill_recommendations","interview_checklist"]'::jsonb),
    CONSTRAINT ck_preparation_plans_budget CHECK (time_budget_seconds IN (600, 1200)),
    CONSTRAINT ck_preparation_plans_snapshot CHECK (
        jsonb_typeof(snapshot_json) = 'object' AND snapshot_sha256 ~ '^[0-9a-f]{64}$')
);
CREATE INDEX ix_preparation_plans_owner_created
    ON interview_preparation_plans(workspace_id, owner_id, created_at);
ALTER TABLE interview_preparation_plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE interview_preparation_plans FORCE ROW LEVEL SECURITY;
CREATE POLICY preparation_plans_owner ON interview_preparation_plans TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT, INSERT ON interview_preparation_plans TO cr_app;

DO $readiness$
DECLARE definition text;
BEGIN
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0029_role_archive' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready migration contract';
    END IF;
    definition := replace(definition, '0029_role_archive', '0030_interview_preparation_plans');
    IF position('RETURN public.cr_model_resume_ready();' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready readiness contract';
    END IF;
    definition := replace(definition,
        'RETURN public.cr_model_resume_ready();',
        $patch$IF NOT (SELECT c.relrowsecurity AND c.relforcerowsecurity
            FROM pg_class c WHERE c.oid='public.interview_preparation_plans'::regclass)
           OR has_table_privilege('cr_app','interview_preparation_plans','SELECT') IS NOT TRUE
           OR has_table_privilege('cr_app','interview_preparation_plans','INSERT') IS NOT TRUE
           OR has_table_privilege('cr_app','interview_preparation_plans','UPDATE') IS TRUE
           OR has_table_privilege('cr_app','interview_preparation_plans','DELETE') IS TRUE
        THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();$patch$);
    EXECUTE definition;
END $readiness$;

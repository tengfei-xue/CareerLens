CREATE TABLE job_postings (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    platform varchar(24) NOT NULL,
    platform_job_id bigint NOT NULL,
    title varchar(120) NOT NULL,
    company varchar(120) NOT NULL,
    city varchar(500) NOT NULL,
    salary varchar(120),
    requirements text NOT NULL,
    duties text NOT NULL,
    career varchar(120),
    source_url text NOT NULL,
    fetched_at timestamptz NOT NULL,
    deliver_end timestamptz,
    status varchar(16) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_job_postings_owner_platform_id UNIQUE
        (workspace_id,owner_id,platform,platform_job_id),
    CONSTRAINT fk_job_postings_owner FOREIGN KEY (workspace_id,owner_id)
        REFERENCES memberships(workspace_id,user_id),
    CONSTRAINT ck_job_postings_platform CHECK (platform='nowcoder'),
    CONSTRAINT ck_job_postings_platform_job_id CHECK (platform_job_id>0),
    CONSTRAINT ck_job_postings_identity CHECK (btrim(title)<>'' AND btrim(company)<>''),
    CONSTRAINT ck_job_postings_city CHECK (length(city)<=500),
    CONSTRAINT ck_job_postings_requirements CHECK
        (btrim(requirements)<>'' AND length(requirements)<=12000),
    CONSTRAINT ck_job_postings_duties CHECK (btrim(duties)<>'' AND length(duties)<=12000),
    CONSTRAINT ck_job_postings_source_url CHECK
        (source_url ~ '^https://www\.nowcoder\.com/jobs/detail/[1-9][0-9]{0,11}$'),
    CONSTRAINT ck_job_postings_status CHECK (status IN ('active','expired','unknown'))
);
CREATE INDEX ix_job_postings_owner_fetched
    ON job_postings(workspace_id,owner_id,fetched_at,id);
ALTER TABLE job_postings ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_postings FORCE ROW LEVEL SECURITY;
CREATE POLICY job_postings_owner ON job_postings TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT,INSERT,UPDATE ON job_postings TO cr_app;

CREATE TABLE job_discovery_runs (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    request_id uuid NOT NULL,
    platform varchar(24) NOT NULL DEFAULT 'nowcoder',
    query varchar(120) NOT NULL,
    city varchar(120),
    result_limit integer NOT NULL,
    input_sha256 varchar(64) NOT NULL,
    status varchar(16) NOT NULL,
    error_code varchar(64),
    scanned_count integer NOT NULL DEFAULT 0,
    skipped_count integer NOT NULL DEFAULT 0,
    discovered_count integer NOT NULL DEFAULT 0,
    lease_owner varchar(160),
    lease_until timestamptz,
    published_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_job_discovery_runs_request UNIQUE (workspace_id,owner_id,request_id),
    CONSTRAINT fk_job_discovery_runs_owner FOREIGN KEY (workspace_id,owner_id)
        REFERENCES memberships(workspace_id,user_id),
    CONSTRAINT ck_job_discovery_runs_platform CHECK (platform='nowcoder'),
    CONSTRAINT ck_job_discovery_runs_query CHECK (btrim(query)<>''),
    CONSTRAINT ck_job_discovery_runs_limit CHECK (result_limit BETWEEN 1 AND 100),
    CONSTRAINT ck_job_discovery_runs_digest CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_job_discovery_runs_status CHECK
        (status IN ('queued','running','succeeded','partial','failed')),
    CONSTRAINT ck_job_discovery_runs_counts CHECK
        (scanned_count>=0 AND skipped_count>=0 AND discovered_count>=0 AND attempts>=0),
    CONSTRAINT ck_job_discovery_runs_lease CHECK
        ((lease_owner IS NULL AND lease_until IS NULL) OR
         (lease_owner IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE INDEX ix_job_discovery_runs_owner_created
    ON job_discovery_runs(workspace_id,owner_id,created_at,id);
CREATE INDEX ix_job_discovery_runs_dispatch
    ON job_discovery_runs(created_at,id) WHERE status='queued';
ALTER TABLE job_discovery_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_discovery_runs FORCE ROW LEVEL SECURITY;
CREATE POLICY job_discovery_runs_owner ON job_discovery_runs TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT,INSERT,UPDATE ON job_discovery_runs TO cr_app;

DO $fence$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['job_postings','job_discovery_runs'] LOOP
        EXECUTE format('CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.%I FOR EACH STATEMENT EXECUTE FUNCTION public.cr_personal_data_write_guard()',tab);
        EXECUTE format('GRANT SELECT,DELETE ON public.%I TO cr_personal_data_executor',tab);
        EXECUTE format('CREATE POLICY personal_erasure_read ON public.%I FOR SELECT
            TO cr_personal_data_executor USING (workspace_id=cr_workspace_id())',tab);
        EXECUTE format('CREATE POLICY personal_erasure_delete ON public.%I FOR DELETE
            TO cr_personal_data_executor USING (workspace_id=cr_workspace_id()
            AND owner_id=cr_actor_id() AND public.cr_personal_deletion_authorized())',tab);
    END LOOP;
END $fence$;

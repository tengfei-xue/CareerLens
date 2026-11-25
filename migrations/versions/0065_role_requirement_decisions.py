"""Persist append-only, version-bound user decisions about role requirements."""

import re

from alembic import op
from sqlalchemy import text

revision = "0065_role_requirement_decisions"
down_revision = "0064_role_discovery_provenance"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Requirement decisions require the intact previous contract")
    op.execute("""
        CREATE TABLE public.role_requirement_decisions (
            id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            role_id uuid NOT NULL,
            requirement_line integer NOT NULL,
            revision integer NOT NULL,
            request_id uuid NOT NULL,
            request_sha256 varchar(64) NOT NULL,
            role_revision integer NOT NULL,
            role_sha256 varchar(64) NOT NULL,
            profile_version_id uuid NOT NULL,
            profile_revision integer NOT NULL,
            profile_sha256 varchar(64) NOT NULL,
            requirement_sha256 varchar(64) NOT NULL,
            status varchar(24) NOT NULL,
            detail text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_requirement_decisions_request UNIQUE(workspace_id,owner_id,request_id),
            CONSTRAINT uq_requirement_decisions_revision UNIQUE(
                workspace_id,owner_id,role_id,requirement_line,revision),
            CONSTRAINT fk_requirement_decisions_owner FOREIGN KEY(workspace_id,owner_id)
                REFERENCES public.memberships(workspace_id,user_id),
            CONSTRAINT fk_requirement_decisions_role_version FOREIGN KEY(
                workspace_id,owner_id,role_id,role_revision)
                REFERENCES public.role_versions(workspace_id,owner_id,role_id,revision),
            CONSTRAINT fk_requirement_decisions_profile_version FOREIGN KEY(
                workspace_id,owner_id,profile_version_id,profile_revision)
                REFERENCES public.profile_versions(workspace_id,owner_id,id,revision),
            CONSTRAINT ck_requirement_decisions_line CHECK(requirement_line > 0),
            CONSTRAINT ck_requirement_decisions_revision CHECK(revision BETWEEN 1 AND 100000),
            CONSTRAINT ck_requirement_decisions_revisions CHECK(role_revision > 0 AND profile_revision > 0),
            CONSTRAINT ck_requirement_decisions_hashes CHECK(
                request_sha256 ~ '^[0-9a-f]{64}$' AND role_sha256 ~ '^[0-9a-f]{64}$' AND
                profile_sha256 ~ '^[0-9a-f]{64}$' AND requirement_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_requirement_decisions_content CHECK(
                status IN ('has_experience','no_experience','unsure') AND length(detail) <= 4000 AND
                (status <> 'has_experience' OR btrim(detail) <> ''))
        );
        CREATE INDEX ix_requirement_decisions_latest ON public.role_requirement_decisions
            (workspace_id,owner_id,role_id,requirement_line,revision DESC);
        ALTER TABLE public.role_requirement_decisions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.role_requirement_decisions FORCE ROW LEVEL SECURITY;
        CREATE POLICY requirement_decisions_owner ON public.role_requirement_decisions TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY requirement_decisions_erasure_read ON public.role_requirement_decisions
            FOR SELECT TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY requirement_decisions_erasure ON public.role_requirement_decisions
            FOR DELETE TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
                AND public.cr_personal_deletion_authorized());
        GRANT SELECT,INSERT ON public.role_requirement_decisions TO cr_app;
        GRANT SELECT,DELETE ON public.role_requirement_decisions TO cr_personal_data_executor;
        REVOKE ALL ON public.role_requirement_decisions FROM PUBLIC;
        CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.role_requirement_decisions FOR EACH STATEMENT
            EXECUTE FUNCTION public.cr_personal_data_write_guard();
        CREATE FUNCTION public.cr_role_requirement_decision_guard() RETURNS trigger
            LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP='DELETE' AND current_user='cr_personal_data_executor'
                AND public.cr_personal_deletion_authorized() THEN RETURN OLD; END IF;
            RAISE EXCEPTION 'requirement decisions are append-only' USING ERRCODE='42501';
        END $$;
        REVOKE ALL ON FUNCTION public.cr_role_requirement_decision_guard() FROM PUBLIC;
        CREATE TRIGGER role_requirement_decisions_immutable BEFORE UPDATE OR DELETE
            ON public.role_requirement_decisions FOR EACH ROW
            EXECUTE FUNCTION public.cr_role_requirement_decision_guard();
    """)

    erasure = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    marker = "'interview_preparation_plans','role_versions'"
    if erasure.count(marker) != 1:
        raise RuntimeError("Unexpected personal erasure ordering contract")
    connection.exec_driver_sql(
        erasure.replace(
            marker, "'interview_preparation_plans','role_requirement_decisions','role_versions'"
        ),
        execution_options={"no_parameters": True},
    )

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    marker = "'public.users'::regclass,"
    if resume.count(marker) != 6:
        raise RuntimeError("Unexpected readiness manifest relation contract")
    resume = resume.replace(marker, "'public.role_requirement_decisions'::regclass," + marker)
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected readiness manifest digest contract")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )

    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    marker = "RETURN public.cr_model_resume_ready();"
    if consent.count(down_revision) != 1 or consent.count(marker) != 1:
        raise RuntimeError("Unexpected consent readiness contract")
    consent = consent.replace(down_revision, revision).replace(
        marker,
        """IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid='public.role_requirement_decisions'::regclass
            AND relrowsecurity AND relforcerowsecurity)
            OR NOT has_table_privilege('cr_app','public.role_requirement_decisions','SELECT')
            OR NOT has_table_privilege('cr_app','public.role_requirement_decisions','INSERT')
            OR has_table_privilege('cr_app','public.role_requirement_decisions','UPDATE')
            OR has_table_privilege('cr_app','public.role_requirement_decisions','DELETE')
            OR NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid='public.role_requirement_decisions'::regclass
                AND tgname='personal_data_write_fence' AND tgenabled='O'
                AND tgfoid='public.cr_personal_data_write_guard()'::regprocedure)
            OR NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid='public.role_requirement_decisions'::regclass
                AND tgname='role_requirement_decisions_immutable' AND tgenabled='O'
                AND tgfoid='public.cr_role_requirement_decision_guard()'::regprocedure)
            THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();""",
    )
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})


def downgrade():
    raise RuntimeError("Removing requirement decision history requires a reviewed recovery plan")

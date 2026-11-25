"""Persist manual learning results against their source profile versions."""

import re

from alembic import op
from sqlalchemy import text

revision = "0068_learning_results"
down_revision = "0067_source_library_ownership"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Learning results require the intact previous contract")

    op.execute("""
        CREATE TABLE public.learning_results (
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            role_id uuid NOT NULL,
            topic varchar(32) NOT NULL,
            role_revision integer NOT NULL,
            profile_revision integer NOT NULL,
            checked_at timestamptz NOT NULL,
            incomplete boolean NOT NULL,
            items jsonb NOT NULL,
            PRIMARY KEY (workspace_id,owner_id,role_id,topic),
            CONSTRAINT fk_learning_results_role FOREIGN KEY
                (workspace_id,owner_id,role_id,role_revision)
                REFERENCES public.role_versions(workspace_id,owner_id,role_id,revision),
            CONSTRAINT fk_learning_results_profile FOREIGN KEY
                (workspace_id,owner_id,profile_revision)
                REFERENCES public.profile_versions(workspace_id,owner_id,revision),
            CONSTRAINT ck_learning_results_items CHECK
                (jsonb_typeof(items)='array' AND jsonb_array_length(items)<=8
                    AND octet_length(items::text)<=50000)
        );
        ALTER TABLE public.learning_results ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.learning_results FORCE ROW LEVEL SECURITY;
        CREATE POLICY learning_results_owner ON public.learning_results TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY learning_results_erasure_read ON public.learning_results
            FOR SELECT TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY learning_results_erasure ON public.learning_results
            FOR DELETE TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
                AND public.cr_personal_deletion_authorized());
        GRANT SELECT,INSERT,UPDATE ON public.learning_results TO cr_app;
        GRANT SELECT,DELETE ON public.learning_results TO cr_personal_data_executor;
        REVOKE ALL ON public.learning_results FROM PUBLIC;
        CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.learning_results FOR EACH STATEMENT
            EXECUTE FUNCTION public.cr_personal_data_write_guard();
    """)

    erasure = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    marker = "'interview_preparation_plans','role_requirement_decisions','role_versions'"
    if erasure.count(marker) != 1:
        raise RuntimeError("Unexpected personal erasure ordering contract")
    connection.exec_driver_sql(
        erasure.replace(
            marker,
            "'interview_preparation_plans','role_requirement_decisions','learning_results','role_versions'",
        ),
        execution_options={"no_parameters": True},
    )

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    marker = "'public.users'::regclass,"
    if resume.count(marker) != 6:
        raise RuntimeError("Unexpected readiness manifest relation contract")
    resume = resume.replace(marker, "'public.learning_results'::regclass," + marker)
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
        """IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid='public.learning_results'::regclass
            AND relrowsecurity AND relforcerowsecurity)
            OR NOT EXISTS (SELECT 1 FROM pg_policy
                WHERE polrelid='public.learning_results'::regclass
                  AND polname='learning_results_owner')
            OR NOT has_table_privilege('cr_app','public.learning_results','SELECT')
            OR NOT has_table_privilege('cr_app','public.learning_results','INSERT')
            OR NOT has_table_privilege('cr_app','public.learning_results','UPDATE')
            OR has_table_privilege('cr_app','public.learning_results','DELETE')
            OR NOT EXISTS (SELECT 1 FROM pg_trigger
                WHERE tgrelid='public.learning_results'::regclass
                  AND tgname='personal_data_write_fence' AND tgenabled='O'
                  AND tgfoid='public.cr_personal_data_write_guard()'::regprocedure)
            THEN RETURN false; END IF;
        RETURN public.cr_model_resume_ready();""",
    )
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})


def downgrade():
    raise RuntimeError("Removing learning results requires a reviewed recovery plan")

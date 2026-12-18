"""Store encrypted user model credentials and allow decisions to be cleared."""

import re

from alembic import op
from sqlalchemy import text

revision = "0094_model_credentials"
down_revision = "0093_qiniu_provider"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Model credentials require the 0093 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Model credentials require the intact previous contract")

    op.execute(
        """
        ALTER TABLE public.role_requirement_decisions
            DROP CONSTRAINT ck_requirement_decisions_content;
        ALTER TABLE public.role_requirement_decisions
            ADD CONSTRAINT ck_requirement_decisions_content CHECK (
                status IN ('has_experience','no_experience','unsure','cleared')
                AND length(detail) <= 4000
                AND (status <> 'has_experience' OR btrim(detail) <> '')
            );

        CREATE TABLE public.user_model_credentials (
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            provider text NOT NULL,
            ciphertext text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(workspace_id,owner_id,provider),
            CONSTRAINT fk_user_model_credentials_owner
                FOREIGN KEY(workspace_id,owner_id)
                REFERENCES public.memberships(workspace_id,user_id),
            CONSTRAINT ck_user_model_credentials_provider
                CHECK (provider ~ '^[a-z][a-z0-9_-]{0,31}$'),
            CONSTRAINT ck_user_model_credentials_ciphertext
                CHECK (length(ciphertext) BETWEEN 32 AND 4096)
        );
        ALTER TABLE public.user_model_credentials ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.user_model_credentials FORCE ROW LEVEL SECURITY;
        CREATE POLICY model_credentials_owner ON public.user_model_credentials TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY model_credentials_erasure_read ON public.user_model_credentials
            FOR SELECT TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY model_credentials_erasure ON public.user_model_credentials
            FOR DELETE TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
                AND public.cr_personal_deletion_authorized());
        GRANT SELECT,INSERT,UPDATE,DELETE ON public.user_model_credentials TO cr_app;
        GRANT SELECT,DELETE ON public.user_model_credentials TO cr_personal_data_executor;
        REVOKE ALL ON public.user_model_credentials FROM PUBLIC;
        CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.user_model_credentials FOR EACH STATEMENT
            EXECUTE FUNCTION public.cr_personal_data_write_guard();
        """
    )

    erasure = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    marker = "'saved_resources','user_preferences'"
    if erasure.count(marker) != 1:
        raise RuntimeError("Unexpected personal erasure ordering contract")
    connection.exec_driver_sql(
        erasure.replace(marker, "'saved_resources','user_model_credentials','user_preferences'"),
        execution_options={"no_parameters": True},
    )

    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        consent_ready = consent_ready.replace(down_revision, revision)
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    anchor = "    RETURN public.cr_model_resume_ready();"
    if consent_ready.count(anchor) != 1:
        raise RuntimeError("Unexpected consent readiness return")
    credential_ready = """
    IF NOT EXISTS (SELECT 1 FROM pg_class
        WHERE oid='public.user_model_credentials'::regclass
          AND relrowsecurity AND relforcerowsecurity)
       OR NOT has_table_privilege('cr_app','public.user_model_credentials','SELECT')
       OR NOT has_table_privilege('cr_app','public.user_model_credentials','INSERT')
       OR NOT has_table_privilege('cr_app','public.user_model_credentials','UPDATE')
       OR NOT has_table_privilege('cr_app','public.user_model_credentials','DELETE')
       OR NOT has_table_privilege('cr_personal_data_executor','public.user_model_credentials','SELECT')
       OR NOT has_table_privilege('cr_personal_data_executor','public.user_model_credentials','DELETE')
       OR NOT EXISTS (SELECT 1 FROM pg_policy
           WHERE polrelid='public.user_model_credentials'::regclass
             AND polname='model_credentials_owner'
             AND polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='cr_app')])
       OR NOT EXISTS (SELECT 1 FROM pg_trigger
           WHERE tgrelid='public.user_model_credentials'::regclass
             AND tgname='personal_data_write_fence' AND tgenabled='O'
             AND tgfoid='public.cr_personal_data_write_guard()'::regprocedure)
       OR position('user_model_credentials' IN
           pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)) = 0
    THEN RETURN false; END IF;
"""
    connection.exec_driver_sql(
        consent_ready.replace(anchor, credential_ready + anchor),
        execution_options={"no_parameters": True},
    )

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';",
        resume,
        re.DOTALL,
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Model credentials require an explicit reviewed recovery plan")

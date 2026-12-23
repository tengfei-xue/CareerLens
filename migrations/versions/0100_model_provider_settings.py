"""Owner-scoped BYOK provider settings; secrets remain in the encrypted credential table."""

import re

from alembic import op
from sqlalchemy import text

revision = "0100_model_provider_settings"
down_revision = "0099_preparation_item_labels"
branch_labels = None
depends_on = None


def _advance_model_readiness(connection) -> None:
    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        consent_ready = consent_ready.replace(down_revision, revision)
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(consent_ready, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match.group(1), execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Model provider settings require the 0099 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Model provider settings require the intact previous contract")

    connection.exec_driver_sql(
        """
        CREATE TABLE public.user_model_provider_settings (
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            provider text NOT NULL,
            enabled boolean NOT NULL DEFAULT false,
            base_url text,
            models jsonb NOT NULL DEFAULT '[]'::jsonb,
            active_model text,
            revision integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(workspace_id,owner_id,provider),
            CONSTRAINT fk_model_provider_settings_owner
                FOREIGN KEY(workspace_id,owner_id)
                REFERENCES public.memberships(workspace_id,user_id),
            CONSTRAINT ck_model_provider_settings_provider
                CHECK (provider IN ('platform','deepseek','openai','qwen','zhipu','custom')),
            CONSTRAINT ck_model_provider_settings_base_url
                CHECK (base_url IS NULL OR length(base_url) BETWEEN 1 AND 2048),
            CONSTRAINT ck_model_provider_settings_models
                CHECK (
                    jsonb_typeof(models)='array'
                    AND jsonb_array_length(models)<=100
                    AND NOT jsonb_path_exists(models, '$[*] ? (@.type() != "string")')
                ),
            CONSTRAINT ck_model_provider_settings_active_model
                CHECK (active_model IS NULL OR length(active_model) BETWEEN 1 AND 200),
            CONSTRAINT ck_model_provider_settings_revision
                CHECK (revision BETWEEN 1 AND 1000000000)
        );
        CREATE UNIQUE INDEX uq_model_provider_settings_enabled
            ON public.user_model_provider_settings(workspace_id,owner_id)
            WHERE enabled;
        ALTER TABLE public.user_model_provider_settings ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.user_model_provider_settings FORCE ROW LEVEL SECURITY;
        CREATE POLICY model_provider_settings_owner
            ON public.user_model_provider_settings TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
            WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY model_provider_settings_erasure_read
            ON public.user_model_provider_settings FOR SELECT TO cr_personal_data_executor
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        CREATE POLICY model_provider_settings_erasure
            ON public.user_model_provider_settings FOR DELETE TO cr_personal_data_executor
            USING (
                workspace_id=public.cr_workspace_id()
                AND owner_id=public.cr_actor_id()
                AND public.cr_personal_deletion_authorized()
            );
        GRANT SELECT,INSERT,UPDATE,DELETE ON public.user_model_provider_settings TO cr_app;
        GRANT SELECT,DELETE ON public.user_model_provider_settings TO cr_personal_data_executor;
        REVOKE ALL ON public.user_model_provider_settings FROM PUBLIC;
        CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
            ON public.user_model_provider_settings FOR EACH STATEMENT
            EXECUTE FUNCTION public.cr_personal_data_write_guard();
        """,
        execution_options={"no_parameters": True},
    )

    erasure = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    match = re.search(r"FOREACH tab IN ARRAY ARRAY\[(.*?)\] LOOP", erasure, re.DOTALL)
    if match is None or "user_model_provider_settings" in match.group(1):
        raise RuntimeError("Unexpected personal erasure table list")
    marker = "'saved_resources','user_model_credentials'"
    if erasure.count(marker) != 1:
        raise RuntimeError("Unexpected personal erasure ordering contract")
    connection.exec_driver_sql(
        erasure.replace(
            marker,
            "'saved_resources','user_model_credentials','user_model_provider_settings'",
        ),
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Model provider settings require an explicit reviewed recovery plan")

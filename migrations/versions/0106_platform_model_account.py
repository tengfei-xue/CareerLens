"""Provision the platform default model account for users outside the static registry."""

import re

from alembic import op
from sqlalchemy import text

revision = "0106_platform_model_account"
down_revision = "0105_byok_user_account"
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
        raise RuntimeError("Platform model account requires the 0105 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Platform model account requires the intact previous contract")

    connection.exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION public.cr_ensure_platform_model_account(
            template_workspace_id uuid,
            template_account_id uuid
        )
        RETURNS uuid
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path=pg_catalog,public
        SET row_security=off
        SET lock_timeout='2s'
        SET statement_timeout='5s'
        AS $function$
        DECLARE
            target_workspace uuid := public.cr_workspace_id();
            target_actor uuid := public.cr_actor_id();
            template_provider text;
            template_model text;
            existing_id uuid;
            cloned_id uuid;
            now_value timestamptz := clock_timestamp();
        BEGIN
            IF session_user<>'cr_app' OR target_workspace IS NULL OR target_actor IS NULL
            THEN
                RAISE EXCEPTION 'platform account provisioning denied' USING ERRCODE='42501';
            END IF;

            IF NOT EXISTS (
                SELECT 1
                FROM public.memberships m
                JOIN public.workspaces w ON w.id=m.workspace_id
                WHERE m.workspace_id=target_workspace
                  AND m.user_id=target_actor
                  AND m.status='active'
                  AND w.status='active'
            ) THEN
                RAISE EXCEPTION 'platform account provisioning denied' USING ERRCODE='42501';
            END IF;

            SELECT a.provider,a.model
            INTO template_provider,template_model
            FROM public.model_budget_accounts a
            WHERE a.workspace_id=template_workspace_id
              AND a.id=template_account_id
              AND a.enabled
              AND NOT a.blocked
              AND NOT a.breached
              AND a.provider<>'custom'
              AND a.valid_from<=now_value
              AND a.expires_at>now_value;
            IF template_provider IS NULL THEN
                RETURN NULL;
            END IF;

            PERFORM pg_advisory_xact_lock(
                hashtextextended('platform-account:'||target_workspace::text
                    ||':'||target_actor::text||':'||template_provider||':'||template_model, 0)
            );

            SELECT a.id INTO existing_id
            FROM public.model_budget_accounts a
            WHERE a.workspace_id=target_workspace
              AND a.owner_actor_id=target_actor
              AND a.provider=template_provider
              AND a.model=template_model
              AND a.authorization_version LIKE 'platform-%'
              AND NOT a.blocked
              AND NOT a.breached
            LIMIT 1;
            IF existing_id IS NOT NULL THEN
                RETURN existing_id;
            END IF;

            IF EXISTS (
                SELECT 1
                FROM public.model_budget_accounts a
                WHERE a.workspace_id=target_workspace
                  AND a.owner_actor_id=target_actor
                  AND a.provider=template_provider
                  AND a.model=template_model
                  AND a.authorization_version LIKE 'platform-%'
                  AND (a.blocked OR a.breached)
            ) THEN
                RETURN NULL;
            END IF;

            cloned_id := gen_random_uuid();
            INSERT INTO public.model_budget_accounts(
                workspace_id,id,authorization_version,owner_actor_id,authorized_by,
                authorization_evidence_sha256,provider,model,currency,pricing_version,
                pricing_json,pricing_sha256,enabled,blocked,breached,valid_from,expires_at,
                authorized_at,request_limit,input_token_limit,output_token_limit,
                cost_limit_micro
            )
            SELECT target_workspace,cloned_id,
                'platform-'||cloned_id::text,
                target_actor,target_actor,
                authorization_evidence_sha256,provider,model,currency,pricing_version,
                pricing_json,pricing_sha256,true,false,false,valid_from,expires_at,
                now_value,request_limit,input_token_limit,output_token_limit,cost_limit_micro
            FROM public.model_budget_accounts
            WHERE workspace_id=template_workspace_id
              AND id=template_account_id
            RETURNING id INTO cloned_id;
            IF cloned_id IS NULL THEN
                RETURN NULL;
            END IF;
            RETURN cloned_id;
        END $function$;
        ALTER FUNCTION public.cr_ensure_platform_model_account(uuid,uuid)
            OWNER TO cr_byok_provisioner;
        REVOKE ALL ON FUNCTION public.cr_ensure_platform_model_account(uuid,uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_ensure_platform_model_account(uuid,uuid) TO cr_app;
        """,
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Platform model account requires an explicit reviewed recovery plan")

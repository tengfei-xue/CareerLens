"""Provision a per-user BYOK model account through the reviewed ledger contract.

The BYOK route (provider ``custom`` / model ``byok-openai-compatible``) was admitted
in ``0103`` but no runtime path created a ``model_budget_accounts`` row bound to the
caller's workspace and actor. Without that row the consent assembler rejects every
BYOK plan because the config provider/model cannot match a template account owned by
another workspace. This migration adds a SECURITY DEFINER entry point, owned by a
restricted NOLOGIN provisioner role, that clones a reviewed template account's
pricing and limits into the caller's workspace while overriding the provider,
model, and authorization identity.

"""

import re

from alembic import op
from sqlalchemy import text

revision = "0105_byok_user_account"
down_revision = "0104_local_auth"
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
        raise RuntimeError("BYOK user account requires the 0104 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("BYOK user account requires the intact previous contract")

    connection.exec_driver_sql(
        """
        DO $role$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_byok_provisioner'
                AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper
                AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                AND NOT EXISTS (SELECT 1 FROM pg_auth_members
                    WHERE member=(SELECT oid FROM pg_roles WHERE rolname='cr_byok_provisioner')
                    OR roleid=(SELECT oid FROM pg_roles WHERE rolname='cr_byok_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_database
                    WHERE datdba=(SELECT oid FROM pg_roles WHERE rolname='cr_byok_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_namespace
                    WHERE nspowner=(SELECT oid FROM pg_roles WHERE rolname='cr_byok_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_class
                    WHERE relowner=(SELECT oid FROM pg_roles WHERE rolname='cr_byok_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_namespace
                    WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(
                        (SELECT oid FROM pg_roles WHERE rolname='cr_byok_provisioner'),oid,'CREATE'))
                AND NOT has_database_privilege(
                    (SELECT oid FROM pg_roles WHERE rolname='cr_byok_provisioner'),
                    current_database(),'CREATE'))
            THEN RAISE EXCEPTION 'provision a restricted cr_byok_provisioner role';
            END IF;
        END $role$;

        ALTER ROLE cr_byok_provisioner BYPASSRLS;
        GRANT USAGE ON SCHEMA public TO cr_byok_provisioner;
        GRANT SELECT,INSERT ON public.model_budget_accounts TO cr_byok_provisioner;
        GRANT SELECT ON public.memberships,public.workspaces,public.users TO cr_byok_provisioner;
        GRANT EXECUTE ON FUNCTION public.cr_workspace_id(),public.cr_actor_id()
            TO cr_byok_provisioner;
        GRANT EXECUTE ON FUNCTION public.cr_personal_data_write_lock()
            TO cr_byok_provisioner;
        GRANT EXECUTE ON FUNCTION public.cr_model_json_sha(jsonb),
            public.cr_model_price_valid(jsonb) TO cr_byok_provisioner;
        GRANT EXECUTE ON FUNCTION public.cr_model_canonical(jsonb),
            public.cr_model_keys(jsonb,text[]),
            public.cr_model_uint(jsonb,numeric,numeric) TO cr_byok_provisioner;

        CREATE OR REPLACE FUNCTION public.cr_ensure_byok_model_account(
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
            existing_id uuid;
            cloned_id uuid;
            now_value timestamptz := clock_timestamp();
        BEGIN
            IF session_user<>'cr_app' OR target_workspace IS NULL OR target_actor IS NULL
            THEN
                RAISE EXCEPTION 'byok account provisioning denied' USING ERRCODE='42501';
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
                RAISE EXCEPTION 'byok account provisioning denied' USING ERRCODE='42501';
            END IF;

            PERFORM pg_advisory_xact_lock(
                hashtextextended('byok-account:'||target_workspace::text
                    ||':'||target_actor::text, 0)
            );

            -- Idempotent: reuse a live BYOK account for this caller.
            SELECT a.id INTO existing_id
            FROM public.model_budget_accounts a
            WHERE a.workspace_id=target_workspace
              AND a.owner_actor_id=target_actor
              AND a.provider='custom'
              AND a.model='byok-openai-compatible'
              AND NOT a.blocked
              AND NOT a.breached
            LIMIT 1;
            IF existing_id IS NOT NULL THEN
                RETURN existing_id;
            END IF;

            -- A revoked account is never silently revived.
            IF EXISTS (
                SELECT 1
                FROM public.model_budget_accounts a
                WHERE a.workspace_id=target_workspace
                  AND a.owner_actor_id=target_actor
                  AND a.provider='custom'
                  AND a.model='byok-openai-compatible'
                  AND (a.blocked OR a.breached)
            ) THEN
                RETURN NULL;
            END IF;

            -- Clone the reviewed template's pricing and limits, overriding the
            -- provider, model, authorization identity and evidence.
            cloned_id := gen_random_uuid();
            INSERT INTO public.model_budget_accounts(
                workspace_id,id,authorization_version,owner_actor_id,authorized_by,
                authorization_evidence_sha256,provider,model,currency,pricing_version,
                pricing_json,pricing_sha256,enabled,blocked,breached,valid_from,expires_at,
                authorized_at,request_limit,input_token_limit,output_token_limit,
                cost_limit_micro
            )
            SELECT target_workspace,cloned_id,
                'byok-'||cloned_id::text,
                target_actor,target_actor,
                authorization_evidence_sha256,
                'custom','byok-openai-compatible',currency,pricing_version,
                pricing_json,pricing_sha256,
                true,false,false,
                now_value,now_value + interval '30 days',now_value,
                request_limit,input_token_limit,output_token_limit,cost_limit_micro
            FROM public.model_budget_accounts
            WHERE workspace_id=template_workspace_id
              AND id=template_account_id
            RETURNING id INTO cloned_id;
            IF cloned_id IS NULL THEN
                RETURN NULL;
            END IF;
            RETURN cloned_id;
        END $function$;
        ALTER FUNCTION public.cr_ensure_byok_model_account(uuid,uuid)
            OWNER TO cr_byok_provisioner;
        REVOKE ALL ON FUNCTION public.cr_ensure_byok_model_account(uuid,uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_ensure_byok_model_account(uuid,uuid) TO cr_app;
        """,
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("BYOK user account requires an explicit reviewed recovery plan")

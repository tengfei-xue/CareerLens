"""Version recovery-code digests and keep their HMAC keys outside Redis."""

import re

from alembic import op
from sqlalchemy import text

revision = "0112_local_auth_recovery_keys"
down_revision = "0111_dispatcher_work_discovery"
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
    if current != down_revision:
        raise RuntimeError("Recovery key migration requires the 0111 revision")

    connection.exec_driver_sql(
        """
        ALTER TABLE public.local_auth_credentials
            ADD COLUMN recovery_key_id varchar(64) NOT NULL
                DEFAULT 'legacy-redis-v1',
            ADD CONSTRAINT ck_local_auth_recovery_key_id CHECK (
                recovery_key_id ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'
            );

        CREATE TABLE public.local_auth_recovery_key_usage (
            key_id varchar(64) PRIMARY KEY,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_local_auth_recovery_key_usage_id CHECK (
                key_id ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'
            )
        );
        INSERT INTO public.local_auth_recovery_key_usage(key_id)
            SELECT DISTINCT recovery_key_id FROM public.local_auth_credentials;
        ALTER TABLE public.local_auth_recovery_key_usage ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.local_auth_recovery_key_usage FORCE ROW LEVEL SECURITY;
        CREATE POLICY local_auth_recovery_key_usage_read
            ON public.local_auth_recovery_key_usage FOR SELECT TO cr_app
            USING (true);
        CREATE POLICY local_auth_recovery_key_usage_executor
            ON public.local_auth_recovery_key_usage FOR ALL TO cr_local_auth_executor
            USING (true) WITH CHECK (true);
        GRANT SELECT ON public.local_auth_recovery_key_usage TO cr_app;
        GRANT SELECT,INSERT ON public.local_auth_recovery_key_usage
            TO cr_local_auth_executor;
        REVOKE ALL ON public.local_auth_recovery_key_usage FROM PUBLIC;

        CREATE FUNCTION public.cr_local_auth_register_keyed(
            identity_username text,
            password_digest text,
            recovery_digest text,
            recovery_key text
        )
        RETURNS TABLE(outcome text,user_id uuid,workspace_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
        SET row_security=on SET lock_timeout='2s' SET statement_timeout='3s' AS $function$
        DECLARE account_id uuid; workspace_key uuid;
        BEGIN
            IF session_user<>'cr_app' OR current_user<>'cr_local_auth_executor'
                OR identity_username IS NULL
                OR identity_username !~ '^[a-z][a-z0-9_.-]{2,31}$'
                OR password_digest IS NULL OR password_digest !~
                    '^scrypt\\$16384\\$8\\$1\\$[A-Za-z0-9_-]{22}\\$[0-9a-f]{64}$'
                OR recovery_digest IS NULL OR recovery_digest !~ '^[0-9a-f]{64}$'
                OR recovery_key IS NULL
                OR recovery_key !~ '^[a-z0-9][a-z0-9_.-]{0,63}$'
            THEN RAISE EXCEPTION 'local account registration denied' USING ERRCODE='42501';
            END IF;

            PERFORM pg_advisory_xact_lock(
                hashtextextended('local-auth:'||identity_username,0)
            );
            PERFORM set_config('cr.local_auth_username',identity_username,true);
            IF EXISTS (
                SELECT 1 FROM public.local_auth_credentials
                WHERE username=identity_username
            ) OR EXISTS (
                SELECT 1 FROM public.users
                WHERE issuer='urn:careerlens:local'
                    AND external_subject=identity_username
            ) THEN
                RETURN QUERY SELECT 'exists'::text,NULL::uuid,NULL::uuid;
                RETURN;
            END IF;

            account_id:=gen_random_uuid();
            workspace_key:=gen_random_uuid();
            PERFORM set_config('cr.local_auth_user_id',account_id::text,true);
            PERFORM set_config('cr.local_auth_workspace_id',workspace_key::text,true);
            INSERT INTO public.users(id,issuer,external_subject,status)
                VALUES(account_id,'urn:careerlens:local',identity_username,'active');
            INSERT INTO public.workspaces(id,name,status)
                VALUES(workspace_key,'个人工作区','active');
            INSERT INTO public.memberships(id,workspace_id,user_id,role,status)
                VALUES(gen_random_uuid(),workspace_key,account_id,'owner','active');
            INSERT INTO public.local_auth_credentials(
                user_id,workspace_id,username,password_hash,recovery_code_hash,recovery_key_id
            ) VALUES(
                account_id,workspace_key,identity_username,password_digest,
                recovery_digest,recovery_key
            );
            INSERT INTO public.local_auth_recovery_key_usage(key_id)
                VALUES(recovery_key) ON CONFLICT (key_id) DO NOTHING;
            RETURN QUERY SELECT 'created'::text,account_id,workspace_key;
        END $function$;
        ALTER FUNCTION public.cr_local_auth_register_keyed(text,text,text,text)
            OWNER TO cr_local_auth_executor;
        REVOKE ALL ON FUNCTION public.cr_local_auth_register_keyed(text,text,text,text)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_local_auth_register_keyed(text,text,text,text)
            TO cr_app;
        REVOKE EXECUTE ON FUNCTION public.cr_local_auth_register(text,text,text)
            FROM cr_app;

        CREATE FUNCTION public.cr_local_auth_read_keyed(identity_username text)
        RETURNS TABLE(
            user_id uuid,
            workspace_id uuid,
            password_digest text,
            auth_version integer,
            status text,
            recovery_key_id text
        )
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
        SET row_security=on SET lock_timeout='2s' SET statement_timeout='3s' AS $function$
        DECLARE
            account_id uuid;
            workspace_key uuid;
            digest_value text;
            version_value integer;
            account_status text;
            key_value text;
        BEGIN
            IF session_user<>'cr_app' OR current_user<>'cr_local_auth_executor'
                OR identity_username IS NULL
                OR identity_username !~ '^[a-z][a-z0-9_.-]{2,31}$'
            THEN RAISE EXCEPTION 'local account read denied' USING ERRCODE='42501';
            END IF;

            PERFORM set_config('cr.local_auth_username',identity_username,true);
            SELECT c.user_id,c.workspace_id,c.password_hash,c.auth_version,
                    c.recovery_key_id
                INTO account_id,workspace_key,digest_value,version_value,key_value
                FROM public.local_auth_credentials c
                WHERE c.username=identity_username;
            IF account_id IS NULL THEN
                RETURN;
            END IF;
            PERFORM set_config('cr.local_auth_user_id',account_id::text,true);
            PERFORM set_config('cr.local_auth_workspace_id',workspace_key::text,true);
            SELECT CASE WHEN EXISTS (
                SELECT 1
                FROM public.users u
                JOIN public.memberships m ON m.user_id=u.id
                JOIN public.workspaces w ON w.id=m.workspace_id
                WHERE u.id=account_id AND u.status='active'
                    AND u.issuer='urn:careerlens:local'
                    AND m.workspace_id=workspace_key AND m.status='active'
                    AND w.id=workspace_key AND w.status='active'
            ) THEN 'active' ELSE 'disabled' END INTO account_status;
            RETURN QUERY SELECT account_id,workspace_key,digest_value,version_value,
                account_status,key_value;
        END $function$;
        ALTER FUNCTION public.cr_local_auth_read_keyed(text)
            OWNER TO cr_local_auth_executor;
        REVOKE ALL ON FUNCTION public.cr_local_auth_read_keyed(text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_local_auth_read_keyed(text) TO cr_app;

        CREATE FUNCTION public.cr_local_auth_reset_password_keyed(
            identity_username text,
            recovery_digest text,
            new_password_digest text,
            new_recovery_digest text,
            old_recovery_key text,
            new_recovery_key text
        )
        RETURNS TABLE(outcome text,user_id uuid,workspace_id uuid,auth_version integer)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
        SET row_security=on SET lock_timeout='2s' SET statement_timeout='3s' AS $function$
        DECLARE
            account_id uuid;
            workspace_key uuid;
            stored_recovery text;
            stored_key text;
            stored_version integer;
        BEGIN
            IF session_user<>'cr_app' OR current_user<>'cr_local_auth_executor'
                OR identity_username IS NULL
                OR identity_username !~ '^[a-z][a-z0-9_.-]{2,31}$'
                OR recovery_digest IS NULL OR recovery_digest !~ '^[0-9a-f]{64}$'
                OR new_recovery_digest IS NULL OR new_recovery_digest !~ '^[0-9a-f]{64}$'
                OR old_recovery_key IS NULL
                OR old_recovery_key !~ '^[a-z0-9][a-z0-9_.-]{0,63}$'
                OR new_recovery_key IS NULL
                OR new_recovery_key !~ '^[a-z0-9][a-z0-9_.-]{0,63}$'
                OR new_password_digest IS NULL OR new_password_digest !~
                    '^scrypt\\$16384\\$8\\$1\\$[A-Za-z0-9_-]{22}\\$[0-9a-f]{64}$'
            THEN RAISE EXCEPTION 'local password reset denied' USING ERRCODE='42501';
            END IF;

            PERFORM set_config('cr.local_auth_username',identity_username,true);
            SELECT c.user_id,c.workspace_id,c.recovery_code_hash,c.recovery_key_id,
                    c.auth_version
                INTO account_id,workspace_key,stored_recovery,stored_key,stored_version
                FROM public.local_auth_credentials c
                WHERE c.username=identity_username
                FOR UPDATE;
            IF account_id IS NULL THEN
                RETURN QUERY SELECT
                    'invalid'::text,NULL::uuid,NULL::uuid,NULL::integer;
                RETURN;
            END IF;
            PERFORM set_config('cr.local_auth_user_id',account_id::text,true);
            PERFORM set_config('cr.local_auth_workspace_id',workspace_key::text,true);
            IF stored_recovery IS DISTINCT FROM recovery_digest
                OR stored_key IS DISTINCT FROM old_recovery_key
                OR NOT EXISTS (
                    SELECT 1
                    FROM public.users u
                    JOIN public.memberships m ON m.user_id=u.id
                    JOIN public.workspaces w ON w.id=m.workspace_id
                    WHERE u.id=account_id AND u.status='active'
                        AND u.issuer='urn:careerlens:local'
                        AND m.workspace_id=workspace_key AND m.status='active'
                        AND w.id=workspace_key AND w.status='active'
                )
            THEN
                RETURN QUERY SELECT
                    'invalid'::text,NULL::uuid,NULL::uuid,NULL::integer;
                RETURN;
            END IF;
            UPDATE public.local_auth_credentials
                SET password_hash=new_password_digest,
                    recovery_code_hash=new_recovery_digest,
                    recovery_key_id=new_recovery_key,
                    auth_version=auth_version+1,
                    updated_at=now()
                WHERE user_id=account_id;
            INSERT INTO public.local_auth_recovery_key_usage(key_id)
                VALUES(new_recovery_key) ON CONFLICT (key_id) DO NOTHING;
            RETURN QUERY SELECT
                'updated'::text,account_id,workspace_key,stored_version+1;
        END $function$;
        ALTER FUNCTION public.cr_local_auth_reset_password_keyed(
            text,text,text,text,text,text
        ) OWNER TO cr_local_auth_executor;
        REVOKE ALL ON FUNCTION public.cr_local_auth_reset_password_keyed(
            text,text,text,text,text,text
        ) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_local_auth_reset_password_keyed(
            text,text,text,text,text,text
        ) TO cr_app;
        REVOKE EXECUTE ON FUNCTION public.cr_local_auth_reset_password(
            text,text,text,text
        ) FROM cr_app;
        """,
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Recovery key identifiers cannot be safely downgraded")

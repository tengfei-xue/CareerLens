"""Local username/password credentials, recovery codes, and secure provisioning."""

import re

from alembic import op
from sqlalchemy import text

revision = "0104_local_auth"
down_revision = "0103_byok_model_route"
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
        raise RuntimeError("Local authentication requires the 0103 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Local authentication requires the intact previous contract")

    connection.exec_driver_sql(
        """
        DO $role$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_local_auth_executor'
                AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                AND NOT EXISTS (SELECT 1 FROM pg_auth_members
                    WHERE member=(SELECT oid FROM pg_roles WHERE rolname='cr_local_auth_executor')
                       OR roleid=(SELECT oid FROM pg_roles WHERE rolname='cr_local_auth_executor'))
                AND NOT EXISTS (SELECT 1 FROM pg_database
                    WHERE datdba=(SELECT oid FROM pg_roles WHERE rolname='cr_local_auth_executor'))
                AND NOT EXISTS (SELECT 1 FROM pg_namespace
                    WHERE nspowner=(SELECT oid FROM pg_roles WHERE rolname='cr_local_auth_executor'))
                AND NOT EXISTS (SELECT 1 FROM pg_class
                    WHERE relowner=(SELECT oid FROM pg_roles WHERE rolname='cr_local_auth_executor'))
                AND NOT EXISTS (SELECT 1 FROM pg_namespace
                    WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(
                        (SELECT oid FROM pg_roles WHERE rolname='cr_local_auth_executor'),oid,'CREATE'))
                AND NOT has_database_privilege(
                    (SELECT oid FROM pg_roles WHERE rolname='cr_local_auth_executor'),
                    current_database(),'CREATE'))
            THEN RAISE EXCEPTION 'provision a restricted cr_local_auth_executor role';
            END IF;
        END $role$;

        GRANT USAGE ON SCHEMA public TO cr_local_auth_executor;

        CREATE TABLE public.local_auth_credentials (
            user_id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL,
            username text NOT NULL,
            password_hash text NOT NULL,
            recovery_code_hash varchar(64) NOT NULL,
            auth_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_local_auth_membership
                FOREIGN KEY(workspace_id,user_id)
                REFERENCES public.memberships(workspace_id,user_id),
            CONSTRAINT ck_local_auth_username
                CHECK (
                    username=lower(username)
                    AND username ~ '^[a-z][a-z0-9_.-]{2,31}$'
                ),
            CONSTRAINT ck_local_auth_password_hash
                CHECK (
                    password_hash ~
                    '^scrypt\\$16384\\$8\\$1\\$[A-Za-z0-9_-]{22}\\$[0-9a-f]{64}$'
                ),
            CONSTRAINT ck_local_auth_recovery_hash
                CHECK (recovery_code_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_local_auth_version
                CHECK (auth_version BETWEEN 1 AND 1000000000)
        );
        CREATE UNIQUE INDEX uq_local_auth_username
            ON public.local_auth_credentials(username);
        ALTER TABLE public.local_auth_credentials ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.local_auth_credentials FORCE ROW LEVEL SECURITY;
        CREATE POLICY local_auth_credentials_executor
            ON public.local_auth_credentials TO cr_local_auth_executor
            USING (
                username=nullif(current_setting('cr.local_auth_username',true),'')
            )
            WITH CHECK (
                username=nullif(current_setting('cr.local_auth_username',true),'')
            );
        CREATE POLICY local_auth_credentials_self
            ON public.local_auth_credentials FOR SELECT TO cr_app
            USING (
                workspace_id=public.cr_workspace_id()
                AND user_id=public.cr_actor_id()
            );
        CREATE POLICY local_auth_credentials_erasure
            ON public.local_auth_credentials FOR DELETE TO cr_personal_data_executor
            USING (user_id=public.cr_actor_id());
        GRANT SELECT,INSERT,UPDATE ON public.local_auth_credentials TO cr_local_auth_executor;
        GRANT SELECT(user_id,workspace_id,auth_version)
            ON public.local_auth_credentials TO cr_app;
        GRANT DELETE ON public.local_auth_credentials TO cr_personal_data_executor;
        REVOKE ALL ON public.local_auth_credentials FROM PUBLIC;

        GRANT SELECT(id,issuer,external_subject,status),
            INSERT(id,issuer,external_subject,status)
            ON public.users TO cr_local_auth_executor;
        GRANT SELECT(id,status),INSERT(id,name,status)
            ON public.workspaces TO cr_local_auth_executor;
        GRANT SELECT(id,workspace_id,user_id,role,status),
            INSERT(id,workspace_id,user_id,role,status)
            ON public.memberships TO cr_local_auth_executor;

        CREATE POLICY local_auth_executor_user_read ON public.users
            FOR SELECT TO cr_local_auth_executor USING (
                issuer='urn:careerlens:local'
                AND external_subject=nullif(current_setting('cr.local_auth_username',true),'')
            );
        CREATE POLICY local_auth_executor_user_insert ON public.users
            FOR INSERT TO cr_local_auth_executor WITH CHECK (
                issuer='urn:careerlens:local'
                AND external_subject=nullif(current_setting('cr.local_auth_username',true),'')
                AND status='active'
            );
        CREATE POLICY local_auth_executor_workspace_read ON public.workspaces
            FOR SELECT TO cr_local_auth_executor USING (
                id=nullif(current_setting('cr.local_auth_workspace_id',true),'')::uuid
            );
        CREATE POLICY local_auth_executor_workspace_insert ON public.workspaces
            FOR INSERT TO cr_local_auth_executor WITH CHECK (
                id=nullif(current_setting('cr.local_auth_workspace_id',true),'')::uuid
                AND status='active'
            );
        CREATE POLICY local_auth_executor_membership_read ON public.memberships
            FOR SELECT TO cr_local_auth_executor USING (
                workspace_id=nullif(current_setting('cr.local_auth_workspace_id',true),'')::uuid
                AND user_id=nullif(current_setting('cr.local_auth_user_id',true),'')::uuid
            );
        CREATE POLICY local_auth_executor_membership_insert ON public.memberships
            FOR INSERT TO cr_local_auth_executor WITH CHECK (
                workspace_id=nullif(current_setting('cr.local_auth_workspace_id',true),'')::uuid
                AND user_id=nullif(current_setting('cr.local_auth_user_id',true),'')::uuid
                AND role='owner' AND status='active'
            );

        CREATE FUNCTION public.cr_local_auth_register(
            identity_username text,
            password_digest text,
            recovery_digest text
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
                user_id,workspace_id,username,password_hash,recovery_code_hash
            ) VALUES(
                account_id,workspace_key,identity_username,password_digest,recovery_digest
            );
            RETURN QUERY SELECT 'created'::text,account_id,workspace_key;
        END $function$;
        ALTER FUNCTION public.cr_local_auth_register(text,text,text)
            OWNER TO cr_local_auth_executor;
        REVOKE ALL ON FUNCTION public.cr_local_auth_register(text,text,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_local_auth_register(text,text,text) TO cr_app;

        CREATE FUNCTION public.cr_local_auth_read(identity_username text)
        RETURNS TABLE(
            user_id uuid,
            workspace_id uuid,
            password_digest text,
            auth_version integer,
            status text
        )
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
        SET row_security=on SET lock_timeout='2s' SET statement_timeout='3s' AS $function$
        DECLARE
            account_id uuid;
            workspace_key uuid;
            digest_value text;
            version_value integer;
            account_status text;
        BEGIN
            IF session_user<>'cr_app' OR current_user<>'cr_local_auth_executor'
                OR identity_username IS NULL
                OR identity_username !~ '^[a-z][a-z0-9_.-]{2,31}$'
            THEN RAISE EXCEPTION 'local account read denied' USING ERRCODE='42501';
            END IF;

            PERFORM set_config('cr.local_auth_username',identity_username,true);
            SELECT c.user_id,c.workspace_id,c.password_hash,c.auth_version
                INTO account_id,workspace_key,digest_value,version_value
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
            RETURN QUERY SELECT
                account_id,workspace_key,digest_value,version_value,account_status;
        END $function$;
        ALTER FUNCTION public.cr_local_auth_read(text) OWNER TO cr_local_auth_executor;
        REVOKE ALL ON FUNCTION public.cr_local_auth_read(text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_local_auth_read(text) TO cr_app;

        CREATE FUNCTION public.cr_local_auth_reset_password(
            identity_username text,
            recovery_digest text,
            new_password_digest text,
            new_recovery_digest text
        )
        RETURNS TABLE(outcome text,user_id uuid,workspace_id uuid,auth_version integer)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
        SET row_security=on SET lock_timeout='2s' SET statement_timeout='3s' AS $function$
        DECLARE
            account_id uuid;
            workspace_key uuid;
            stored_recovery text;
            stored_version integer;
        BEGIN
            IF session_user<>'cr_app' OR current_user<>'cr_local_auth_executor'
                OR identity_username IS NULL
                OR identity_username !~ '^[a-z][a-z0-9_.-]{2,31}$'
                OR recovery_digest IS NULL OR recovery_digest !~ '^[0-9a-f]{64}$'
                OR new_recovery_digest IS NULL OR new_recovery_digest !~ '^[0-9a-f]{64}$'
                OR new_password_digest IS NULL OR new_password_digest !~
                    '^scrypt\\$16384\\$8\\$1\\$[A-Za-z0-9_-]{22}\\$[0-9a-f]{64}$'
            THEN RAISE EXCEPTION 'local password reset denied' USING ERRCODE='42501';
            END IF;

            PERFORM set_config('cr.local_auth_username',identity_username,true);
            SELECT c.user_id,c.workspace_id,c.recovery_code_hash,c.auth_version
                INTO account_id,workspace_key,stored_recovery,stored_version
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
            IF stored_recovery IS DISTINCT FROM recovery_digest OR NOT EXISTS (
                SELECT 1
                FROM public.users u
                JOIN public.memberships m ON m.user_id=u.id
                JOIN public.workspaces w ON w.id=m.workspace_id
                WHERE u.id=account_id AND u.status='active'
                    AND u.issuer='urn:careerlens:local'
                    AND m.workspace_id=workspace_key AND m.status='active'
                    AND w.id=workspace_key AND w.status='active'
            ) THEN
                RETURN QUERY SELECT
                    'invalid'::text,NULL::uuid,NULL::uuid,NULL::integer;
                RETURN;
            END IF;
            UPDATE public.local_auth_credentials
                SET password_hash=new_password_digest,
                    recovery_code_hash=new_recovery_digest,
                    auth_version=auth_version+1,
                    updated_at=now()
                WHERE user_id=account_id;
            RETURN QUERY SELECT
                'updated'::text,account_id,workspace_key,stored_version+1;
        END $function$;
        ALTER FUNCTION public.cr_local_auth_reset_password(text,text,text,text)
            OWNER TO cr_local_auth_executor;
        REVOKE ALL ON FUNCTION public.cr_local_auth_reset_password(text,text,text,text)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_local_auth_reset_password(text,text,text,text)
            TO cr_app;

        CREATE FUNCTION public.cr_local_auth_change_password(
            identity_username text,
            expected_user_id uuid,
            expected_version integer,
            new_password_digest text
        )
        RETURNS TABLE(outcome text,auth_version integer)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
        SET row_security=on SET lock_timeout='2s' SET statement_timeout='3s' AS $function$
        DECLARE account_id uuid; stored_version integer;
        BEGIN
            IF session_user<>'cr_app' OR current_user<>'cr_local_auth_executor'
                OR identity_username IS NULL
                OR identity_username !~ '^[a-z][a-z0-9_.-]{2,31}$'
                OR expected_user_id IS NULL
                OR expected_version IS NULL OR expected_version<1
                OR new_password_digest IS NULL OR new_password_digest !~
                    '^scrypt\\$16384\\$8\\$1\\$[A-Za-z0-9_-]{22}\\$[0-9a-f]{64}$'
            THEN RAISE EXCEPTION 'local password change denied' USING ERRCODE='42501';
            END IF;

            PERFORM set_config('cr.local_auth_username',identity_username,true);
            SELECT c.user_id,c.auth_version INTO account_id,stored_version
                FROM public.local_auth_credentials c
                WHERE c.username=identity_username
                FOR UPDATE;
            IF account_id IS NULL OR account_id<>expected_user_id THEN
                RETURN QUERY SELECT 'invalid'::text,NULL::integer;
                RETURN;
            END IF;
            IF stored_version<>expected_version THEN
                RETURN QUERY SELECT 'conflict'::text,NULL::integer;
                RETURN;
            END IF;
            UPDATE public.local_auth_credentials
                SET password_hash=new_password_digest,
                    auth_version=auth_version+1,
                    updated_at=now()
                WHERE user_id=account_id;
            RETURN QUERY SELECT 'updated'::text,stored_version+1;
        END $function$;
        ALTER FUNCTION public.cr_local_auth_change_password(text,uuid,integer,text)
            OWNER TO cr_local_auth_executor;
        REVOKE ALL ON FUNCTION public.cr_local_auth_change_password(text,uuid,integer,text)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_local_auth_change_password(text,uuid,integer,text)
            TO cr_app;
        """,
        execution_options={"no_parameters": True},
    )

    delete_account = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_delete_account()'::regprocedure)")
    )
    anchor = (
        "            UPDATE public.users SET status='deleted' WHERE id=actor AND status='active';"
    )
    if delete_account.count(anchor) != 1:
        raise RuntimeError("Unexpected account deletion function body")
    connection.exec_driver_sql(
        delete_account.replace(
            anchor,
            "            DELETE FROM public.local_auth_credentials WHERE user_id=actor;\n" + anchor,
        ),
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Local authentication requires an explicit reviewed recovery plan")

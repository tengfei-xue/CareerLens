"""Create a private personal workspace after an OIDC subject is verified."""

import re

from alembic import op
from sqlalchemy import text

revision = "0063_oidc_identity_provisioning"
down_revision = "0062_zhipin_discovery_platform"
branch_labels = None
depends_on = None

MANIFEST_PATTERN = re.compile(
    r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", re.DOTALL
)
CONSTRAINT_MANIFEST_SOURCE = (
    "        jsonb_build_array(c.conname,pg_get_constraintdef(c.oid),c.convalidated)\n"
    "        FROM pg_constraint c WHERE c.conrelid IN ("
)


def _replace_once(value, marker, replacement, description):
    if value.count(marker) != 1:
        raise RuntimeError(f"Unexpected {description}")
    return value.replace(marker, replacement)


def _model_resume_manifest(connection):
    definition = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    matches = list(MANIFEST_PATTERN.finditer(definition))
    if len(matches) != 1:
        raise RuntimeError("Unexpected model resume readiness manifest")
    return definition, matches[0]


def _repin_model_resume_manifest(connection):
    definition, manifest = _model_resume_manifest(connection)
    digest = connection.exec_driver_sql(
        "SELECT " + manifest[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        definition[: manifest.start(2)] + digest + definition[manifest.end(2) :],
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    definition, manifest = _model_resume_manifest(connection)
    op.execute(
        """
        CREATE TEMP TABLE _0063_postings_contract (
            platform varchar(24),
            source_url text
        ) ON COMMIT DROP;
        ALTER TABLE _0063_postings_contract
            ADD CONSTRAINT prior_platform CHECK (platform='nowcoder'),
            ADD CONSTRAINT current_platform CHECK (platform IN ('nowcoder','zhipin')),
            ADD CONSTRAINT prior_source_url CHECK
                (source_url ~ '^https://www\\.nowcoder\\.com/jobs/detail/[1-9][0-9]{0,11}$'),
            ADD CONSTRAINT current_source_url CHECK (
                (platform='nowcoder'
                 AND source_url ~ '^https://www\\.nowcoder\\.com/jobs/detail/[1-9][0-9]{0,11}$')
                OR (platform='zhipin'
                 AND source_url ~ '^https://www\\.zhipin\\.com/(job_detail/[A-Za-z0-9~_-]{2,64}\\.html|web/geek/jobs)$')
            );

        CREATE TEMP TABLE _0063_runs_contract (
            platform varchar(24)
        ) ON COMMIT DROP;
        ALTER TABLE _0063_runs_contract
            ADD CONSTRAINT prior_platform CHECK (platform='nowcoder'),
            ADD CONSTRAINT current_platform CHECK (platform IN ('nowcoder','zhipin'));

        CREATE TEMP TABLE _0063_constraint_definitions (
            relation_name text NOT NULL,
            constraint_name text NOT NULL,
            prior_definition text NOT NULL,
            current_definition text NOT NULL,
            relation_oid regclass NOT NULL
        ) ON COMMIT DROP;
        INSERT INTO _0063_constraint_definitions
        VALUES
            (
                'job_postings',
                'ck_job_postings_platform',
                (SELECT pg_get_constraintdef(oid) FROM pg_constraint
                 WHERE conrelid='pg_temp._0063_postings_contract'::regclass
                   AND conname='prior_platform'),
                (SELECT pg_get_constraintdef(oid) FROM pg_constraint
                 WHERE conrelid='pg_temp._0063_postings_contract'::regclass
                   AND conname='current_platform'),
                'public.job_postings'::regclass
            ),
            (
                'job_postings',
                'ck_job_postings_source_url',
                (SELECT pg_get_constraintdef(oid) FROM pg_constraint
                 WHERE conrelid='pg_temp._0063_postings_contract'::regclass
                   AND conname='prior_source_url'),
                (SELECT pg_get_constraintdef(oid) FROM pg_constraint
                 WHERE conrelid='pg_temp._0063_postings_contract'::regclass
                   AND conname='current_source_url'),
                'public.job_postings'::regclass
            ),
            (
                'job_discovery_runs',
                'ck_job_discovery_runs_platform',
                (SELECT pg_get_constraintdef(oid) FROM pg_constraint
                 WHERE conrelid='pg_temp._0063_runs_contract'::regclass
                   AND conname='prior_platform'),
                (SELECT pg_get_constraintdef(oid) FROM pg_constraint
                 WHERE conrelid='pg_temp._0063_runs_contract'::regclass
                   AND conname='current_platform'),
                'public.job_discovery_runs'::regclass
            );
        """
    )
    constraints = (
        connection.execute(
            text(
                """
                SELECT d.prior_definition,d.current_definition,c.oid AS constraint_oid,
                       pg_get_constraintdef(c.oid) AS actual_definition,c.convalidated
                FROM pg_temp._0063_constraint_definitions d
                JOIN pg_constraint c ON c.conrelid=d.relation_oid
                    AND c.conname=d.constraint_name
                ORDER BY d.relation_name,d.constraint_name
                """
            )
        )
        .mappings()
        .all()
    )
    if len(constraints) != 3:
        raise RuntimeError("Expected three job platform constraints")
    if any(
        row["actual_definition"] != row["current_definition"] or not row["convalidated"]
        for row in constraints
    ):
        raise RuntimeError("Unexpected job platform constraint drift")

    op.execute(
        """
        CREATE TEMP TABLE _0063_prior_job_constraints (
            constraint_oid oid PRIMARY KEY,
            constraint_definition text NOT NULL
        ) ON COMMIT DROP;
        INSERT INTO _0063_prior_job_constraints
        SELECT c.oid,d.prior_definition
        FROM pg_temp._0063_constraint_definitions d
        JOIN pg_constraint c ON c.conrelid=d.relation_oid
            AND c.conname=d.constraint_name;
        """
    )
    prior_manifest_source = _replace_once(
        manifest[1],
        CONSTRAINT_MANIFEST_SOURCE,
        "        jsonb_build_array(c.conname,\n"
        "            COALESCE(prior.constraint_definition,pg_get_constraintdef(c.oid)),\n"
        "            c.convalidated)\n"
        "        FROM pg_constraint c\n"
        "        LEFT JOIN pg_temp._0063_prior_job_constraints prior\n"
        "            ON prior.constraint_oid=c.oid\n"
        "        WHERE c.conrelid IN (",
        "constraint manifest source",
    )
    reconstructed_digest = connection.exec_driver_sql(
        "SELECT " + prior_manifest_source, execution_options={"no_parameters": True}
    ).scalar_one()
    if reconstructed_digest != manifest[2]:
        raise RuntimeError("Unrelated model readiness contract drift")

    _repin_model_resume_manifest(connection)
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("OIDC identity provisioning requires the intact previous contract")
    op.execute("""
        DO $role$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_identity_provisioner'
                AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                AND NOT EXISTS (SELECT 1 FROM pg_auth_members
                    WHERE member=(SELECT oid FROM pg_roles WHERE rolname='cr_identity_provisioner')
                       OR roleid=(SELECT oid FROM pg_roles WHERE rolname='cr_identity_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_database
                    WHERE datdba=(SELECT oid FROM pg_roles WHERE rolname='cr_identity_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_namespace
                    WHERE nspowner=(SELECT oid FROM pg_roles WHERE rolname='cr_identity_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_class
                    WHERE relowner=(SELECT oid FROM pg_roles WHERE rolname='cr_identity_provisioner'))
                AND NOT EXISTS (SELECT 1 FROM pg_namespace
                    WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(
                        (SELECT oid FROM pg_roles WHERE rolname='cr_identity_provisioner'),oid,'CREATE'))
                AND NOT has_database_privilege(
                    (SELECT oid FROM pg_roles WHERE rolname='cr_identity_provisioner'),current_database(),'CREATE'))
            THEN RAISE EXCEPTION 'provision a restricted cr_identity_provisioner role';
            END IF;
        END $role$;

        GRANT USAGE ON SCHEMA public TO cr_identity_provisioner;
        GRANT SELECT(id,issuer,external_subject,status), INSERT(id,issuer,external_subject,status)
            ON public.users TO cr_identity_provisioner;
        GRANT SELECT(id,status),INSERT(id,name,status) ON public.workspaces TO cr_identity_provisioner;
        GRANT SELECT(id,workspace_id,user_id,role,status), INSERT(id,workspace_id,user_id,role,status)
            ON public.memberships TO cr_identity_provisioner;

        CREATE POLICY identity_provisioner_user_read ON public.users FOR SELECT
            TO cr_identity_provisioner USING (
                issuer=nullif(current_setting('cr.identity_issuer',true),'')
                AND external_subject=nullif(current_setting('cr.identity_subject',true),'')
            );
        CREATE POLICY identity_provisioner_user_insert ON public.users FOR INSERT
            TO cr_identity_provisioner WITH CHECK (
                issuer=nullif(current_setting('cr.identity_issuer',true),'')
                AND external_subject=nullif(current_setting('cr.identity_subject',true),'')
                AND status='active'
            );
        CREATE POLICY identity_provisioner_workspace_insert ON public.workspaces FOR INSERT
            TO cr_identity_provisioner WITH CHECK (
                id=nullif(current_setting('cr.identity_workspace_id',true),'')::uuid
                AND status='active'
            );
        CREATE POLICY identity_provisioner_workspace_read ON public.workspaces FOR SELECT
            TO cr_identity_provisioner USING (
                id=nullif(current_setting('cr.identity_workspace_id',true),'')::uuid
            );
        CREATE POLICY identity_provisioner_membership_read ON public.memberships FOR SELECT
            TO cr_identity_provisioner USING (
                user_id=nullif(current_setting('cr.identity_user_id',true),'')::uuid
            );
        CREATE POLICY identity_provisioner_membership_insert ON public.memberships FOR INSERT
            TO cr_identity_provisioner WITH CHECK (
                workspace_id=nullif(current_setting('cr.identity_workspace_id',true),'')::uuid
                AND user_id=nullif(current_setting('cr.identity_user_id',true),'')::uuid
                AND role='owner' AND status='active'
            );

        CREATE FUNCTION public.cr_provision_oidc_identity(identity_issuer text,identity_subject text)
        RETURNS TABLE(outcome text,workspace_id uuid,actor_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
        SET row_security=on SET lock_timeout='2s' SET statement_timeout='3s' AS $$
        DECLARE user_key uuid; workspace_key uuid; active_count integer; user_status text;
        BEGIN
            IF session_user<>'cr_app' OR current_user<>'cr_identity_provisioner'
                OR identity_issuer IS NULL OR btrim(identity_issuer)=''
                OR length(identity_issuer)>2048
                OR identity_subject IS NULL OR btrim(identity_subject)=''
                OR length(identity_subject)>255
                OR identity_subject !~ '^[\x21-\x7e]+$'
            THEN RAISE EXCEPTION 'OIDC identity provisioning denied' USING ERRCODE='42501';
            END IF;

            PERFORM pg_advisory_xact_lock(hashtextextended(identity_issuer||chr(31)||identity_subject,0));
            PERFORM set_config('cr.identity_issuer',identity_issuer,true);
            PERFORM set_config('cr.identity_subject',identity_subject,true);
            INSERT INTO public.users(id,issuer,external_subject,status)
                VALUES(gen_random_uuid(),identity_issuer,identity_subject,'active')
                ON CONFLICT (issuer,external_subject) DO NOTHING;
            SELECT id,status INTO user_key,user_status
                FROM public.users WHERE issuer=identity_issuer AND external_subject=
                    nullif(current_setting('cr.identity_subject',true),'');
            IF user_key IS NULL OR user_status<>'active' THEN
                RAISE EXCEPTION 'OIDC identity is disabled' USING ERRCODE='42501';
            END IF;
            PERFORM set_config('cr.identity_user_id',user_key::text,true);
            SELECT count(*) INTO active_count FROM public.memberships
                WHERE user_id=user_key AND status='active';
            IF active_count>1 OR EXISTS (SELECT 1 FROM public.memberships
                WHERE user_id=user_key AND status='revoked') THEN
                RAISE EXCEPTION 'OIDC identity membership requires administrator review'
                    USING ERRCODE='42501';
            END IF;
            IF active_count=1 THEN
                SELECT m.workspace_id INTO workspace_key FROM public.memberships m
                    WHERE m.user_id=user_key AND m.status='active';
                PERFORM set_config('cr.identity_workspace_id',workspace_key::text,true);
                IF NOT EXISTS (SELECT 1 FROM public.workspaces
                    WHERE id=workspace_key AND status='active') THEN
                    RAISE EXCEPTION 'OIDC workspace is disabled' USING ERRCODE='42501';
                END IF;
                RETURN QUERY SELECT 'existing'::text,workspace_key,user_key;
                RETURN;
            END IF;

            workspace_key:=gen_random_uuid();
            PERFORM set_config('cr.identity_workspace_id',workspace_key::text,true);
            INSERT INTO public.workspaces(id,name,status)
                VALUES(workspace_key,'个人工作区','active');
            INSERT INTO public.memberships(id,workspace_id,user_id,role,status)
                VALUES(gen_random_uuid(),workspace_key,user_key,'owner','active');
            RETURN QUERY SELECT 'created'::text,workspace_key,user_key;
        END $$;
        ALTER FUNCTION public.cr_provision_oidc_identity(text,text)
            OWNER TO cr_identity_provisioner;
        REVOKE ALL ON FUNCTION public.cr_provision_oidc_identity(text,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_provision_oidc_identity(text,text) TO cr_app;

        CREATE FUNCTION public.cr_oidc_identity_ready() RETURNS boolean
            LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
            SELECT EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname='cr_identity_provisioner'
                AND NOT r.rolcanlogin AND NOT r.rolinherit AND NOT r.rolsuper AND NOT r.rolbypassrls
                AND NOT r.rolcreatedb AND NOT r.rolcreaterole AND NOT r.rolreplication
                AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                AND has_schema_privilege(r.oid,'public','USAGE')
                AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE oid<>pg_my_temp_schema()
                    AND has_schema_privilege(r.oid,oid,'CREATE'))
                AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
                AND (SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=1
                AND EXISTS (SELECT 1 FROM pg_proc p WHERE p.oid=
                    'public.cr_provision_oidc_identity(text,text)'::regprocedure
                    AND p.proowner=r.oid AND p.prosecdef
                    AND p.proconfig @> ARRAY['search_path=pg_catalog, public, pg_temp','row_security=on',
                        'lock_timeout=2s','statement_timeout=3s']
                    AND has_function_privilege('cr_app',p.oid,'EXECUTE')
                    AND NOT EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl,
                        acldefault('f',p.proowner))) acl
                        WHERE acl.grantee=0 AND acl.privilege_type='EXECUTE'))
                AND has_column_privilege(r.oid,'public.users','id','SELECT')
                AND has_column_privilege(r.oid,'public.users','issuer','SELECT')
                AND has_column_privilege(r.oid,'public.users','external_subject','SELECT')
                AND has_column_privilege(r.oid,'public.users','status','SELECT')
                AND has_column_privilege(r.oid,'public.users','id','INSERT')
                AND has_column_privilege(r.oid,'public.workspaces','id','SELECT')
                AND has_column_privilege(r.oid,'public.workspaces','status','SELECT')
                AND has_column_privilege(r.oid,'public.workspaces','id','INSERT')
                AND has_column_privilege(r.oid,'public.workspaces','name','INSERT')
                AND has_column_privilege(r.oid,'public.workspaces','status','INSERT')
                AND has_column_privilege(r.oid,'public.memberships','user_id','SELECT')
                AND has_column_privilege(r.oid,'public.memberships','workspace_id','SELECT')
                AND has_column_privilege(r.oid,'public.memberships','role','SELECT')
                AND has_column_privilege(r.oid,'public.memberships','status','SELECT')
                AND has_column_privilege(r.oid,'public.memberships','id','INSERT')
                AND has_column_privilege(r.oid,'public.memberships','workspace_id','INSERT')
                AND has_column_privilege(r.oid,'public.memberships','user_id','INSERT')
                AND has_column_privilege(r.oid,'public.memberships','role','INSERT')
                AND has_column_privilege(r.oid,'public.memberships','status','INSERT')
                AND NOT has_table_privilege(r.oid,'public.users','UPDATE')
                AND NOT has_table_privilege(r.oid,'public.workspaces','DELETE')
                AND NOT has_table_privilege(r.oid,'public.memberships','DELETE')
                AND EXISTS (SELECT 1 FROM pg_policy WHERE polrelid='public.users'::regclass
                    AND polname='identity_provisioner_user_read' AND polroles @> ARRAY[r.oid])
                AND EXISTS (SELECT 1 FROM pg_policy WHERE polrelid='public.users'::regclass
                    AND polname='identity_provisioner_user_insert' AND polroles @> ARRAY[r.oid])
                AND EXISTS (SELECT 1 FROM pg_policy WHERE polrelid='public.workspaces'::regclass
                    AND polname='identity_provisioner_workspace_insert' AND polroles @> ARRAY[r.oid])
                AND EXISTS (SELECT 1 FROM pg_policy WHERE polrelid='public.workspaces'::regclass
                    AND polname='identity_provisioner_workspace_read' AND polroles @> ARRAY[r.oid])
                AND EXISTS (SELECT 1 FROM pg_policy WHERE polrelid='public.memberships'::regclass
                    AND polname='identity_provisioner_membership_read' AND polroles @> ARRAY[r.oid])
                AND EXISTS (SELECT 1 FROM pg_policy WHERE polrelid='public.memberships'::regclass
                    AND polname='identity_provisioner_membership_insert' AND polroles @> ARRAY[r.oid]))
            $$;
        REVOKE ALL ON FUNCTION public.cr_oidc_identity_ready() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_oidc_identity_ready() TO cr_app;
    """)

    _repin_model_resume_manifest(connection)
    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    ready_return = "RETURN public.cr_model_resume_ready();"
    gate = """IF public.cr_oidc_identity_ready() IS NOT TRUE THEN RETURN false; END IF;
        RETURN public.cr_model_resume_ready();"""
    consent = _replace_once(consent, ready_return, gate, "consent readiness body")
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("OIDC identity provisioning is not ready")
    consent = _replace_once(consent, down_revision, revision, "consent readiness revision")
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})


def downgrade():
    raise RuntimeError("Removing OIDC identity provisioning requires a reviewed recovery plan")

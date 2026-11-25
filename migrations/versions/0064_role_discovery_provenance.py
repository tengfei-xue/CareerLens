"""Persist provider identity and acquisition timestamps on role snapshots."""

import re

from alembic import op
from sqlalchemy import text

revision = "0064_role_discovery_provenance"
down_revision = "0063_oidc_identity_provisioning"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Role provenance requires the intact previous contract")

    op.execute("""
        ALTER TABLE public.role_versions
            ADD COLUMN discovery_provider varchar(32),
            ADD COLUMN provider_job_id varchar(120),
            ADD COLUMN published_at timestamptz,
            ADD COLUMN fetched_at timestamptz,
            ADD COLUMN availability varchar(32),
            ADD CONSTRAINT ck_role_versions_discovery_provenance CHECK (
                (discovery_provider IS NULL AND provider_job_id IS NULL
                    AND published_at IS NULL AND fetched_at IS NULL AND availability IS NULL)
                OR
                (source_kind = 'platform' AND discovery_provider IS NOT NULL
                    AND discovery_provider ~ '^[a-z][a-z0-9_-]{0,31}$'
                    AND provider_job_id IS NOT NULL
                    AND provider_job_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$'
                    AND source_url IS NOT NULL
                    AND fetched_at IS NOT NULL AND availability IS NOT NULL
                    AND availability = 'listed_at_fetch')
            )
    """)

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected readiness manifest")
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
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    consent = consent.replace(down_revision, revision)
    ready_return = "RETURN public.cr_model_resume_ready();"
    provenance_gate = """IF (SELECT count(*) FROM pg_attribute
            WHERE attrelid='public.role_versions'::regclass
              AND attname=ANY(ARRAY['discovery_provider','provider_job_id','published_at','fetched_at','availability']::name[])
              AND NOT attisdropped) <> 5
           OR NOT EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid='public.role_versions'::regclass
                  AND conname='ck_role_versions_discovery_provenance'
                  AND contype='c' AND convalidated)
        THEN RETURN false; END IF;
        RETURN public.cr_model_resume_ready();"""
    if consent.count(ready_return) != 1:
        raise RuntimeError("Unexpected consent readiness body")
    connection.exec_driver_sql(
        consent.replace(ready_return, provenance_gate),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Removing published role provenance requires a reviewed recovery plan")

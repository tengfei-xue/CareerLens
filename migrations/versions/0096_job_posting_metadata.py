"""Store structured job metadata and canonical salary bands."""

import re

from alembic import op
from sqlalchemy import text

revision = "0096_job_posting_metadata"
down_revision = "0095_gap_persistence"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Job metadata requires the 0095 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Job metadata requires the intact previous contract")

    op.execute(
        """
        ALTER TABLE public.job_postings
            ADD COLUMN IF NOT EXISTS salary_min integer,
            ADD COLUMN IF NOT EXISTS salary_max integer,
            ADD COLUMN IF NOT EXISTS salary_months integer,
            ADD COLUMN IF NOT EXISTS salary_bucket varchar(16),
            ADD COLUMN IF NOT EXISTS experience varchar(16),
            ADD COLUMN IF NOT EXISTS education varchar(16),
            ADD COLUMN IF NOT EXISTS industry varchar(64),
            ADD COLUMN IF NOT EXISTS company_size varchar(32),
            ADD COLUMN IF NOT EXISTS summary varchar(200);
        ALTER TABLE public.job_postings
            ADD CONSTRAINT ck_job_postings_salary_min
                CHECK (salary_min IS NULL OR salary_min BETWEEN 0 AND 10000),
            ADD CONSTRAINT ck_job_postings_salary_max
                CHECK (salary_max IS NULL OR salary_max BETWEEN 0 AND 10000),
            ADD CONSTRAINT ck_job_postings_salary_range
                CHECK (salary_min IS NULL OR salary_max IS NULL OR salary_max >= salary_min),
            ADD CONSTRAINT ck_job_postings_salary_months
                CHECK (salary_months IS NULL OR salary_months BETWEEN 1 AND 36),
            ADD CONSTRAINT ck_job_postings_salary_bucket CHECK (
                salary_bucket IS NULL OR salary_bucket IN (
                    '3K以下','3-5K','5-10K','10-15K','15-20K','20-30K','30-50K','50K以上'
                )
            );
        """
    )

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
    raise RuntimeError("Job metadata requires an explicit reviewed recovery plan")

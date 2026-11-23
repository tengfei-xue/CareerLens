"""Widen job discovery tables to accept the zhipin platform."""

from alembic import op
from sqlalchemy import text

revision = "0062_zhipin_discovery_platform"
down_revision = "0061_learning_dismissal"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_personal_data_ready()")) is not True:
        raise RuntimeError("Zhipin platform migration requires the intact personal-data contract")
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Zhipin platform migration requires the intact model-consent contract")
    op.execute(
        """
        ALTER TABLE job_postings DROP CONSTRAINT ck_job_postings_platform;
        """
    )
    op.execute(
        """
        ALTER TABLE job_postings ADD CONSTRAINT ck_job_postings_platform
            CHECK (platform IN ('nowcoder','zhipin'));
        """
    )
    op.execute(
        """
        ALTER TABLE job_postings DROP CONSTRAINT ck_job_postings_source_url;
        """
    )
    op.execute(
        """
        ALTER TABLE job_postings ADD CONSTRAINT ck_job_postings_source_url CHECK (
            (platform='nowcoder'
             AND source_url ~ '^https://www\\.nowcoder\\.com/jobs/detail/[1-9][0-9]{0,11}$')
            OR (platform='zhipin'
             AND source_url ~ '^https://www\\.zhipin\\.com/(job_detail/[A-Za-z0-9~_-]{2,64}\\.html|web/geek/jobs)$')
        );
        """
    )
    op.execute(
        """
        ALTER TABLE job_discovery_runs DROP CONSTRAINT ck_job_discovery_runs_platform;
        """
    )
    op.execute(
        """
        ALTER TABLE job_discovery_runs ADD CONSTRAINT ck_job_discovery_runs_platform
            CHECK (platform IN ('nowcoder','zhipin'));
        """
    )
    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    previous = "0061_learning_dismissal"
    if consent.count(previous) != 1:
        raise RuntimeError("Unexpected model consent migration revision contract")
    connection.exec_driver_sql(
        consent.replace(previous, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Zhipin discovery data requires an explicit reviewed recovery plan")

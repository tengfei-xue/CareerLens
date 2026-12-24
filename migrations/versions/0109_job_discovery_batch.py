"""Bind visible job recommendations to the discovery run that produced them."""

import re

from alembic import op
from sqlalchemy import text

revision = "0109_job_discovery_batch"
down_revision = "0108_preparation_report_sections"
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
    op.execute(
        """
        ALTER TABLE public.job_postings
            ADD COLUMN IF NOT EXISTS discovery_run_id uuid;
        CREATE INDEX IF NOT EXISTS ix_job_postings_owner_discovery_run
            ON public.job_postings (workspace_id, owner_id, discovery_run_id);
        """
    )
    _advance_model_readiness(op.get_bind())


def downgrade():
    raise RuntimeError("Job discovery batch requires an explicit reviewed recovery plan")

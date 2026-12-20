"""Record where a saved resource originated and allow batch removal."""

import re

from alembic import op
from sqlalchemy import text

revision = "0098_saved_resource_source"
down_revision = "0097_job_dismissals"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Saved resource origin requires the 0097 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Saved resource origin requires the intact previous contract")

    op.execute(
        """
        ALTER TABLE public.saved_resources
            ADD COLUMN IF NOT EXISTS origin varchar(16) NOT NULL DEFAULT 'manual';
        ALTER TABLE public.saved_resources
            ADD CONSTRAINT ck_saved_resources_origin
                CHECK (origin IN ('manual','discover','report'));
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
    raise RuntimeError("Saved resource origin requires an explicit reviewed recovery plan")

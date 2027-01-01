"""Optional, self-reported feedback categories for rejected interview rounds."""

import re

from alembic import op
from sqlalchemy import text

revision = "0119_review_feedback"
down_revision = "0118_role_progress"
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
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Feedback requires the 0118 revision")
    op.execute("""
        ALTER TABLE public.interview_reviews
            ADD COLUMN rejection_reason varchar(24),
            ADD CONSTRAINT ck_interview_reviews_reason CHECK (
                rejection_reason IS NULL OR (outcome='rejected' AND rejection_reason IN
                ('technical','experience','communication','role_fit','hiring_change','other'))
            );
        GRANT UPDATE (rejection_reason) ON public.interview_reviews TO cr_app;
    """)
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Removing interview feedback requires a recovery plan")

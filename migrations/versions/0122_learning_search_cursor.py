"""Keep each role/topic's manual search cursor independent of automatic refreshes."""

import re

from alembic import op
from sqlalchemy import text

revision = "0122_learning_search_cursor"
down_revision = "0121_restore_outbox_erasure"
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
        raise RuntimeError("Learning cursors require the 0121 revision")
    if not connection.scalar(text("SELECT public.cr_model_consent_ready()")):
        raise RuntimeError("Previous model contract is incomplete")
    # GitHub exposes up to 1,000 results per query in batches of 15.
    op.execute("""
        ALTER TABLE public.learning_results
            ADD COLUMN next_search_page integer NOT NULL DEFAULT 1,
            ADD CONSTRAINT ck_learning_results_page CHECK (next_search_page BETWEEN 1 AND 66)
    """)
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Removing saved search cursors requires a recovery plan")

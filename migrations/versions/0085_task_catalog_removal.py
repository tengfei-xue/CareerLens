"""Owner-scoped removal of terminal failed/cancelled tasks from the catalog.

Failed trial tasks had no exit: the catalog listed them forever and the only
close entrypoint accepts reconciling runs. Add a nullable `removed_at` marker
that the catalog filters on; runs, events, budgets and operations stay intact.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0085_task_catalog_removal"
down_revision = "0084_retry_answer_batches"
branch_labels = None
depends_on = None


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Task catalog removal requires the 0084 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Task catalog removal requires the intact previous contract")

    connection.execute(
        text("ALTER TABLE public.research_tasks ADD COLUMN IF NOT EXISTS removed_at timestamptz")
    )
    connection.execute(text("GRANT UPDATE(removed_at) ON public.research_tasks TO cr_app"))

    consent_ready = _function(connection, "public.cr_model_consent_ready()")
    if consent_ready.count(down_revision) == 1:
        connection.exec_driver_sql(
            consent_ready.replace(down_revision, revision),
            execution_options={"no_parameters": True},
        )
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")

    resume = _function(connection, "public.cr_model_resume_ready()")
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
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

    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": revision},
    )
    ready = connection.scalar(text("SELECT public.cr_model_consent_ready()"))
    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": down_revision},
    )
    if ready is not True:
        raise RuntimeError("Task catalog removal readiness did not converge")


def downgrade():
    raise RuntimeError("Reverting the catalog removal marker requires a reviewed plan")

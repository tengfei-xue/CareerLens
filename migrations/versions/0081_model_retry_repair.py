"""Allow a failed v2 model call to be retried on a fresh run.

The 0080 retry entrypoint rejected every real `model_output_rejected` task:
the failed call leaves a FAILED operation and a charged budget behind, and the
operation slot was unique per task instead of per run. This revision moves the
slot to the run, narrows the operation guard to a resultless FAILED operation,
and copies the parent authorization with fresh counters.
"""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0081_model_retry_repair"
down_revision = "0080_model_task_retry"
branch_labels = None
depends_on = None


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Model retry repair requires the 0080 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Model retry repair requires the intact previous contract")
    connection.exec_driver_sql(
        Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"),
        execution_options={"no_parameters": True},
    )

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

    # Readiness compares alembic_version with this revision, but Alembic writes
    # that row after upgrade() returns. Advance it for the check, then restore
    # the old value so Alembic's own UPDATE still matches exactly one row.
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
        raise RuntimeError("Model retry repair readiness did not converge")


def downgrade():
    raise RuntimeError("Reverting the v2 retry repair requires a reviewed plan")

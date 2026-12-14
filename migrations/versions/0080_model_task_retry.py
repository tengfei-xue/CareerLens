"""Authorize an explicit v2 retry with a copied budget and consent.

A confirmed v2 plan can only be consumed once, and `cr_model_confirm_plan`
returns the existing receipt instead of authorizing a new generation. Manual
retry therefore needs one transaction that copies the parent authorization onto
a fresh child run, replays only already-submitted answer batches, and emits the
plan-confirmed event and outbox row the deferred guards require.
"""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0080_model_task_retry"
down_revision = "0079_model_deadline_600"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Model task retry requires the 0079 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Model task retry requires the intact previous contract")
    connection.exec_driver_sql(
        Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"),
        execution_options={"no_parameters": True},
    )

    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        connection.exec_driver_sql(
            consent_ready.replace(down_revision, revision),
            execution_options={"no_parameters": True},
        )
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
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

    # Readiness functions compare alembic_version with this revision, but
    # Alembic only writes that row after upgrade() returns. Advance it for the
    # check, then restore the old value so Alembic's own UPDATE still matches
    # exactly one row. The enclosing transaction rolls everything back if the
    # check fails.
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
        raise RuntimeError("Model task retry readiness did not converge")


def downgrade():
    raise RuntimeError("Removing the v2 retry entrypoint requires a reviewed plan")

"""Reject late writes from a logical request that predates personal erasure."""

import re

from alembic import op
from sqlalchemy import text

revision = "0040_personal_operation_fence"
down_revision = "0039_personal_task_owner_fence"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Operation fence requires the intact previous core contract")
    for function in ("cr_personal_data_write_lock()", "cr_personal_data_lock_owner(uuid)"):
        definition = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:function AS regprocedure))"),
            {"function": "public." + function},
        )
        marker = "cutoff>=transaction_timestamp()"
        if definition.count(marker) != 1:
            raise RuntimeError("Unexpected personal data transaction cutoff contract")
        # The app captures this timestamp from PostgreSQL before the first read
        # or network call, then propagates it through threadpools and checkpoints.
        # Absent/empty settings retain direct-SQL transaction fencing. A future
        # setting cannot bypass an older transaction; malformed values fail shut.
        definition = definition.replace(
            marker,
            "cutoff>=LEAST(transaction_timestamp(), COALESCE("
            "NULLIF(current_setting('cr.personal_data_started_at',true),'')::timestamptz,"
            "transaction_timestamp()))",
        )
        connection.exec_driver_sql(definition, execution_options={"no_parameters": True})
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected resume manifest digest contract")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + expected + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )
    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent revision contract")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Removing logical operation fencing requires a reviewed recovery plan")

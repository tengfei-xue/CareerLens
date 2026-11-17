"""Lock the data owner when a workspace member writes shared legacy tasks."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0039_personal_task_owner_fence"
down_revision = "0038_memory_fence_readiness"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Owner fence upgrade requires the intact previous core contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_personal_data_ready()'::regprocedure)")
    )
    marker = "(SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=1"
    if ready.count(marker) != 1:
        raise RuntimeError("Unexpected personal executor function ownership contract")
    connection.exec_driver_sql(
        ready.replace(marker, marker[:-1] + "3"), execution_options={"no_parameters": True}
    )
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
    raise RuntimeError("Removing task owner fencing requires a reviewed recovery plan")

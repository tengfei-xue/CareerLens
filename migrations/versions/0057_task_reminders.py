"""Persist explicit opt-in to each in-app task reminder."""

import re

from alembic import op
from sqlalchemy import Boolean, Column, text

revision = "0057_task_reminders"
down_revision = "0056_memory_reuse"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Task reminders require the intact current data contract")
    for name in ("remind_questions", "remind_results", "remind_interrupted"):
        op.add_column(
            "user_preferences",
            Column(name, Boolean(), nullable=False, server_default=text("false")),
        )
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.S)
    if match is None:
        raise RuntimeError("Unexpected preferences readiness manifest")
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
        raise RuntimeError("Unexpected model consent migration revision contract")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Task reminder preferences require an explicit reviewed recovery plan")

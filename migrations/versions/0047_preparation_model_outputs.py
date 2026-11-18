"""Publish model-generated preparation actions against reviewed originals."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0047_preparation_model_outputs"
down_revision = "0046_preparation_model_binding"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Preparation binding requires the intact previous contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected preparation binding manifest")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + expected + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )
    ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if ready.count(down_revision) != 1:
        raise RuntimeError("Unexpected preparation binding readiness revision")
    connection.exec_driver_sql(
        ready.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Removing reviewed preparation bindings requires a recovery plan")

"""Allow bounded, immutable follow-up question batches per run."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0049_task_user_question_batches"
down_revision = "0048_preparation_answer_round"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Question batches require the intact previous contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected resume readiness manifest")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + expected + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )
    definition = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    marker = "RETURN public.cr_model_resume_ready();"
    if definition.count(down_revision) != 1 or definition.count(marker) != 1:
        raise RuntimeError("Unexpected question batch readiness contract")
    definition = definition.replace(down_revision, revision)
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})


def downgrade():
    raise RuntimeError("Removing submitted question history requires a reviewed recovery plan")

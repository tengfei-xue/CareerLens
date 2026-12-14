"""Allow the ledger executor to validate sealed preparation answers."""

import re

from alembic import op
from sqlalchemy import text

revision = "0059_ledger_answer_validation"
down_revision = "0058_learning_refresh"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Ledger answer validation requires the intact data contract")
    op.execute("""
        GRANT EXECUTE ON FUNCTION
            public.cr_task_user_question_batch_valid(jsonb,jsonb),
            public.cr_task_user_question_followups(jsonb,jsonb,integer)
        TO cr_model_ledger_executor
    """)
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    manifest = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.S
    )
    if manifest is None:
        raise RuntimeError("Unexpected readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + manifest[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: manifest.start(2)] + digest + resume[manifest.end(2) :],
        execution_options={"no_parameters": True},
    )
    readiness = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if readiness.count(down_revision) != 1:
        raise RuntimeError("Unexpected readiness revision")
    connection.exec_driver_sql(
        readiness.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Ledger answer validation requires an explicit reviewed recovery plan")

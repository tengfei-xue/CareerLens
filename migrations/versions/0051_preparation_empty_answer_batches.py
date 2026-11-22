"""Allow v5 preparation reports when the reviewed focus has no questions."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0051_empty_answer_batches"
down_revision = "0050_preparation_answer_batches"
branch_labels = None
depends_on = None


def replace_function(connection, signature, changes):
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature}
    )
    for old, new, count in changes:
        if definition.count(old) != count:
            raise RuntimeError("Unexpected previous function contract: " + signature)
        definition = definition.replace(old, new)
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Empty answer batches require the intact previous contract")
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
    replace_function(
        connection,
        "public.cr_model_consent_ready()",
        [(down_revision, revision, 1)],
    )


def downgrade():
    raise RuntimeError("Removing zero-question preparation support requires a recovery plan")

"""Allow reviewed React and Spring Boot documents in sealed preparation plans."""

import re

from alembic import op
from sqlalchemy import text

revision = "0060_pinned_learning_sources"
down_revision = "0059_ledger_answer_validation"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Pinned learning sources require the intact data contract")
    source_validator = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_url_json(jsonb)'::regprocedure)")
    )
    marker = "    raw:=value #>> '{}';"
    if source_validator.count(marker) != 1:
        raise RuntimeError("Unexpected source URL validator")
    source_validator = source_validator.replace(
        marker,
        marker
        + """
    IF raw IN (
        'https://raw.githubusercontent.com/react/react/89d7b2b4afda0e557dca094fa571779259e853db/README.md',
        'https://raw.githubusercontent.com/spring-projects/spring-petclinic/500158f732419217507c7656904b8e6aa1bcc0d6/README.md'
    ) THEN RETURN true; END IF;""",
    )
    connection.exec_driver_sql(source_validator, execution_options={"no_parameters": True})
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
    raise RuntimeError("Pinned learning sources require an explicit reviewed recovery plan")

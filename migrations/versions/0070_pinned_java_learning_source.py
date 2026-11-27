"""Allow the reviewed Java learning document in sealed preparation plans."""

import re

from alembic import op
from sqlalchemy import text

revision = "0070_pinned_java_learning_source"
down_revision = "0069_fastapi_markdown_sources"
branch_labels = None
depends_on = None

_JAVA_URL = (
    "https://raw.githubusercontent.com/TheAlgorithms/Java/"
    "15a4a9d36387782eb324416984b6e465d1c3f7cc/README.md"
)


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Pinned Java source requires the intact previous contract")

    validator = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_url_json(jsonb)'::regprocedure)")
    )
    anchor = (
        "        'https://raw.githubusercontent.com/spring-projects/spring-petclinic/"
        "500158f732419217507c7656904b8e6aa1bcc0d6/README.md'\n"
        "    ) THEN RETURN true; END IF;"
    )
    replacement = (
        "        'https://raw.githubusercontent.com/spring-projects/spring-petclinic/"
        "500158f732419217507c7656904b8e6aa1bcc0d6/README.md',\n"
        f"        '{_JAVA_URL}'\n"
        "    ) THEN RETURN true; END IF;"
    )
    if validator.count(anchor) != 1:
        raise RuntimeError("Unexpected pinned source validator")
    connection.exec_driver_sql(
        validator.replace(anchor, replacement), execution_options={"no_parameters": True}
    )

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.S
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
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
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Pinned Java sources require an explicit reviewed recovery plan")

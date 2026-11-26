"""Allow immutable Markdown from FastAPI's official English documentation."""

import re

from alembic import op
from sqlalchemy import text

revision = "0069_fastapi_markdown_sources"
down_revision = "0068_learning_results"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("FastAPI sources require the intact previous contract")

    validator = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_url_json(jsonb)'::regprocedure)")
    )
    old = "IF left(raw,57)<>'https://raw.githubusercontent.com/langchain-ai/langgraph/' THEN RETURN false; END IF;\n    rest:=substr(raw,58);"
    new = r"""IF starts_with(raw,'https://raw.githubusercontent.com/langchain-ai/langgraph/') THEN
        rest:=substr(raw,58);
    ELSIF starts_with(raw,'https://raw.githubusercontent.com/fastapi/fastapi/') THEN
        rest:=substr(raw,length('https://raw.githubusercontent.com/fastapi/fastapi/')+1);
        IF rest !~ '^[0-9a-f]{40}/docs/en/docs/.*\.md$' THEN RETURN false; END IF;
    ELSE
        RETURN false;
    END IF;"""
    if validator.count(old) != 1:
        raise RuntimeError("Unexpected model URL policy")
    connection.exec_driver_sql(
        validator.replace(old, new), execution_options={"no_parameters": True}
    )

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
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
    raise RuntimeError("Removing a published source family requires a reviewed recovery plan")

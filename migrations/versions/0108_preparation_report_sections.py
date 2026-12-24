"""Allow structured overview and interview focus fields in published reports."""

import re

from alembic import op
from sqlalchemy import text


revision = "0108_preparation_report_sections"
down_revision = "0107_platform_model_authorizer"
branch_labels = None
depends_on = None

SIGNATURE = "public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)"


def _advance_model_readiness(connection) -> None:
    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        consent_ready = consent_ready.replace(down_revision, revision)
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(consent_ready, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match.group(1), execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": SIGNATURE},
    )
    old = "'draft_digest','sections','limitations'"
    new = "'draft_digest','sections','overview','focus_points','suggested_actions','limitations'"
    if definition.count(old) != 1:
        raise RuntimeError("Unexpected preparation report publication contract")
    connection.exec_driver_sql(
        definition.replace(old, new), execution_options={"no_parameters": True}
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Structured preparation reports require an explicit recovery plan")

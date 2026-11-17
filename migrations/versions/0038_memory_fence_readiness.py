"""Fail readiness when an installed Memory module loses its write fence."""

import re

from alembic import op
from sqlalchemy import text

revision = "0038_memory_fence_readiness"
down_revision = "0037_personal_data_fence"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Memory readiness upgrade requires the intact previous core contract")
    definition = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_personal_data_ready()'::regprocedure)")
    )
    marker = "AND p.prosecdef AND p.proowner=r.oid))"
    if definition.count(marker) != 1:
        raise RuntimeError("Unexpected personal data readiness contract")
    definition = definition.replace(
        marker,
        marker
        + """
        AND (to_regclass('cr_memory.facts') IS NULL OR EXISTS (
            SELECT 1 FROM pg_trigger t
            WHERE t.tgrelid=to_regclass('cr_memory.facts')
                AND t.tgname='personal_data_write_fence'
                AND t.tgfoid='public.cr_personal_data_write_guard()'::regprocedure
                AND t.tgenabled IN ('O','A') AND t.tgtype=30
                AND NOT t.tgisinternal AND t.tgqual IS NULL AND t.tgnargs=0
        ))
        """,
    )
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})
    # The core manifest remains exact. Optional Memory DDL is checked above,
    # without adding optional relations to the public-table fingerprint.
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
    resume = resume[: match.start(2)] + expected + resume[match.end(2) :]
    connection.exec_driver_sql(resume, execution_options={"no_parameters": True})
    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent revision contract")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Removing Memory readiness checks requires a reviewed recovery plan")

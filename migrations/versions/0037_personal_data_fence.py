"""Serialize owner erasure with application writes, including stale transactions."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0037_personal_data_fence"
down_revision = "0036_audit_upgrade_session"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    # Never snapshot and thereby bless an already weakened security contract.
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Personal data fence requires the intact previous core contract")
    definition = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    # Extend the existing precise manifest rather than replacing its role checks.
    tables = (
        "personal_data_fences",
        "profile_versions",
        "role_versions",
        "interview_preparation_plans",
        "saved_resources",
        "user_preferences",
        "preparation_schedules",
        "research_reports",
        "research_claims",
        "research_citations",
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
    )
    marker = "'public.users'::regclass,"
    if definition.count(marker) != 6:
        raise RuntimeError("Unexpected resume manifest relation contract")
    definition = definition.replace(
        marker, "".join(f"'public.{table}'::regclass," for table in tables) + marker
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", definition, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected resume manifest digest contract")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    definition = definition[: match.start(2)] + expected + definition[match.end(2) :]
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})
    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent revision contract")
    consent = consent.replace(down_revision, revision)
    marker = "RETURN public.cr_model_resume_ready();"
    if consent.count(marker) != 1:
        raise RuntimeError("Unexpected consent readiness contract")
    consent = consent.replace(
        marker,
        "IF public.cr_personal_data_ready() IS NOT TRUE THEN RETURN false; END IF; " + marker,
    )
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})


def downgrade():
    raise RuntimeError("Removing personal data write fencing requires a reviewed recovery plan")

"""Bind deletion authorization receipts to their creating transaction."""

import re

from alembic import op
from sqlalchemy import text

revision = "0042_delete_auth"
down_revision = "0041_personal_deletion_receipts"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Deletion authorization requires the intact previous core contract")
    op.execute(
        "ALTER TABLE public.personal_deletion_receipts ADD COLUMN authorization_xid varchar(32) "
        "NOT NULL DEFAULT pg_current_xact_id()::text"
    )
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';",
        resume,
        re.DOTALL,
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
    raise RuntimeError(
        "Removing personal deletion authorization requires an explicit recovery plan"
    )

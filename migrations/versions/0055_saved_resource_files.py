"""Store reviewed user file attachments with the personal resource row."""

import re

from alembic import op
from sqlalchemy import Column, DateTime, Integer, LargeBinary, String, text

revision = "0055_saved_resource_files"
down_revision = "0054_siliconflow_model"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Saved resource files require the intact current data contract")

    op.add_column("saved_resources", Column("file_name", String(160)))
    op.add_column("saved_resources", Column("file_content_type", String(48)))
    op.add_column("saved_resources", Column("file_size", Integer()))
    op.add_column("saved_resources", Column("file_sha256", String(64)))
    op.add_column("saved_resources", Column("file_bytes", LargeBinary()))
    op.add_column("saved_resources", Column("file_deleted_at", DateTime(timezone=True)))
    op.drop_constraint("ck_saved_resources_content", "saved_resources", type_="check")
    op.create_check_constraint(
        "ck_saved_resources_content",
        "saved_resources",
        "length(note) <= 12000 AND (url IS NOT NULL OR btrim(note) <> '' "
        "OR file_bytes IS NOT NULL OR file_deleted_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_saved_resources_file_state",
        "saved_resources",
        """(
            file_bytes IS NULL AND file_name IS NULL AND file_content_type IS NULL
            AND file_size IS NULL AND file_sha256 IS NULL AND file_deleted_at IS NULL
        ) OR (
            file_bytes IS NOT NULL AND file_name IS NOT NULL
            AND file_content_type IS NOT NULL AND file_size IS NOT NULL AND file_sha256 IS NOT NULL
            AND file_content_type IN ('application/pdf','text/plain','text/markdown')
            AND file_size=octet_length(file_bytes) AND file_size BETWEEN 1 AND 2097152
            AND file_sha256 ~ '^[0-9a-f]{64}$' AND file_deleted_at IS NULL
        ) OR (
            file_bytes IS NULL AND file_name IS NOT NULL
            AND file_content_type IS NOT NULL AND file_size IS NOT NULL AND file_sha256 IS NOT NULL
            AND file_content_type IN ('application/pdf','text/plain','text/markdown')
            AND file_size BETWEEN 1 AND 2097152
            AND file_sha256 ~ '^[0-9a-f]{64}$' AND file_deleted_at IS NOT NULL
        )""",
    )

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.S)
    if match is None:
        raise RuntimeError("Unexpected saved-resource readiness manifest")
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
    previous_head = "0054_siliconflow_model"
    if consent.count(previous_head) != 1:
        raise RuntimeError("Unexpected model consent migration revision contract")
    connection.exec_driver_sql(
        consent.replace(previous_head, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("User file attachments require an explicit reviewed recovery plan")

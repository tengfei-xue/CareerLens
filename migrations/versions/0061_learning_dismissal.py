"""Persist owner-scoped learning recommendation dismissals."""

import re

from alembic import op
from sqlalchemy import text

revision = "0061_learning_dismissal"
down_revision = "0060_pinned_learning_sources"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Learning dismissal requires the intact data contract")
    op.execute("""
        ALTER TABLE user_preferences
        ADD COLUMN learning_dismissed_urls jsonb NOT NULL DEFAULT '[]'::jsonb,
        ADD CONSTRAINT ck_learning_dismissed_urls CHECK (
            jsonb_typeof(learning_dismissed_urls) = 'array'
            AND jsonb_array_length(learning_dismissed_urls) <= 1000
        )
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
    raise RuntimeError("Learning dismissal requires an explicit reviewed recovery plan")

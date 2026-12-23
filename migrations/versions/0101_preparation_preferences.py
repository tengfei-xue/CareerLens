"""Preparation cadence, notification choices, and context privacy switches."""

from alembic import op
from sqlalchemy import text

revision = "0101_preparation_preferences"
down_revision = "0100_model_provider_settings"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Preparation preferences require the 0100 revision")
    connection.exec_driver_sql(
        """
        ALTER TABLE public.user_preferences
            ADD COLUMN feedback_tone varchar(16) NOT NULL DEFAULT 'direct',
            ADD COLUMN daily_minutes integer NOT NULL DEFAULT 30,
            ADD COLUMN preferred_days jsonb NOT NULL DEFAULT '[1,2,3,4,5]'::jsonb,
            ADD COLUMN global_note text,
            ADD COLUMN notify_report_done boolean NOT NULL DEFAULT false,
            ADD COLUMN notify_overdue boolean NOT NULL DEFAULT false,
            ADD COLUMN use_personal_background boolean NOT NULL DEFAULT true,
            ADD COLUMN use_saved_sources boolean NOT NULL DEFAULT true;
        ALTER TABLE public.user_preferences
            ADD CONSTRAINT ck_user_preferences_feedback_tone
                CHECK (feedback_tone IN ('direct','strict','warm')),
            ADD CONSTRAINT ck_user_preferences_daily_minutes
                CHECK (daily_minutes IN (15,30,45,60)),
            ADD CONSTRAINT ck_user_preferences_preferred_days
                CHECK (
                    jsonb_typeof(preferred_days)='array'
                    AND jsonb_array_length(preferred_days) BETWEEN 1 AND 7
                    AND NOT jsonb_path_exists(
                        preferred_days,
                        '$[*] ? (@.type() != "number" || @ < 1 || @ > 7)'
                    )
                ),
            ADD CONSTRAINT ck_user_preferences_global_note
                CHECK (global_note IS NULL OR length(global_note) <= 2000);
        """,
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Preparation preferences require an explicit reviewed recovery plan")

"""Persist opt-in and the latest automatic learning search per owner."""

import re

from alembic import op
from sqlalchemy import text

revision = "0058_learning_refresh"
down_revision = "0057_task_reminders"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Learning refresh requires the intact data contract")
    op.execute("""
        ALTER TABLE user_preferences
            ADD COLUMN learning_auto_enabled boolean NOT NULL DEFAULT false,
            ADD COLUMN learning_notify_new boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT ck_learning_notify_enabled
                CHECK (NOT learning_notify_new OR learning_auto_enabled);
        CREATE TABLE learning_refreshes (
            workspace_id uuid NOT NULL, owner_id uuid NOT NULL,
            next_due_at timestamptz NOT NULL, claim_id uuid, result jsonb,
            failed boolean NOT NULL DEFAULT false, new_count integer NOT NULL DEFAULT 0,
            PRIMARY KEY (workspace_id, owner_id),
            CONSTRAINT fk_learning_refresh_owner FOREIGN KEY (workspace_id, owner_id)
                REFERENCES user_preferences (workspace_id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_learning_refresh_new_count CHECK (new_count BETWEEN 0 AND 8)
        );
        ALTER TABLE learning_refreshes ENABLE ROW LEVEL SECURITY;
        ALTER TABLE learning_refreshes FORCE ROW LEVEL SECURITY;
        CREATE POLICY learning_refresh_owner ON learning_refreshes TO cr_app
            USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
            WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
        GRANT SELECT, INSERT, UPDATE ON learning_refreshes TO cr_app;
    """)
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.S)
    if match is None:
        raise RuntimeError("Unexpected readiness manifest")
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
        raise RuntimeError("Unexpected readiness revision")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Learning refresh requires an explicit reviewed recovery plan")

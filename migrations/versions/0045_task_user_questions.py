"""Owner-scoped task questions, drafts and immutable submitted answers."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0045_task_user_questions"
down_revision = "0044_personal_erasure"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Task questions require the intact previous contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    erasure = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    delete_marker = "DELETE FROM public.research_runs WHERE workspace_id=w AND id=ANY(runs);"
    if erasure.count(delete_marker) != 1:
        raise RuntimeError("Unexpected task answer erasure order")
    connection.exec_driver_sql(
        erasure.replace(
            delete_marker,
            "DELETE FROM public.task_user_questions WHERE workspace_id=w AND owner_id=actor; "
            + delete_marker,
        ),
        execution_options={"no_parameters": True},
    )
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    relation_marker = "'public.users'::regclass,"
    if resume.count(relation_marker) != 6:
        raise RuntimeError("Unexpected task question catalog manifest")
    resume = resume.replace(
        relation_marker, "'public.task_user_questions'::regclass," + relation_marker
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected task question manifest digest")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + expected + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )
    definition = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    marker = "RETURN public.cr_model_resume_ready();"
    if definition.count(down_revision) != 1 or definition.count(marker) != 1:
        raise RuntimeError("Unexpected task question readiness contract")
    definition = definition.replace(down_revision, revision).replace(
        marker,
        """IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid='public.task_user_questions'::regclass
            AND relrowsecurity AND relforcerowsecurity)
            OR NOT has_table_privilege('cr_app','public.task_user_questions','SELECT')
            OR NOT has_table_privilege('cr_app','public.task_user_questions','INSERT')
            OR NOT has_table_privilege('cr_app','public.task_user_questions','UPDATE')
            OR has_table_privilege('cr_app','public.task_user_questions','DELETE')
            OR NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid='public.task_user_questions'::regclass
                AND tgname='task_user_questions_guard' AND tgenabled='O'
                AND tgfoid='public.cr_task_user_questions_guard()'::regprocedure)
            THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();""",
    )
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})


def downgrade():
    raise RuntimeError("Removing personal task answers requires a reviewed recovery plan")

"""Skip resolved background questions in version two preparation drafts."""

import re

from alembic import op
from sqlalchemy import text

revision = "0066_self_report_questions"
down_revision = "0065_role_requirement_decisions"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Self-report questions require the intact previous contract")

    def definition(signature):
        return connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
            {"signature": f"public.{signature}"},
        )

    def install(sql):
        connection.exec_driver_sql(sql, execution_options={"no_parameters": True})

    guard = definition("cr_preparation_answer_snapshot_guard()")
    marker = "IF focus->>'status'='not_mentioned' AND n<8 THEN"
    if guard.count(marker) != 1:
        raise RuntimeError("Unexpected preparation question guard")
    install(
        guard.replace(
            marker,
            """IF focus->>'status'='not_mentioned' AND n<8
       AND (saved->>'schema_version' IS DISTINCT FROM 'interview-preparation-plan-v2'
            OR focus->'skip_background_question' IS DISTINCT FROM 'true'::jsonb
            OR coalesce(focus->>'self_report_status','') NOT IN ('has_experience','no_experience'))
      THEN""",
        )
    )

    report_guard = definition("cr_preparation_item_answer_valid(jsonb,jsonb,jsonb)")
    empty_answer_marker = "RETURN focus->>'status'<>'not_mentioned' AND NOT item ? 'answer_status';"
    if report_guard.count(empty_answer_marker) != 1:
        raise RuntimeError("Unexpected empty-answer report guard")
    install(
        report_guard.replace(
            empty_answer_marker,
            """RETURN (focus->>'status'<>'not_mentioned'
            OR (focus->'skip_background_question' IS NOT DISTINCT FROM 'true'::jsonb
                AND coalesce(focus->>'self_report_status','') IN ('has_experience','no_experience')))
            AND NOT item ? 'answer_status';""",
        )
    )

    resume = definition("cr_model_resume_ready()")
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    install(resume[: match.start(2)] + digest + resume[match.end(2) :])
    consent = definition("cr_model_consent_ready()")
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    install(consent.replace(down_revision, revision))


def downgrade():
    raise RuntimeError("Restoring repeated questions requires a reviewed recovery plan")

"""Allow follow-up self-reports to mark their requirement as answered."""

import re

from alembic import op
from sqlalchemy import text

revision = "0075_self_report_answer_status"
down_revision = "0074_consent_readiness_revision"
branch_labels = None
depends_on = None

NO_BATCHES = """        IF NOT (snapshot ? 'answer_batches') THEN
            RETURN (focus->>'status'<>'not_mentioned'
            OR (focus->'skip_background_question' IS NOT DISTINCT FROM 'true'::jsonb
                AND coalesce(focus->>'self_report_status','') IN ('has_experience','no_experience')))
            AND NOT item ? 'answer_status';
        END IF;"""

NO_BATCHES_REPLACEMENT = """        IF NOT (snapshot ? 'answer_batches') THEN
            IF focus->'skip_background_question' IS NOT DISTINCT FROM 'true'::jsonb
               AND coalesce(focus->>'self_report_status','') IN ('has_experience','no_experience') THEN
                RETURN item->'answer_status' IS NOT DISTINCT FROM focus->'self_report_status';
            END IF;
            RETURN focus->>'status'<>'not_mentioned' AND NOT item ? 'answer_status';
        END IF;"""

FALLBACK = """        IF expected IS NULL
           AND focus->'skip_background_question' IS NOT DISTINCT FROM 'true'::jsonb
           AND coalesce(focus->>'self_report_status','') IN ('has_experience','no_experience') THEN
            expected:=focus->'self_report_status';
        END IF;
"""


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Self-report answer status requires the intact previous contract")

    guard = connection.scalar(
        text(
            "SELECT pg_get_functiondef("
            "'public.cr_preparation_item_answer_valid(jsonb,jsonb,jsonb)'::regprocedure)"
        )
    )
    if guard.count(NO_BATCHES) != 1:
        raise RuntimeError("Unexpected no-batch answer guard")
    guard = guard.replace(NO_BATCHES, NO_BATCHES_REPLACEMENT)

    pattern = re.compile(
        r"(batch:=snapshot->'answer_batches'->0;.*?END LOOP;)(\s*END IF;)", re.DOTALL
    )
    if len(pattern.findall(guard)) != 1:
        raise RuntimeError("Unexpected batch answer guard")
    guard = pattern.sub(lambda match: match.group(1) + "\n" + FALLBACK + match.group(2), guard)
    connection.exec_driver_sql(guard, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected resume readiness manifest")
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
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Removing self-report answer status requires a reviewed recovery plan")

"""Add v5 ordered answer batches without changing historical v4 consent."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0050_preparation_answer_batches"
down_revision = "0049_task_user_question_batches"
branch_labels = None
depends_on = None


def replace_function(connection, signature, changes):
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature}
    )
    for old, new, count in changes:
        if definition.count(old) != count:
            raise RuntimeError("Unexpected previous function contract: " + signature)
        definition = definition.replace(old, new)
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Answer batches require the intact previous contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))

    adapter_v4 = (
        "'deepseek-strict-profile-report-v2','deepseek-strict-preparation-report-v3',"
        "'deepseek-strict-preparation-report-v4'"
    )
    adapter_v5 = adapter_v4 + ",'deepseek-strict-preparation-report-v5'"
    for signature, prefix in [
        ("public.cr_model_config_v3_valid(jsonb)", "value"),
        ("public.cr_model_consent_valid(jsonb)", "p"),
    ]:
        pair_v3 = (
            f"({prefix}->>'payload_version'='preparation-report-payload-v3' AND "
            f"{prefix}->>'adapter_version'='deepseek-strict-preparation-report-v3')"
        )
        pair_v4 = pair_v3.replace("-v3", "-v4")
        pair_v5 = pair_v3.replace("-v3", "-v5")
        replace_function(
            connection,
            signature,
            [
                (adapter_v4, adapter_v5, 1),
                (pair_v4, pair_v4 + " OR " + pair_v5, 1),
            ],
        )

    replace_function(
        connection,
        "public.cr_model_plan_valid(jsonb)",
        [
            (
                "value - 'preparation' - 'answer_round',",
                "value - 'preparation' - 'answer_round' - 'answer_batches',",
                1,
            ),
            (
                "NOT IN ('deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4') AND NOT value ? 'answer_round';",
                "NOT IN ('deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4','deepseek-strict-preparation-report-v5') AND NOT value ? 'answer_round' AND NOT value ? 'answer_batches';",
                1,
            ),
            (
                "prep:=value->'preparation';",
                """IF value ? 'answer_batches' AND (
            value ? 'answer_round'
            OR value->'plan'->'model_consent'->'processing'->>'adapter_version'
                IS DISTINCT FROM 'deepseek-strict-preparation-report-v5'
            OR public.cr_preparation_answer_batches_valid(value->'answer_batches') IS NOT TRUE
        ) THEN RETURN false; END IF;
        prep:=value->'preparation';""",
                1,
            ),
        ],
    )
    replace_function(
        connection,
        "public.cr_model_plan_payload(jsonb)",
        [
            (
                """|| CASE WHEN snapshot ? 'answer_round'
                THEN jsonb_build_object('answer_round',snapshot->'answer_round')
                ELSE '{}'::jsonb END""",
                """|| CASE WHEN snapshot ? 'answer_round'
                THEN jsonb_build_object('answer_round',snapshot->'answer_round')
                ELSE '{}'::jsonb END
            || CASE WHEN snapshot ? 'answer_batches'
                THEN jsonb_build_object('answer_batches',snapshot->'answer_batches')
                ELSE '{}'::jsonb END""",
                1,
            ),
        ],
    )

    constraint = connection.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid='public.tool_operations'::regclass "
            "AND conname='ck_model_operation_identity'"
        )
    )
    old_adapter = "(adapter_version)::text = 'deepseek-strict-preparation-report-v4'::text"
    old_payload = (
        "(operation_config_json ->> 'payload_version'::text) = "
        "'preparation-report-payload-v4'::text"
    )
    if constraint.count(old_adapter) != 1 or constraint.count(old_payload) != 1:
        raise RuntimeError("Unexpected model operation identity contract")
    constraint = constraint.replace(
        old_adapter, "(" + old_adapter + " OR " + old_adapter.replace("-v4", "-v5") + ")"
    )
    constraint = constraint.replace(
        old_payload, "(" + old_payload + " OR " + old_payload.replace("-v4", "-v5") + ")"
    )
    op.execute("ALTER TABLE public.tool_operations DROP CONSTRAINT ck_model_operation_identity")
    op.execute(
        "ALTER TABLE public.tool_operations ADD CONSTRAINT ck_model_operation_identity "
        + constraint
    )
    replace_function(
        connection,
        "public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb)",
        [(adapter_v4, adapter_v5, 1)],
    )
    replace_function(
        connection,
        "public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)",
        [
            (
                "o.adapter_version IN ('deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4')",
                "o.adapter_version IN ('deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4','deepseek-strict-preparation-report-v5')",
                2,
            ),
        ],
    )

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
    replace_function(
        connection,
        "public.cr_model_consent_ready()",
        [(down_revision, revision, 1)],
    )


def downgrade():
    raise RuntimeError("Removing confirmed answer batches requires a reviewed recovery plan")

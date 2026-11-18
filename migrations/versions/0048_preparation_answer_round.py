"""Bind one background answer round before model consent, preserving v3."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0048_preparation_answer_round"
down_revision = "0047_preparation_model_outputs"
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
        raise RuntimeError("Answer rounds require the intact previous contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    adapters = "'deepseek-strict-profile-report-v2','deepseek-strict-preparation-report-v3'"
    expanded = adapters + ",'deepseek-strict-preparation-report-v4'"
    for signature, prefix in [
        ("public.cr_model_config_v3_valid(jsonb)", "value"),
        ("public.cr_model_consent_valid(jsonb)", "p"),
    ]:
        pair = f"({prefix}->>'payload_version'='preparation-report-payload-v3' AND {prefix}->>'adapter_version'='deepseek-strict-preparation-report-v3')"
        replace_function(
            connection,
            signature,
            [
                (adapters, expanded, 1),
                (pair, pair + " OR " + pair.replace("-v3", "-v4"), 1),
            ],
        )
    replace_function(
        connection,
        "public.cr_model_plan_valid(jsonb)",
        [
            ("value - 'preparation',", "value - 'preparation' - 'answer_round',", 1),
            (
                "IS DISTINCT FROM 'deepseek-strict-preparation-report-v3';",
                "NOT IN ('deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4') AND NOT value ? 'answer_round';",
                1,
            ),
            (
                "prep:=value->'preparation';",
                """
        IF value ? 'answer_round' AND (
            value->'plan'->'model_consent'->'processing'->>'adapter_version'
                IS DISTINCT FROM 'deepseek-strict-preparation-report-v4'
            OR public.cr_preparation_answer_round_valid(value->'answer_round') IS NOT TRUE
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
                "ELSE '{}'::jsonb END",
                """ELSE '{}'::jsonb END
            || CASE WHEN snapshot ? 'answer_round'
                THEN jsonb_build_object('answer_round',snapshot->'answer_round')
                ELSE '{}'::jsonb END""",
                1,
            ),
        ],
    )
    constraint = connection.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='public.tool_operations'::regclass AND conname='ck_model_operation_identity'"
        )
    )
    old_adapter = "(adapter_version)::text = 'deepseek-strict-preparation-report-v3'::text"
    old_payload = "(operation_config_json ->> 'payload_version'::text) = 'preparation-report-payload-v3'::text"
    if constraint.count(old_adapter) != 1 or constraint.count(old_payload) != 1:
        raise RuntimeError("Unexpected operation identity contract")
    constraint = constraint.replace(
        old_adapter, "(" + old_adapter + " OR " + old_adapter.replace("-v3", "-v4") + ")"
    )
    constraint = constraint.replace(
        old_payload, "(" + old_payload + " OR " + old_payload.replace("-v3", "-v4") + ")"
    )
    # The config validator independently enforces exact adapter/payload pairing.
    op.execute("ALTER TABLE public.tool_operations DROP CONSTRAINT ck_model_operation_identity")
    op.execute(
        "ALTER TABLE public.tool_operations ADD CONSTRAINT ck_model_operation_identity "
        + constraint
    )
    replace_function(
        connection,
        "public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb)",
        [(adapters, expanded, 1)],
    )
    replace_function(
        connection,
        "public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)",
        [
            (
                "o.adapter_version='deepseek-strict-preparation-report-v3'",
                "o.adapter_version IN ('deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4')",
                2,
            ),
            (
                "public.cr_model_keys(item,ARRAY['requirement_line'",
                "public.cr_model_keys(item - 'answer_status',ARRAY['requirement_line'",
                1,
            ),
            (
                "focus:=saved.snapshot_json->'preparation_focus'->item_n;",
                """focus:=saved.snapshot_json->'preparation_focus'->item_n;
                IF public.cr_preparation_item_answer_valid(
                    r.input_snapshot,focus,item) IS NOT TRUE THEN
                    RAISE EXCEPTION 'model preparation answer invalid' USING ERRCODE='23514';
                END IF;""",
                1,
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
        raise RuntimeError("Unexpected readiness manifest")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + expected + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )
    replace_function(connection, "public.cr_model_consent_ready()", [(down_revision, revision, 1)])


def downgrade():
    raise RuntimeError("Removing confirmed personal answer rounds requires a recovery plan")

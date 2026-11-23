"""Bind SiliconFlow to reviewed preparation contracts and the paid model ledger."""

import re

from alembic import op
from sqlalchemy import text

revision = "0054_siliconflow_model"
down_revision = "0053_job_discovery_safety"
branch_labels = None
depends_on = None

_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"
_ENDPOINT = "siliconflow-chat-completions"
_PREPARATION_ADAPTERS = (
    "'deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4',"
    "'deepseek-strict-preparation-report-v5'"
)


def replace_once(definition, old, new):
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected previous model contract around {old!r}")
    return definition.replace(old, new)


def definition(connection, signature):
    return connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": "public." + signature},
    )


def execute_definition(connection, sql):
    connection.exec_driver_sql(sql, execution_options={"no_parameters": True})


def amend(connection, signature, *changes):
    sql = definition(connection, signature)
    for old, new in changes:
        sql = replace_once(sql, old, new)
    execute_definition(connection, sql)


def pair(provider, model, *, legacy="", siliconflow=""):
    return (
        f"(({provider}='deepseek' AND {model}='deepseek-flash'{legacy}) OR "
        f"({provider}='siliconflow' AND {model}='{_MODEL}'{siliconflow}))"
    )


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("SiliconFlow requires the intact previous model contract")

    for table, constraint, prep_only in (
        ("model_budget_accounts", "ck_model_account_identity", False),
        ("tool_operations", "ck_model_operation_identity", True),
    ):
        sql = connection.scalar(
            text("""
                SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid=CAST(:table AS regclass) AND conname=:constraint
            """),
            {"table": f"public.{table}", "constraint": constraint},
        )
        sql = replace_once(
            sql,
            "(provider)::text = 'deepseek'::text) AND ((model)::text = 'deepseek-flash'::text",
            pair(
                "provider",
                "model",
                siliconflow=(
                    f" AND adapter_version IN ({_PREPARATION_ADAPTERS})" if prep_only else ""
                ),
            ),
        )
        execute_definition(
            connection,
            f"ALTER TABLE public.{table} DROP CONSTRAINT {constraint}, ADD CONSTRAINT {constraint} {sql}",
        )

    amend(
        connection,
        "cr_model_config_v3_valid(jsonb)",
        ("       OR value->>'provider' IS DISTINCT FROM 'deepseek'\n", ""),
        ("       OR value->>'model' IS DISTINCT FROM 'deepseek-flash'\n", ""),
        (
            "OR value->>'thinking' IS DISTINCT FROM 'disabled'",
            "OR "
            + pair(
                "value->>'provider'",
                "value->>'model'",
                legacy=" AND value->>'thinking'='disabled'",
                siliconflow=(
                    " AND value->>'thinking'='medium' "
                    f"AND value->>'adapter_version' IN ({_PREPARATION_ADAPTERS})"
                ),
            )
            + " IS NOT TRUE",
        ),
    )
    amend(
        connection,
        "cr_model_consent_valid(jsonb)",
        ("       OR p->>'provider' IS DISTINCT FROM 'deepseek'\n", ""),
        ("       OR p->>'model' IS DISTINCT FROM 'deepseek-flash'\n", ""),
        (
            "OR p->>'endpoint_id' IS DISTINCT FROM 'deepseek-beta-chat-completions'",
            "OR "
            + pair(
                "p->>'provider'",
                "p->>'model'",
                legacy=" AND p->>'endpoint_id'='deepseek-beta-chat-completions'",
                siliconflow=(
                    f" AND p->>'endpoint_id'='{_ENDPOINT}' "
                    f"AND p->>'adapter_version' IN ({_PREPARATION_ADAPTERS})"
                ),
            )
            + " IS NOT TRUE",
        ),
    )
    amend(
        connection,
        "cr_model_binding_valid(jsonb)",
        (
            """value->>'provider'='deepseek'
        AND value->>'model'='deepseek-flash'
        AND value->>'endpoint'='deepseek-beta-chat-completions'""",
            pair(
                "value->>'provider'",
                "value->>'model'",
                legacy=" AND value->>'endpoint'='deepseek-beta-chat-completions'",
                siliconflow=f" AND value->>'endpoint'='{_ENDPOINT}'",
            ),
        ),
    )
    amend(
        connection,
        "cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb)",
        (
            "payload_size,'deepseek','deepseek-flash',adapter",
            "payload_size,config_value->>'provider',config_value->>'model',adapter",
        ),
    )
    amend(
        connection,
        "cr_model_consent_consistent()",
        (
            "o.provider='deepseek' AND o.model='deepseek-flash'",
            "o.provider=b.config_json->>'provider' AND o.model=b.config_json->>'model'",
        ),
    )
    amend(
        connection,
        "cr_model_ledger_consistent()",
        (
            """o.binding_json->>'endpoint' IS DISTINCT FROM
              'deepseek-beta-chat-completions'""",
            "o.binding_json->>'endpoint' IS DISTINCT FROM (CASE o.provider "
            f"WHEN 'siliconflow' THEN '{_ENDPOINT}' ELSE 'deepseek-beta-chat-completions' END)",
        ),
    )

    resume = definition(connection, "cr_model_resume_ready()")
    match = re.search(r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.S)
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    execute_definition(connection, resume[: match.start(2)] + expected + resume[match.end(2) :])
    amend(connection, "cr_model_consent_ready()", (down_revision, revision))


def downgrade():
    raise RuntimeError("SiliconFlow authorizations require an explicit reviewed recovery plan")

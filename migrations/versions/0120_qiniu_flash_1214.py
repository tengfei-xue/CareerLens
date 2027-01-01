"""Admit the Qiniu 1214 revision alongside 1017 under the same endpoint and adapters."""

import re

from alembic import op
from sqlalchemy import text

revision = "0120_qiniu_flash_1214"
down_revision = "0119_review_feedback"
branch_labels = None
depends_on = None


def _advance_model_readiness(connection) -> None:
    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        consent_ready = consent_ready.replace(down_revision, revision)
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(consent_ready, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match.group(1), execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


_OLD = "deepseek/deepseek-v4.1-flash-1017"
_NEW = "deepseek/deepseek-v4.1-flash-1214"


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Qiniu 1214 requires the 0119 revision")
    if not connection.scalar(text("SELECT public.cr_model_consent_ready()")):
        raise RuntimeError("Previous model contract is incomplete")

    # Change only the model name predicate. Provider, endpoint, authorization,
    # adapter versions and historical account rows retain their original bindings.
    for name, param in (
        ("cr_model_binding_valid", "value"),
        ("cr_model_config_v3_valid", "value"),
        ("cr_model_consent_valid", "p"),
    ):
        signature = f"public.{name}(jsonb)"
        definition = connection.scalar(
            text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)")
        )
        anchor = f"{param}->>'provider'='qiniu' AND {param}->>'model'='{_OLD}'"
        if definition.count(anchor) != 1:
            raise RuntimeError(f"Unexpected {name} definition")
        expanded = f"{param}->>'provider'='qiniu' AND {param}->>'model' IN ('{_OLD}','{_NEW}')"
        connection.exec_driver_sql(
            definition.replace(anchor, expanded), execution_options={"no_parameters": True}
        )

    for table, name in (
        ("model_budget_accounts", "ck_model_account_identity"),
        ("tool_operations", "ck_model_operation_identity"),
    ):
        definition = connection.scalar(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid=to_regclass(:table) AND conname=:name"
            ),
            {"table": f"public.{table}", "name": name},
        )
        anchor = f"((model)::text = '{_OLD}'::text)"
        if not definition or definition.count(anchor) != 1:
            raise RuntimeError(f"Unexpected {name} definition")
        expanded = f"({anchor} OR ((model)::text = '{_NEW}'::text))"
        connection.exec_driver_sql(f"ALTER TABLE public.{table} DROP CONSTRAINT {name}")
        connection.exec_driver_sql(
            f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {definition.replace(anchor, expanded)}",
            execution_options={"no_parameters": True},
        )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Retiring Qiniu 1214 requires preserving ledger history")

"""Admit the reviewed BYOK transport through the paid-model ledger contract."""

import re

from alembic import op
from sqlalchemy import text

revision = "0103_byok_model_route"
down_revision = "0102_account_settings"
branch_labels = None
depends_on = None

_QINIU = {
    "provider": "qiniu",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "endpoint": "qiniu-openai-chat-completions",
    "thinking": "disabled",
}
_BYOK = {
    "provider": "custom",
    "model": "byok-openai-compatible",
    "endpoint": "byok-openai-compatible-chat-completions",
    "thinking": "disabled",
}
_ADAPTERS = (
    "'deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4',"
    "'deepseek-strict-preparation-report-v5'"
)
_ADAPTER_ARRAY = (
    "((adapter_version)::text = ANY (ARRAY["
    "('deepseek-strict-preparation-report-v3'::character varying)::text, "
    "('deepseek-strict-preparation-report-v4'::character varying)::text, "
    "('deepseek-strict-preparation-report-v5'::character varying)::text]))"
)
_EXECUTOR = "cr_model_ledger_executor"
# 0100-0102 do not change the model-ledger contract, so this readiness marker
# still names the last revision that did.
_PREVIOUS_LEDGER_REVISION = "0099_preparation_item_labels"


def _pair(prefix: str, route: dict[str, str]) -> str:
    return f"{prefix}->>'provider'='{route['provider']}' AND {prefix}->>'model'='{route['model']}'"


def _binding(route: dict[str, str]) -> str:
    return f"({_pair('value', route)} AND value->>'endpoint'='{route['endpoint']}')"


def _config(route: dict[str, str]) -> str:
    return (
        f"({_pair('value', route)} AND value->>'thinking'='{route['thinking']}'"
        f" AND value->>'adapter_version' IN ({_ADAPTERS}))"
    )


def _consent(route: dict[str, str]) -> str:
    return (
        f"({_pair('p', route)} AND p->>'endpoint_id'='{route['endpoint']}'"
        f" AND p->>'adapter_version' IN ({_ADAPTERS}))"
    )


def _account(route: dict[str, str]) -> str:
    return (
        f"(((provider)::text = '{route['provider']}'::text) AND "
        f"((model)::text = '{route['model']}'::text))"
    )


def _operation(route: dict[str, str]) -> str:
    return (
        f"(((provider)::text = '{route['provider']}'::text) AND "
        f"((model)::text = '{route['model']}'::text) AND {_ADAPTER_ARRAY})"
    )


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def _rebuild_function(
    connection, signature: str, anchor: str, addition: str, label: str
) -> None:
    definition = _function(connection, signature)
    if definition.count(anchor) != 1:
        raise RuntimeError(f"Unexpected {label} definition")
    connection.exec_driver_sql(
        definition.replace(anchor, anchor + addition),
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        f"ALTER FUNCTION {signature} OWNER TO {_EXECUTOR}",
        execution_options={"no_parameters": True},
    )


def _widen_constraint(
    connection, table: str, name: str, anchor: str, addition: str
) -> None:
    definition = connection.scalar(
        text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname=:name"),
        {"name": name},
    )
    if definition is None or definition.count(anchor) != 1:
        raise RuntimeError(f"Unexpected {name} definition")
    connection.exec_driver_sql(
        f"ALTER TABLE public.{table} DROP CONSTRAINT {name}",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {definition.replace(anchor, anchor + addition)}",
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("BYOK model route requires the 0102 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("BYOK model route requires the intact previous contract")

    _rebuild_function(
        connection,
        "public.cr_model_binding_valid(jsonb)",
        " OR " + _binding(_QINIU),
        " OR " + _binding(_BYOK),
        "binding identity",
    )
    _rebuild_function(
        connection,
        "public.cr_model_config_v3_valid(jsonb)",
        " OR " + _config(_QINIU),
        " OR " + _config(_BYOK),
        "config identity",
    )
    _rebuild_function(
        connection,
        "public.cr_model_consent_valid(jsonb)",
        " OR " + _consent(_QINIU),
        " OR " + _consent(_BYOK),
        "consent identity",
    )
    _rebuild_function(
        connection,
        "public.cr_model_ledger_consistent()",
        f" WHEN '{_QINIU['provider']}' THEN '{_QINIU['endpoint']}'",
        f" WHEN '{_BYOK['provider']}' THEN '{_BYOK['endpoint']}'",
        "ledger endpoint",
    )
    _widen_constraint(
        connection,
        "model_budget_accounts",
        "ck_model_account_identity",
        " OR " + _account(_QINIU),
        " OR " + _account(_BYOK),
    )
    _widen_constraint(
        connection,
        "tool_operations",
        "ck_model_operation_identity",
        " OR " + _operation(_QINIU),
        " OR " + _operation(_BYOK),
    )

    consent_ready = _function(connection, "public.cr_model_consent_ready()")
    if consent_ready.count(_PREVIOUS_LEDGER_REVISION) == 1:
        connection.exec_driver_sql(
            consent_ready.replace(_PREVIOUS_LEDGER_REVISION, revision),
            execution_options={"no_parameters": True},
        )
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")

    resume = _function(connection, "public.cr_model_resume_ready()")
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


def downgrade():
    raise RuntimeError("BYOK model route requires an explicit reviewed recovery plan")

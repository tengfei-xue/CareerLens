"""Allow the Qiniu (OpenAI-compatible) DeepSeek route in the paid model ledger.

The application reads provider routes from ``cr_core.research.model_providers``;
the ledger keeps its own reviewed allowlist so a database row can never claim
an unreviewed upstream. This revision appends the Qiniu route after the existing
Zhipu alternative in every identity function and CHECK constraint. Historical
rows stay auditable under their original provider. The SQL fragments are built
from ``_ROUTE`` so a later provider revision only changes that literal.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0093_qiniu_provider"
down_revision = "0092_dimension_free_embeddings"
branch_labels = None
depends_on = None

# Frozen copy of the reviewed route; migrations never import live application config.
_ROUTE = {
    "provider": "qiniu",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "endpoint": "qiniu-openai-chat-completions",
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


def _pair(prefix: str, route: dict[str, str]) -> str:
    return f"{prefix}->>'provider'='{route['provider']}' AND {prefix}->>'model'='{route['model']}'"


_ZHIPU = {
    "provider": "zhipu",
    "model": "glm-5.3-flash",
    "endpoint": "zhipu-paas-chat-completions",
    "thinking": "medium",
}


def _binding(route):
    return f"({_pair('value', route)} AND value->>'endpoint'='{route['endpoint']}')"


def _config(route):
    return (
        f"({_pair('value', route)} AND value->>'thinking'='{route['thinking']}'"
        f" AND value->>'adapter_version' IN ({_ADAPTERS}))"
    )


def _consent(route):
    return (
        f"({_pair('p', route)} AND p->>'endpoint_id'='{route['endpoint']}'"
        f" AND p->>'adapter_version' IN ({_ADAPTERS}))"
    )


def _account(route):
    return (
        f"(((provider)::text = '{route['provider']}'::text) AND "
        f"((model)::text = '{route['model']}'::text))"
    )


def _operation(route):
    return (
        f"(((provider)::text = '{route['provider']}'::text) AND "
        f"((model)::text = '{route['model']}'::text) AND {_ADAPTER_ARRAY})"
    )


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def _append_after(definition: str, anchor: str, addition: str, label: str) -> str:
    if definition.count(anchor) != 1:
        raise RuntimeError(f"Unexpected {label} definition")
    return definition.replace(anchor, anchor + addition)


def _rebuild_function(connection, signature: str, anchor: str, addition: str, label: str) -> None:
    body = _append_after(_function(connection, signature), anchor, addition, label)
    connection.exec_driver_sql(body, execution_options={"no_parameters": True})
    connection.exec_driver_sql(
        f"ALTER FUNCTION {signature} OWNER TO {_EXECUTOR}",
        execution_options={"no_parameters": True},
    )


def _widen_constraint(connection, table: str, name: str, anchor: str, addition: str) -> None:
    definition = connection.scalar(
        text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname=:n"), {"n": name}
    )
    if definition is None:
        raise RuntimeError(f"Missing {name}")
    widened = _append_after(definition, anchor, addition, name)
    connection.exec_driver_sql(
        f"ALTER TABLE public.{table} DROP CONSTRAINT {name}",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {widened}",
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Qiniu provider requires the 0092 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Qiniu provider requires the intact previous contract")

    _rebuild_function(
        connection,
        "public.cr_model_binding_valid(jsonb)",
        " OR " + _binding(_ZHIPU),
        " OR " + _binding(_ROUTE),
        "binding identity",
    )
    _rebuild_function(
        connection,
        "public.cr_model_config_v3_valid(jsonb)",
        " OR " + _config(_ZHIPU),
        " OR " + _config(_ROUTE),
        "config identity",
    )
    _rebuild_function(
        connection,
        "public.cr_model_consent_valid(jsonb)",
        " OR " + _consent(_ZHIPU),
        " OR " + _consent(_ROUTE),
        "consent identity",
    )
    _rebuild_function(
        connection,
        "public.cr_model_ledger_consistent()",
        f" WHEN '{_ZHIPU['provider']}' THEN '{_ZHIPU['endpoint']}'",
        f" WHEN '{_ROUTE['provider']}' THEN '{_ROUTE['endpoint']}'",
        "ledger endpoint",
    )
    _widen_constraint(
        connection,
        "model_budget_accounts",
        "ck_model_account_identity",
        " OR " + _account(_ZHIPU),
        " OR " + _account(_ROUTE),
    )
    _widen_constraint(
        connection,
        "tool_operations",
        "ck_model_operation_identity",
        " OR " + _operation(_ZHIPU),
        " OR " + _operation(_ROUTE),
    )

    consent_ready = _function(connection, "public.cr_model_consent_ready()")
    if consent_ready.count(down_revision) == 1:
        connection.exec_driver_sql(
            consent_ready.replace(down_revision, revision),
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
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Qiniu provider requires an explicit reviewed recovery plan")

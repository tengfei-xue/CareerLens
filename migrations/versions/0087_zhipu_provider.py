"""Route paid report generation to the Zhipu GLM provider.

The routing table, transport endpoint and consent contract named SiliconFlow
explicitly, so a different upstream could not be authorized at all. Accept
`zhipu` / `glm-5.3-flash` alongside the existing rows: historical accounts and
operations stay auditable under their original provider, while the application
only authorizes new calls against Zhipu.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0087_zhipu_provider"
down_revision = "0086_saved_candidate_sources"
branch_labels = None
depends_on = None

_ZHIPU_BINDING = (
    " OR (value->>'provider'='zhipu' AND value->>'model'='glm-5.3-flash'"
    " AND value->>'endpoint'='zhipu-paas-chat-completions')"
)
_ZHIPU_CONFIG = (
    " OR (value->>'provider'='zhipu' AND value->>'model'='glm-5.3-flash'"
    " AND value->>'thinking'='medium' AND value->>'adapter_version' IN ("
    "'deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4',"
    "'deepseek-strict-preparation-report-v5'))"
)
_ZHIPU_CONSENT = (
    " OR (p->>'provider'='zhipu' AND p->>'model'='glm-5.3-flash'"
    " AND p->>'endpoint_id'='zhipu-paas-chat-completions'"
    " AND p->>'adapter_version' IN ('deepseek-strict-preparation-report-v3',"
    "'deepseek-strict-preparation-report-v4','deepseek-strict-preparation-report-v5'))"
)


_ADAPTER_ARRAY = (
    "((adapter_version)::text = ANY ((ARRAY['deepseek-strict-preparation-report-v3'::character varying,"
    " 'deepseek-strict-preparation-report-v4'::character varying,"
    " 'deepseek-strict-preparation-report-v5'::character varying])::text[]))"
)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition")
    return definition.replace(old, new)


def _rebuild(connection, signature: str, old: str, new: str, label: str, owner: str) -> None:
    body = _replace_once(_function(connection, signature), old, new, label)
    connection.exec_driver_sql(body, execution_options={"no_parameters": True})
    connection.exec_driver_sql(
        f"ALTER FUNCTION {signature} OWNER TO {owner}",
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Zhipu provider requires the 0086 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Zhipu provider requires the intact previous contract")

    binding_anchor = (
        "value->>'endpoint'='siliconflow-chat-completions'))"
    )
    _rebuild(
        connection,
        "public.cr_model_binding_valid(jsonb)",
        binding_anchor,
        "value->>'endpoint'='siliconflow-chat-completions')" + _ZHIPU_BINDING + ")",
        "binding identity",
        "cr_model_ledger_executor",
    )

    config_anchor = (
        "OR (value->>'provider'='siliconflow' AND value->>'model'='deepseek-ai/DeepSeek-V4.1-Flash'"
        " AND value->>'thinking'='medium' AND value->>'adapter_version' IN ("
        "'deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4',"
        "'deepseek-strict-preparation-report-v5')))"
    )
    _rebuild(
        connection,
        "public.cr_model_config_v3_valid(jsonb)",
        config_anchor,
        config_anchor[:-1] + _ZHIPU_CONFIG + ")",
        "config identity",
        "cr_model_ledger_executor",
    )

    consent_anchor = (
        "OR (p->>'provider'='siliconflow' AND p->>'model'='deepseek-ai/DeepSeek-V4.1-Flash'"
        " AND p->>'endpoint_id'='siliconflow-chat-completions' AND p->>'adapter_version' IN ("
        "'deepseek-strict-preparation-report-v3','deepseek-strict-preparation-report-v4',"
        "'deepseek-strict-preparation-report-v5')))"
    )
    _rebuild(
        connection,
        "public.cr_model_consent_valid(jsonb)",
        consent_anchor,
        consent_anchor[:-1] + _ZHIPU_CONSENT + ")",
        "consent identity",
        "cr_model_ledger_executor",
    )

    ledger_anchor = (
        "(CASE o.provider WHEN 'siliconflow' THEN 'siliconflow-chat-completions'"
        " ELSE 'deepseek-beta-chat-completions' END)"
    )
    _rebuild(
        connection,
        "public.cr_model_ledger_consistent()",
        ledger_anchor,
        "(CASE o.provider WHEN 'siliconflow' THEN 'siliconflow-chat-completions'"
        " WHEN 'zhipu' THEN 'zhipu-paas-chat-completions'"
        " ELSE 'deepseek-beta-chat-completions' END)",
        "ledger endpoint",
        "cr_model_ledger_executor",
    )

    for table, name, anchor, addition in (
        (
            "model_budget_accounts",
            "ck_model_account_identity",
            "((provider)::text = 'siliconflow'::text) AND "
            "((model)::text = 'deepseek-ai/DeepSeek-V4.1-Flash'::text))",
            " OR (((provider)::text = 'zhipu'::text) AND ((model)::text = 'glm-5.3-flash'::text))",
        ),
        (
            "tool_operations",
            "ck_model_operation_identity",
            "(((provider)::text = 'siliconflow'::text) AND "
            "((model)::text = 'deepseek-ai/DeepSeek-V4.1-Flash'::text) AND "
            + _ADAPTER_ARRAY
            + ")",
            " OR (((provider)::text = 'zhipu'::text) AND "
            "((model)::text = 'glm-5.3-flash'::text) AND "
            + _ADAPTER_ARRAY
            + ")",
        ),
    ):
        definition = connection.scalar(
            text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname=:n"),
            {"n": name},
        )
        if definition is None:
            raise RuntimeError(f"Missing {name}")
        if definition.count(anchor) != 1:
            raise RuntimeError(f"Unexpected {name} definition")
        widened = definition.replace(anchor, anchor + addition)
        connection.exec_driver_sql(
            f"ALTER TABLE public.{table} DROP CONSTRAINT {name}",
            execution_options={"no_parameters": True},
        )
        connection.exec_driver_sql(
            f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {widened}",
            execution_options={"no_parameters": True},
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
    raise RuntimeError("Zhipu provider requires an explicit reviewed recovery plan")

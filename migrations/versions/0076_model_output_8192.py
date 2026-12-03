"""Raise the model output ceiling to 8192 tokens and the call deadline to 300s.

A real SiliconFlow preparation call with thinking enabled and ten evidence
references produced 4419 completion tokens. The old 4096 ceiling truncated the
report (`finish_reason=length`), so JSON decoding failed and the run stalled in
`model_result_unknown`. A probe with 8192 tokens finished in 55 seconds with
`finish_reason=stop`, so both the durable constraint and the JSONB validators
have to move together. The readiness manifest is re-sealed afterwards.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0076_model_output_8192"
down_revision = "0075_self_report_answer_status"
branch_labels = None
depends_on = None

OLD_ATTEMPT = "(network_deadline <= (started_at + '00:03:00'::interval))"
NEW_ATTEMPT = "(network_deadline <= (started_at + '00:05:00'::interval))"
OLD_ATTEMPT_ALT = "network_deadline<=started_at+interval '180 seconds'"
NEW_ATTEMPT_ALT = "network_deadline<=started_at+interval '300 seconds'"


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition (marker count={definition.count(old)})")
    return definition.replace(old, new)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Model output widening requires the 0075 revision")
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Model output widening requires the intact previous contract")

    attempt = connection.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid='public.tool_attempts'::regclass AND conname='ck_model_attempt'"
        )
    )
    if attempt is None or not (
        OLD_ATTEMPT in attempt or OLD_ATTEMPT_ALT in attempt
    ):
        raise RuntimeError("Unexpected ck_model_attempt definition")
    connection.exec_driver_sql(
        "ALTER TABLE public.tool_attempts DROP CONSTRAINT ck_model_attempt",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        "ALTER TABLE public.tool_attempts ADD CONSTRAINT ck_model_attempt CHECK ("
        "attempt_no=1 AND fencing_token>0 AND btrim(owner)<>'' "
        "AND status IN ('STARTED','SUCCEEDED','FAILED','UNKNOWN') "
        "AND network_deadline>started_at "
        f"AND {NEW_ATTEMPT_ALT} "
        "AND ((status='STARTED' AND ended_at IS NULL) OR (status<>'STARTED' "
        "AND ended_at IS NOT NULL AND ended_at>=started_at)) "
        "AND (http_status IS NULL OR http_status BETWEEN 100 AND 599) "
        "AND (response_sha256 IS NULL OR response_sha256 ~ '^[0-9a-f]{64}$'))",
        execution_options={"no_parameters": True},
    )

    price = _function(connection, "public.cr_model_price_valid(jsonb)")
    price = _replace_once(
        price,
        "public.cr_model_uint(value->'output_ceiling',1,4096)",
        "public.cr_model_uint(value->'output_ceiling',1,8192)",
        "price output ceiling",
    )
    connection.exec_driver_sql(price, execution_options={"no_parameters": True})

    config = _function(connection, "public.cr_model_config_v3_valid(jsonb)")
    for old, new, label in (
        (
            "public.cr_model_uint(value->'max_tokens',1,4096)",
            "public.cr_model_uint(value->'max_tokens',1,8192)",
            "config max tokens",
        ),
        (
            "public.cr_model_uint(value->'max_output_tokens',1,4096)",
            "public.cr_model_uint(value->'max_output_tokens',1,8192)",
            "config max output tokens",
        ),
        (
            "public.cr_model_uint(value->'total_timeout_ms',1000,180000)",
            "public.cr_model_uint(value->'total_timeout_ms',1000,300000)",
            "config total timeout",
        ),
        (
            "public.cr_model_uint(value->'io_timeout_ms',1,120000)",
            "public.cr_model_uint(value->'io_timeout_ms',1,240000)",
            "config io timeout",
        ),
    ):
        config = _replace_once(config, old, new, label)
    connection.exec_driver_sql(config, execution_options={"no_parameters": True})

    consent = _function(connection, "public.cr_model_consent_valid(jsonb)")
    for old, new, label in (
        (
            "public.cr_model_uint(limits->'output_ceiling',1,4096)",
            "public.cr_model_uint(limits->'output_ceiling',1,8192)",
            "consent output ceiling",
        ),
        (
            "public.cr_model_uint(pricing->'billing_output_ceiling',1,4096)",
            "public.cr_model_uint(pricing->'billing_output_ceiling',1,8192)",
            "consent billing output ceiling",
        ),
        (
            "public.cr_model_uint(limits->'network_deadline_seconds',1,180)",
            "public.cr_model_uint(limits->'network_deadline_seconds',1,300)",
            "consent network deadline",
        ),
    ):
        consent = _replace_once(consent, old, new, label)
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})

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

    consent_ready = _function(connection, "public.cr_model_consent_ready()")
    if consent_ready.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(
        consent_ready.replace(down_revision, revision),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Lowering the model output ceiling requires a reviewed recovery plan")

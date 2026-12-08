"""Raise the model-call ceiling from 300s to 600s.

Real preparation calls with thinking enabled and ten evidence references have
been observed to finish between 40s and 300s. Two runs hit the 300s deadline
exactly (300.29s and 300.07s) and were parked as `model_result_unknown` in
`reconciling`, which is a terminal state with no resume path. Widening the
ceiling gives slow-but-successful calls room to finish instead of turning them
into unrecoverable tasks. The durable constraint, both JSONB validators and the
readiness manifest move together.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0079_model_deadline_600"
down_revision = "0078_preparation_budget_1800"
branch_labels = None
depends_on = None

OLD_ATTEMPT = "(network_deadline <= (started_at + '00:05:00'::interval))"
NEW_ATTEMPT = "(network_deadline <= (started_at + '00:10:00'::interval))"


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition (marker count={definition.count(old)})")
    return definition.replace(old, new)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Model deadline widening requires the 0078 revision")
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Model deadline widening requires the intact previous contract")

    attempt = connection.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid='public.tool_attempts'::regclass AND conname='ck_model_attempt'"
        )
    )
    if attempt is None or OLD_ATTEMPT not in attempt:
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
        f"AND {NEW_ATTEMPT} "
        "AND ((status='STARTED' AND ended_at IS NULL) OR (status<>'STARTED' "
        "AND ended_at IS NOT NULL AND ended_at>=started_at)) "
        "AND (http_status IS NULL OR http_status BETWEEN 100 AND 599) "
        "AND (response_sha256 IS NULL OR response_sha256 ~ '^[0-9a-f]{64}$'))",
        execution_options={"no_parameters": True},
    )

    config = _function(connection, "public.cr_model_config_v3_valid(jsonb)")
    config = _replace_once(
        config,
        "public.cr_model_uint(value->'total_timeout_ms',1000,300000)",
        "public.cr_model_uint(value->'total_timeout_ms',1000,600000)",
        "config total timeout",
    )
    config = _replace_once(
        config,
        "public.cr_model_uint(value->'io_timeout_ms',1,240000)",
        "public.cr_model_uint(value->'io_timeout_ms',1,480000)",
        "config io timeout",
    )
    connection.exec_driver_sql(config, execution_options={"no_parameters": True})

    consent = _function(connection, "public.cr_model_consent_valid(jsonb)")
    consent = _replace_once(
        consent,
        "public.cr_model_uint(limits->'network_deadline_seconds',1,300)",
        "public.cr_model_uint(limits->'network_deadline_seconds',1,600)",
        "consent network deadline",
    )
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
    raise RuntimeError("Narrowing the model deadline requires a reviewed recovery plan")

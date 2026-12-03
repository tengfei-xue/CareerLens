"""Raise the model-call ceiling from 60s to 180s so real inference can finish.

A real SiliconFlow call with thinking enabled and a 48KB evidence payload needs
more than 60 seconds. The old ceiling cancelled the request before headers and
left the run in UNKNOWN/reconciling with no product exit. This migration widens
the durable constraint and both JSONB validators, then re-seals the readiness
manifest so the ledger is not reported as tampered.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0073_model_deadline_180"
down_revision = "0072_embedding_readiness"
branch_labels = None
depends_on = None

OLD_ATTEMPT_MARKERS = (
    "network_deadline<=started_at+interval '60 seconds'",
    "(network_deadline <= (started_at + '00:01:00'::interval))",
)
NEW_ATTEMPT = "network_deadline<=started_at+interval '180 seconds'"
OLD_TIMEOUT_RANGE = "public.cr_model_uint(value->'total_timeout_ms',1000,60000)"
NEW_TIMEOUT_RANGE = "public.cr_model_uint(value->'total_timeout_ms',1000,180000)"
OLD_IO_RANGE = "public.cr_model_uint(value->'io_timeout_ms',1,30000)"
NEW_IO_RANGE = "public.cr_model_uint(value->'io_timeout_ms',1,120000)"
OLD_DEADLINE_RANGE = "public.cr_model_uint(limits->'network_deadline_seconds',1,60)"
NEW_DEADLINE_RANGE = "public.cr_model_uint(limits->'network_deadline_seconds',1,180)"


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition (marker count={definition.count(old)})")
    return definition.replace(old, new)


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Model deadline widening requires the 0072 revision")

    attempt = connection.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid='public.tool_attempts'::regclass AND conname='ck_model_attempt'"
        )
    )
    if attempt is None or not any(marker in attempt for marker in OLD_ATTEMPT_MARKERS):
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

    config = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_config_v3_valid(jsonb)'::regprocedure)")
    )
    config = _replace_once(config, OLD_TIMEOUT_RANGE, NEW_TIMEOUT_RANGE, "config v3 timeout")
    config = _replace_once(config, OLD_IO_RANGE, NEW_IO_RANGE, "config v3 io timeout")
    connection.exec_driver_sql(config, execution_options={"no_parameters": True})

    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_valid(jsonb)'::regprocedure)")
    )
    consent = _replace_once(
        consent, OLD_DEADLINE_RANGE, NEW_DEADLINE_RANGE, "consent network deadline"
    )
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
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
    raise RuntimeError("Model deadline widening has no safe automatic downgrade")

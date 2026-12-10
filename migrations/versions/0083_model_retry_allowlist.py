"""Restrict the v2 retry entrypoint to failures that never left the process.

0081 rebuilt `cr_model_retry_task` with a blacklist: only
`model_result_unknown` and `model_state_write_failed` were rejected. The
service layer already allows eight explicit failure codes, but `cr_app` can
call the SECURITY DEFINER function directly, so a provider outcome recorded as
`model_unavailable` or `network_timeout` could still be replayed.

Replace the blacklist with the same allowlist the application enforces and
advance the readiness manifest so a stale function is not reported healthy.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0083_model_retry_allowlist"
down_revision = "0082_siliconflow_prepare"
branch_labels = None
depends_on = None

OLD = "r.error_code IS NULL OR r.error_code IN ('model_result_unknown','model_state_write_failed')"
NEW = (
    "r.error_code IS NULL OR r.error_code NOT IN ("
    "'model_config_mismatch','model_binding_mismatch','model_payload_mismatch',"
    "'model_output_rejected','model_quote_mismatch','model_claim_invalid',"
    "'model_reference_rejected','model_extract_mismatch')"
)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Model retry allowlist requires the 0082 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Model retry allowlist requires the intact previous contract")

    retry = _function(connection, "public.cr_model_retry_task(uuid,integer,uuid,uuid)")
    if retry.count(OLD) != 1:
        raise RuntimeError("Unexpected model retry outcome guard")
    connection.exec_driver_sql(retry.replace(OLD, NEW), execution_options={"no_parameters": True})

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

    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": revision},
    )
    ready = connection.scalar(text("SELECT public.cr_model_consent_ready()"))
    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": down_revision},
    )
    if ready is not True:
        raise RuntimeError("Model retry allowlist readiness did not converge")


def downgrade():
    raise RuntimeError("Reverting the model retry allowlist requires a reviewed plan")

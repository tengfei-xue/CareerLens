"""Restore the SiliconFlow provider on prepared model operations.

0081 rebuilt `cr_model_prepare_operation` from the pre-0054 body, which hard
codes `deepseek` / `deepseek-flash` into `tool_operations`.  The deferred
ledger trigger compares those columns with the binding, so every real
SiliconFlow preparation failed at COMMIT with `model operation binding
mismatch`.  Rebuild only that function, and keep the V4/V5 adapters covered by
the evidence-seal requirement.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0082_siliconflow_prepare"
down_revision = "0081_model_retry_repair"
branch_labels = None
depends_on = None

OLD_ADAPTERS = "'deepseek-strict-profile-report-v2','deepseek-strict-preparation-report-v3'"
NEW_ADAPTERS = (
    "'deepseek-strict-profile-report-v2','deepseek-strict-preparation-report-v3',"
    "'deepseek-strict-preparation-report-v4','deepseek-strict-preparation-report-v5'"
)
OLD_IDENTITY = "payload_size,'deepseek','deepseek-flash',adapter"
NEW_IDENTITY = "payload_size,config_value->>'provider',config_value->>'model',adapter"


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition")
    return definition.replace(old, new)


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("SiliconFlow prepare repair requires the 0081 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("SiliconFlow prepare repair requires the intact previous contract")

    prepare = _function(
        connection, "public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb)"
    )
    prepare = _replace_once(prepare, OLD_IDENTITY, NEW_IDENTITY, "prepare operation identity")
    prepare = _replace_once(prepare, OLD_ADAPTERS, NEW_ADAPTERS, "prepare operation seal")
    connection.exec_driver_sql(prepare, execution_options={"no_parameters": True})
    connection.exec_driver_sql(
        "ALTER FUNCTION public.cr_model_prepare_operation"
        "(uuid,jsonb,jsonb,text,integer,jsonb) OWNER TO cr_model_ledger_executor",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.cr_model_prepare_operation"
        "(uuid,jsonb,jsonb,text,integer,jsonb) FROM PUBLIC",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.cr_model_prepare_operation"
        "(uuid,jsonb,jsonb,text,integer,jsonb) TO cr_app",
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
        raise RuntimeError("SiliconFlow prepare repair readiness did not converge")


def downgrade():
    raise RuntimeError("Reverting the SiliconFlow prepare repair requires a reviewed plan")

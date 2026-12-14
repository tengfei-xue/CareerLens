"""Allow a configured per-run model request limit above one.

The consent contract used to hardcode ``request_limit=1``. The operational
value is already administrator-controlled through the model policy; keep the
database validator aligned by accepting any positive limit no larger than the
quota. The confirm-plan trigger still caps the quota by the account's request
limit and remaining balance.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0091_run_request_limit"
down_revision = "0090_java_content_source"
branch_labels = None
depends_on = None

_LIMITS_OLD = "public.cr_model_uint(limits->'request_limit',1,1)"
_LIMITS_NEW = "public.cr_model_uint(limits->'request_limit',1,9223372036854775807)"
_QUOTA_OLD = "public.cr_model_uint(quota->'request_limit',1,1)"
_QUOTA_NEW = "public.cr_model_uint(quota->'request_limit',1,9223372036854775807)"
_QUOTA_ANCHOR = "IF (quota->>'input_token_limit')::numeric<(limits->>'input_ceiling')::numeric"
_QUOTA_WITH_REQUEST_LIMIT = (
    "IF (limits->>'request_limit')::numeric>(quota->>'request_limit')::numeric\n"
    "       OR (quota->>'input_token_limit')::numeric<(limits->'input_ceiling')::numeric"
)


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
        raise RuntimeError("Run request limit requires the 0090 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Run request limit requires the intact previous contract")

    body = _function(connection, "public.cr_model_consent_valid(jsonb)")
    body = _replace_once(body, _LIMITS_OLD, _LIMITS_NEW, "run request limit")
    body = _replace_once(body, _QUOTA_OLD, _QUOTA_NEW, "quota request limit")
    body = _replace_once(body, _QUOTA_ANCHOR, _QUOTA_WITH_REQUEST_LIMIT, "quota comparison")
    connection.exec_driver_sql(body, execution_options={"no_parameters": True})
    connection.exec_driver_sql(
        "ALTER FUNCTION public.cr_model_consent_valid(jsonb) OWNER TO cr_model_ledger_executor",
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
        raise RuntimeError("Run request limit readiness did not converge")


def downgrade():
    raise RuntimeError("Reverting the consent contract requires a reviewed recovery plan")

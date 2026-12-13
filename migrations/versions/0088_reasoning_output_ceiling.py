"""Allow room for provider reasoning inside the paid output ceiling.

GLM counts reasoning tokens against `completion_tokens`. At an 8192 ceiling a
real preparation report spent 5769 tokens reasoning and returned
`finish_reason=length`, so the sealed report was rejected before publication.
Raise the output ceiling to 65536; input bounds and pricing rules are unchanged.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0088_reasoning_output_ceiling"
down_revision = "0087_zhipu_provider"
branch_labels = None
depends_on = None

_CEILINGS = {
    "public.cr_model_config_v3_valid(jsonb)": (
        "public.cr_model_uint(value->'max_tokens',1,8192)",
        "public.cr_model_uint(value->'max_output_tokens',1,8192)",
    ),
    "public.cr_model_consent_valid(jsonb)": (
        "public.cr_model_uint(limits->'output_ceiling',1,8192)",
        "public.cr_model_uint(pricing->'billing_output_ceiling',1,8192)",
    ),
    "public.cr_model_price_valid(jsonb)": (
        "public.cr_model_uint(value->'output_ceiling',1,8192)",
    ),
}


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Reasoning output ceiling requires the 0087 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Reasoning output ceiling requires the intact previous contract")

    for signature, anchors in _CEILINGS.items():
        body = _function(connection, signature)
        for anchor in anchors:
            if body.count(anchor) != 1:
                raise RuntimeError(f"Unexpected output ceiling in {signature}")
            body = body.replace(anchor, anchor.replace(",8192)", ",65536)"))
        connection.exec_driver_sql(body, execution_options={"no_parameters": True})
        connection.exec_driver_sql(
            f"ALTER FUNCTION {signature} OWNER TO cr_model_ledger_executor",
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
    raise RuntimeError("Reasoning output ceiling requires an explicit reviewed recovery plan")

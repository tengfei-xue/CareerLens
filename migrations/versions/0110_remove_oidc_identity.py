"""Remove OIDC identity provisioning and drop its database-side contracts."""

import re

from alembic import op
from sqlalchemy import text

revision = "0110_remove_oidc_identity"
down_revision = "0109_job_discovery_batch"
branch_labels = None
depends_on = None

OIDC_GATE = "IF public.cr_oidc_identity_ready() IS NOT TRUE THEN RETURN false; END IF;"
OIDC_FUNCTIONS = (
    "DROP FUNCTION IF EXISTS public.cr_oidc_identity_ready()",
    "DROP FUNCTION IF EXISTS public.cr_provision_oidc_identity(text,text)",
)
OIDC_POLICIES = (
    ("public.users", "identity_provisioner_user_read"),
    ("public.users", "identity_provisioner_user_insert"),
    ("public.workspaces", "identity_provisioner_workspace_read"),
    ("public.workspaces", "identity_provisioner_workspace_insert"),
    ("public.memberships", "identity_provisioner_membership_read"),
    ("public.memberships", "identity_provisioner_membership_insert"),
)


def _advance_model_readiness(connection) -> None:
    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        consent_ready = consent_ready.replace(down_revision, revision)
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(consent_ready, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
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


def _drop_oidc_identity(connection) -> None:
    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(OIDC_GATE) != 1:
        raise RuntimeError("Unexpected OIDC identity readiness gate")
    consent_ready = consent_ready.replace(OIDC_GATE, "")
    connection.exec_driver_sql(consent_ready, execution_options={"no_parameters": True})
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Model consent readiness is not ready after removing the OIDC gate")

    for statement in OIDC_FUNCTIONS:
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    for table, policy in OIDC_POLICIES:
        connection.exec_driver_sql(
            f"DROP POLICY IF EXISTS {policy} ON {table}",
            execution_options={"no_parameters": True},
        )
    connection.exec_driver_sql(
        "REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM cr_identity_provisioner",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        "REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM cr_identity_provisioner",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        "REVOKE ALL PRIVILEGES ON SCHEMA public FROM cr_identity_provisioner",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql(
        "DROP ROLE IF EXISTS cr_identity_provisioner",
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    _drop_oidc_identity(connection)
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Restoring OIDC identity provisioning requires a reviewed recovery plan")

"""Expose a transaction-bound, owner-scoped deletion authorization check."""

import re

from alembic import op
from sqlalchemy import text

revision = "0043_delete_check"
down_revision = "0042_delete_auth"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Deletion authorization requires the intact previous core contract")
    op.execute(
        """
        CREATE FUNCTION public.cr_personal_deletion_authorized() RETURNS boolean
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public AS $$
        SELECT session_user='cr_app'
           AND public.cr_workspace_id() IS NOT NULL
           AND public.cr_actor_id() IS NOT NULL
           AND EXISTS (
               SELECT 1 FROM public.personal_deletion_receipts r
               WHERE r.workspace_id=public.cr_workspace_id()
                 AND r.owner_id=public.cr_actor_id()
                 AND r.state='started'
                 AND r.authorization_xid=pg_current_xact_id()::text
           )
        $$;
        REVOKE ALL ON FUNCTION public.cr_personal_deletion_authorized() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.cr_personal_deletion_authorized() TO cr_app;
        """
    )
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';",
        resume,
        re.DOTALL,
    )
    if match is None:
        raise RuntimeError("Unexpected resume manifest digest contract")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    resume = resume[: match.start(2)] + expected + resume[match.end(2) :]
    connection.exec_driver_sql(resume, execution_options={"no_parameters": True})
    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent revision contract")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Removing deletion authorization requires an explicit recovery plan")

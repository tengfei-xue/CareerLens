"""Keep content-free, owner-scoped idempotency receipts for erasure requests."""

import re

from alembic import op
from sqlalchemy import text

revision = "0041_personal_deletion_receipts"
down_revision = "0040_personal_operation_fence"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Deletion receipt requires the intact previous core contract")
    op.execute(
        """
        CREATE TABLE public.personal_deletion_receipts (
            workspace_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            request_id uuid NOT NULL,
            state varchar(16) NOT NULL,
            requested_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
            completed_at timestamptz,
            CONSTRAINT pk_personal_deletion_receipts
                PRIMARY KEY (workspace_id,owner_id,request_id),
            CONSTRAINT fk_personal_deletion_receipts_owner
                FOREIGN KEY (workspace_id,owner_id)
                REFERENCES public.memberships(workspace_id,user_id),
            CONSTRAINT ck_personal_deletion_receipts_state CHECK (
                (state='started' AND completed_at IS NULL) OR
                (state='completed' AND completed_at IS NOT NULL)
            )
        );
        ALTER TABLE public.personal_deletion_receipts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.personal_deletion_receipts FORCE ROW LEVEL SECURITY;
        CREATE POLICY personal_deletion_receipts_owner_read
            ON public.personal_deletion_receipts FOR SELECT TO cr_app
            USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
        GRANT SELECT ON public.personal_deletion_receipts TO cr_app;
        REVOKE ALL ON public.personal_deletion_receipts FROM PUBLIC;
        """
    )
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    marker = "'public.users'::regclass,"
    if resume.count(marker) != 6:
        raise RuntimeError("Unexpected resume manifest relation contract")
    resume = resume.replace(marker, "'public.personal_deletion_receipts'::regclass," + marker)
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
    raise RuntimeError("Removing personal deletion receipts requires a reviewed recovery plan")

"""Persist private job stages and interview reviews independently of immutable JDs."""

import re

from alembic import op
from sqlalchemy import text

revision = "0118_role_progress"
down_revision = "0117_delivery_and_auth"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Role progress requires the 0117 revision")
    op.execute("""
        CREATE TABLE public.role_progress (
            workspace_id uuid NOT NULL, owner_id uuid NOT NULL, role_id uuid NOT NULL,
            role_revision integer NOT NULL, revision integer NOT NULL, stage varchar(16) NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id,owner_id,role_id),
            CONSTRAINT fk_role_progress_role FOREIGN KEY (workspace_id,owner_id,role_id,role_revision)
                REFERENCES public.role_versions(workspace_id,owner_id,role_id,revision),
            CONSTRAINT ck_role_progress_revision CHECK (revision > 0),
            CONSTRAINT ck_role_progress_stage CHECK (stage IN ('watching','preparing','applied'))
        );
        CREATE TABLE public.interview_reviews (
            workspace_id uuid NOT NULL, owner_id uuid NOT NULL, id uuid NOT NULL,
            role_id uuid NOT NULL, role_revision integer NOT NULL, revision integer NOT NULL,
            interview_date date NOT NULL, round_name varchar(60) NOT NULL,
            outcome varchar(16) NOT NULL, notes varchar(4000) NOT NULL,
            next_practice varchar(240) NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id,owner_id,id),
            CONSTRAINT fk_interview_reviews_role FOREIGN KEY (workspace_id,owner_id,role_id,role_revision)
                REFERENCES public.role_versions(workspace_id,owner_id,role_id,revision),
            CONSTRAINT ck_interview_reviews_revision CHECK (revision > 0),
            CONSTRAINT ck_interview_reviews_round CHECK (btrim(round_name) <> ''),
            CONSTRAINT ck_interview_reviews_outcome CHECK (outcome IN ('pending','passed','rejected','offer'))
        );
        CREATE INDEX ix_interview_reviews_role ON public.interview_reviews
            (workspace_id,owner_id,role_id,interview_date,id);
        GRANT UPDATE (stage,role_revision,revision,updated_at) ON public.role_progress TO cr_app;
        GRANT UPDATE (interview_date,round_name,outcome,notes,next_practice,revision,updated_at),
            DELETE ON public.interview_reviews TO cr_app;
    """)
    for table in ("role_progress", "interview_reviews"):
        op.execute(f"""
            ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY {table}_owner ON public.{table} TO cr_app
                USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id())
                WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
            CREATE POLICY personal_erasure_read ON public.{table} FOR SELECT TO cr_personal_data_executor
                USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id());
            CREATE POLICY personal_erasure_delete ON public.{table} FOR DELETE TO cr_personal_data_executor
                USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
                       AND public.cr_personal_deletion_authorized());
            REVOKE ALL ON public.{table} FROM PUBLIC;
            GRANT SELECT, INSERT ON public.{table} TO cr_app;
            GRANT SELECT, DELETE ON public.{table} TO cr_personal_data_executor;
            CREATE TRIGGER personal_data_write_fence BEFORE INSERT OR UPDATE OR DELETE
                ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION public.cr_personal_data_write_guard();
        """)

    erasure = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    marker = "'learning_results','role_versions'"
    if erasure.count(marker) != 1:
        raise RuntimeError("Unexpected personal erasure order")
    connection.exec_driver_sql(
        erasure.replace(marker, "'interview_reviews','role_progress'," + marker),
        execution_options={"no_parameters": True},
    )

    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    marker = "'public.users'::regclass,"
    if resume.count(marker) != 6:
        raise RuntimeError("Unexpected readiness manifest relation contract")
    resume = resume.replace(
        marker, "'public.role_progress'::regclass,'public.interview_reviews'::regclass," + marker
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Removing job progress and interview notes requires a recovery plan")

"""Fence active job discovery against repeated work and personal erasure."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0053_job_discovery_safety"
down_revision = "0052_job_discovery"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_personal_data_ready()")) is not True:
        raise RuntimeError(
            "Job discovery safety migration requires the intact personal-data contract"
        )
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))

    ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_personal_data_ready()'::regprocedure)")
    )
    marker = "AND t.tgfoid='public.cr_personal_data_write_guard()'::regprocedure)=2)"
    if ready.count(marker) != 1:
        raise RuntimeError("Unexpected job discovery personal-data readiness contract")
    ready = ready.replace(
        marker,
        "AND t.tgfoid='public.cr_personal_data_write_guard()'::regprocedure)=2)\n"
        "    AND (SELECT count(*) FROM pg_policies WHERE schemaname='public'\n"
        "        AND tablename IN ('job_postings','job_discovery_runs')\n"
        "        AND policyname IN ('personal_erasure_read','personal_erasure_delete')\n"
        "        AND roles @> ARRAY['cr_personal_data_executor']::name[])=4)",
    )
    connection.exec_driver_sql(ready, execution_options={"no_parameters": True})

    definition = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    marker = (
        "    IF EXISTS (SELECT 1 FROM public.research_runs WHERE workspace_id=w AND id=ANY(runs)\n"
    )
    if definition.count(marker) != 1:
        raise RuntimeError("Unexpected personal erasure active-work contract")
    definition = definition.replace(
        marker,
        "    IF EXISTS (SELECT 1 FROM public.job_discovery_runs\n"
        "        WHERE workspace_id=w AND owner_id=actor AND status IN ('queued','running')) THEN\n"
        "        RAISE EXCEPTION 'background_work_must_finish' USING ERRCODE='P0409';\n"
        "    END IF;\n" + marker,
    )
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})


def downgrade():
    raise RuntimeError(
        "Job discovery erasure safeguards require an explicit reviewed recovery plan"
    )

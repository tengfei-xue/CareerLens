"""Add owner-scoped Nowcoder discovery catalog and durable run records."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0052_job_discovery"
down_revision = "0051_empty_answer_batches"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Job discovery migration requires the intact previous contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))

    ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_personal_data_ready()'::regprocedure)")
    )
    marker = "AND EXISTS (SELECT 1 FROM pg_proc p WHERE p.oid='public.cr_personal_data_write_lock()'::regprocedure\n"
    suffix = "        AND p.prosecdef AND p.proowner=r.oid))"
    if ready.count(marker + suffix) != 1:
        raise RuntimeError("Unexpected personal data readiness contract")
    ready = ready.replace(
        marker + suffix,
        marker
        + "        AND p.prosecdef AND p.proowner=r.oid)\n"
        + "    AND (SELECT count(*) FROM pg_trigger t WHERE t.tgrelid IN\n"
        + "        ('public.job_postings'::regclass,'public.job_discovery_runs'::regclass)\n"
        + "        AND t.tgname='personal_data_write_fence' AND t.tgenabled IN ('O','A')\n"
        + "        AND NOT t.tgisinternal AND t.tgqual IS NULL AND t.tgnargs=0\n"
        + "        AND t.tgfoid='public.cr_personal_data_write_guard()'::regprocedure)=2)",
    )
    connection.exec_driver_sql(ready, execution_options={"no_parameters": True})

    definition = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_erase_personal_data(uuid)'::regprocedure)")
    )
    old = "'saved_resources','user_preferences','preparation_schedules'] LOOP"
    if definition.count(old) != 1:
        raise RuntimeError("Unexpected personal erasure table closure")
    definition = definition.replace(
        old,
        "'saved_resources','user_preferences','preparation_schedules',\n"
        "        'job_postings','job_discovery_runs'] LOOP",
    )
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    marker = "'public.users'::regclass,"
    if resume.count(marker) != 6:
        raise RuntimeError("Unexpected resume manifest relation contract")
    resume = resume.replace(
        marker,
        "'public.job_postings'::regclass,'public.job_discovery_runs'::regclass," + marker,
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected resume readiness manifest")
    expected = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + expected + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )

    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(down_revision) != 1:
        raise RuntimeError("Unexpected model consent migration revision contract")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Job discovery data requires an explicit reviewed recovery plan")

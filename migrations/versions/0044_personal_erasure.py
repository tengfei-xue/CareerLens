"""Atomically erase one actor's data without granting application DELETE."""

import re
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0044_personal_erasure"
down_revision = "0043_delete_check"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Erasure requires the intact previous core contract")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    # Preserve each guard's normal INSERT/UPDATE and unauthorized DELETE behavior.
    # No disabled triggers or caller-settable bypass settings are used.
    for name in (
        "cr_model_r1a_guard",
        "cr_model_history_guard",
        "cr_model_consent_immutable",
        "cr_model_decision_event_guard",
        "cr_model_outbox_guard",
        "cr_research_immutable",
        "cr_model_report_publication_immutable",
        "cr_guard_research_checkpoint_delete",
        "cr_research_outbox_delivery_guard",
    ):
        definition = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:function AS regprocedure))"),
            {"function": f"public.{name}()"},
        )
        definition, count = re.subn(
            r"\bBEGIN\b",
            "BEGIN\n IF TG_OP='DELETE' AND current_user='cr_personal_data_executor' "
            "AND public.cr_personal_deletion_authorized() THEN RETURN OLD; END IF;",
            definition,
            count=1,
            flags=re.IGNORECASE,
        )
        if count != 1:
            raise RuntimeError(f"Unexpected erasure guard contract: {name}")
        connection.exec_driver_sql(definition, execution_options={"no_parameters": True})
    ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_personal_data_ready()'::regprocedure)")
    )
    marker = "(SELECT count(*) FROM pg_proc WHERE proowner=r.oid)=3"
    if ready.count(marker) != 1:
        raise RuntimeError("Unexpected personal executor ownership contract")
    connection.exec_driver_sql(
        ready.replace(marker, marker[:-1] + "4"), execution_options={"no_parameters": True}
    )
    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected resume manifest digest contract")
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
        raise RuntimeError("Unexpected consent revision contract")
    connection.exec_driver_sql(
        consent.replace(down_revision, revision), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Removing personal erasure requires an explicit recovery plan")

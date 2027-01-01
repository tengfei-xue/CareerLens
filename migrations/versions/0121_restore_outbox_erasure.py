"""Restore the transaction-scoped personal erasure exception lost in revision 0116."""

import re

from alembic import op
from sqlalchemy import text

revision = "0121_restore_outbox_erasure"
down_revision = "0120_qiniu_flash_1214"
branch_labels = None
depends_on = None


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


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Outbox erasure requires the 0120 revision")
    if not connection.scalar(text("SELECT public.cr_model_consent_ready()")):
        raise RuntimeError("Previous model contract is incomplete")

    # Reapply the 0044 exception to both guards replaced by 0116. Only an
    # authorized deletion by the dedicated executor can pass this branch.
    for name, marker in (
        ("cr_model_outbox_guard", "model outbox immutable"),
        ("cr_research_outbox_delivery_guard", "research outbox history is immutable"),
    ):
        definition = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:function AS regprocedure))"),
            {"function": f"public.{name}()"},
        )
        if marker not in definition or "cr_personal_deletion_authorized" in definition:
            raise RuntimeError(f"Unexpected outbox trigger: {name}")
        definition, count = re.subn(
            r"\bBEGIN\b",
            """BEGIN
            IF TG_OP='DELETE' AND current_user='cr_personal_data_executor'
               AND public.cr_personal_deletion_authorized() THEN
                RETURN OLD;
            END IF;""",
            definition,
            count=1,
        )
        if count != 1:
            raise RuntimeError(f"Missing outbox trigger body: {name}")
        connection.exec_driver_sql(definition, execution_options={"no_parameters": True})
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Removing the erasure exception would block personal data deletion")

"""Restore the runtime readiness contract after the 4096-dimensional vector switch."""

import re

from alembic import op
from sqlalchemy import text

revision = "0072_embedding_readiness"
down_revision = "0071_siliconflow_embeddings"
branch_labels = None
depends_on = None
stale_contract_revision = "0070_pinned_java_learning_source"


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Embedding readiness repair requires the 0071 revision")
    if (
        connection.scalar(
            text(
                "SELECT atttypmod FROM pg_attribute "
                "WHERE attrelid='public.chunk_embeddings'::regclass AND attname='vector'"
            )
        )
        != 4096
    ):
        raise RuntimeError("chunk_embeddings.vector is not vector(4096)")

    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    marker = "RETURN public.cr_model_resume_ready();"
    stale_revision = consent.count(stale_contract_revision) == 1
    if (stale_revision == (consent.count(revision) == 1)) or consent.count(marker) != 1:
        raise RuntimeError(
            "Unexpected consent readiness contract "
            f"(0070={consent.count(stale_contract_revision)},"
            f"0072={consent.count(revision)},"
            f"marker={consent.count(marker)})"
        )
    consent = consent.replace(
        stale_contract_revision if stale_revision else revision, revision
    ).replace(
        marker,
        """IF NOT EXISTS (
            SELECT 1 FROM pg_attribute
            WHERE attrelid='public.chunk_embeddings'::regclass AND attname='vector'
              AND atttypid='public.vector'::regtype AND atttypmod=4096
        ) OR NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conrelid='public.embedding_models'::regclass
              AND conname='ck_embedding_model_dimension' AND contype='c' AND convalidated
              AND position('4096' IN pg_get_constraintdef(oid)) > 0
        ) THEN RETURN false; END IF;
        RETURN public.cr_model_resume_ready();""",
    )
    connection.exec_driver_sql(consent, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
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
    raise RuntimeError("Readiness repair has no safe automatic downgrade")

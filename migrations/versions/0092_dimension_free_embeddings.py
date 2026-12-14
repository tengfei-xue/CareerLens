"""Make vector storage independent of any single embedding model's dimension.

Provider, model and dimension are runtime configuration. The column becomes an
unbounded ``vector`` and a trigger binds every stored vector to the dimension the
row's registered embedding model declares. Search uses exact cosine distance, so no
fixed-dimension ANN index is required. Existing vectors are kept unchanged.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0092_dimension_free_embeddings"
down_revision = "0091_run_request_limit"
branch_labels = None
depends_on = None

_DIMENSION_CHECK = "dimension BETWEEN 1 AND 16000 AND config_json->>'dimension'=dimension::text"
_COLUMN_OLD = "AND atttypid='public.vector'::regtype AND atttypmod=4096"
_COLUMN_NEW = "AND atttypid='public.vector'::regtype AND atttypmod=-1"
_CONSTRAINT_OLD = "AND position('4096' IN pg_get_constraintdef(oid)) > 0"
_CONSTRAINT_NEW = """AND position('16000' IN pg_get_constraintdef(oid)) > 0
        ) OR NOT EXISTS (
            SELECT 1 FROM pg_trigger
            WHERE tgrelid='public.chunk_embeddings'::regclass
              AND tgname='embeddings_dimension_guard' AND tgenabled='O' AND NOT tgisinternal"""


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition")
    return definition.replace(old, new)


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Dimension-agnostic embeddings require the 0091 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Dimension-agnostic embeddings require the intact previous contract")

    connection.execute(text("ALTER TABLE chunk_embeddings ALTER COLUMN vector TYPE vector"))
    connection.execute(
        text("ALTER TABLE embedding_models DROP CONSTRAINT ck_embedding_model_dimension")
    )
    connection.execute(
        text(
            "ALTER TABLE embedding_models ADD CONSTRAINT ck_embedding_model_dimension "
            f"CHECK ({_DIMENSION_CHECK})"
        )
    )
    connection.exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION public.cr_validate_embedding_dimension()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path=pg_catalog,public
        AS $$
        DECLARE
            expected integer;
        BEGIN
            SELECT m.dimension INTO expected FROM public.embedding_models m
            WHERE m.workspace_id=NEW.workspace_id AND m.id=NEW.model_id;
            IF expected IS NULL OR vector_dims(NEW.vector) <> expected THEN
                RAISE EXCEPTION 'embedding dimension mismatch' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END
        $$;
        REVOKE ALL ON FUNCTION public.cr_validate_embedding_dimension() FROM PUBLIC;
        DROP TRIGGER IF EXISTS embeddings_dimension_guard ON chunk_embeddings;
        CREATE TRIGGER embeddings_dimension_guard BEFORE INSERT ON chunk_embeddings
            FOR EACH ROW EXECUTE FUNCTION public.cr_validate_embedding_dimension();
        """,
        execution_options={"no_parameters": True},
    )

    consent = _function(connection, "public.cr_model_consent_ready()")
    if consent.count(down_revision) == 1:
        consent = consent.replace(down_revision, revision)
        consent = _replace_once(consent, _COLUMN_OLD, _COLUMN_NEW, "vector column readiness")
        consent = _replace_once(
            consent, _CONSTRAINT_OLD, _CONSTRAINT_NEW, "dimension constraint readiness"
        )
        connection.exec_driver_sql(consent, execution_options={"no_parameters": True})
    elif consent.count(revision) != 1 or consent.count(_COLUMN_NEW) != 1:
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

    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": revision},
    )
    ready = connection.scalar(text("SELECT public.cr_model_consent_ready()"))
    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": current},
    )
    if ready is not True:
        raise RuntimeError("Dimension-agnostic embedding readiness did not converge")


def downgrade():
    raise RuntimeError("Restoring a fixed vector dimension requires a reviewed recovery plan")

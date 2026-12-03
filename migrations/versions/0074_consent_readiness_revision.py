"""Point the consent readiness gate at the current schema revision."""

from alembic import op
from sqlalchemy import text

revision = "0074_consent_readiness_revision"
down_revision = "0073_model_deadline_180"
branch_labels = None
depends_on = None

OLD = "0072_embedding_readiness"
NEW = "0074_consent_readiness_revision"


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Consent readiness bump requires the 0073 revision")

    consent = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent.count(OLD) != 1 or NEW in consent:
        raise RuntimeError("Unexpected consent readiness revision marker")
    connection.exec_driver_sql(
        consent.replace(OLD, NEW), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError("Consent readiness bump has no safe automatic downgrade")

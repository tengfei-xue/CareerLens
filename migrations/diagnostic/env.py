"""Independent Diagnostic migrations; never advance the core database version."""

from alembic import context
from cr_core.config import get_settings
from cr_core.database import BASELINE_REVISION, create_migration_engine
from sqlalchemy import text


def run(connection):
    if (
        connection.scalar(text("SELECT version_num FROM public.alembic_version"))
        != BASELINE_REVISION
    ):
        raise RuntimeError("Diagnostic requires the accepted core database revision")
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Core database must be ready before Diagnostic migration")
    connection.execute(text("CREATE SCHEMA IF NOT EXISTS cr_diagnostic"))
    if connection.scalar(
        text(
            """
            SELECT nspowner=(SELECT oid FROM pg_roles WHERE rolname='cr_app')
                OR has_schema_privilege('cr_app',oid,'CREATE')
            FROM pg_namespace WHERE nspname='cr_diagnostic'
            """
        )
    ):
        raise RuntimeError(
            "Diagnostic schema must be owned by migration role without application CREATE"
        )
    context.configure(
        connection=connection,
        version_table_schema="cr_diagnostic",
        version_table="alembic_version",
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Diagnostic migration requires an explicit isolated PostgreSQL connection")
elif context.config.attributes.get("connection") is not None:
    run(context.config.attributes["connection"])
else:
    engine = create_migration_engine(get_settings())
    try:
        with engine.begin() as connection:
            run(connection)
    finally:
        engine.dispose()

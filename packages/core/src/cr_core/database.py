from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from cr_core.config import Settings

BASELINE_REVISION = "0108_preparation_report_sections"


def create_db_engine(settings: Settings, *, pool_size: int = 5, max_overflow: int = 5) -> Engine:
    url = make_url(settings.database_url.get_secret_value())
    if url.get_backend_name() != "postgresql":
        raise ValueError("CR_DATABASE_URL must target PostgreSQL")
    url = url.set(drivername="postgresql+psycopg")
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        connect_args={
            "connect_timeout": settings.database_connect_timeout_seconds,
            "options": "-c statement_timeout=3000 -c timezone=UTC",
        },
        hide_parameters=True,
    )


def create_migration_engine(settings: Settings) -> Engine:
    if settings.migration_database_url is None:
        raise RuntimeError("Migrations require explicit CR_MIGRATION_DATABASE_URL")
    return create_db_engine(
        settings.model_copy(update={"database_url": settings.migration_database_url})
    )


def database_health(engine: Engine) -> dict[str, str]:
    from cr_core.tenancy import require_application_role

    with engine.connect() as conn:
        require_application_role(conn)
        conn.execute(text("SELECT 1"))
        extension = conn.execute(
            text("SELECT extversion FROM pg_extension WHERE extname='vector'")
        ).scalar_one()
        revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    if revision != BASELINE_REVISION:
        raise RuntimeError("Database migration revision does not match this application")
    with engine.connect() as conn:
        ready = conn.scalar(text("SELECT public.cr_model_consent_ready()"))
    if ready is not True:
        raise RuntimeError("Model consent schema or role is not ready")
    return {
        "postgres": "ok",
        "pgvector": extension,
        "migration": revision,
        "model_consent": "ok",
    }

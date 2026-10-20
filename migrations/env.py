from alembic import context
from cr_core.config import get_settings
from cr_core.database import create_migration_engine
from cr_core.models import Base


def run(connection):
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Use online migrations against the dedicated S1 database")
elif context.config.attributes.get("connection") is not None:
    run(context.config.attributes["connection"])
else:
    engine = create_migration_engine(get_settings())
    try:
        with engine.connect() as connection:
            run(connection)
    finally:
        engine.dispose()

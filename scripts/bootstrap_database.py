"""Provision one restricted application login, then apply Alembic as administrator.

Run only against a dedicated CR database/cluster. Never accepts passwords on CLI.
Existing role credentials are verified, never reset. No database is dropped.
"""

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from cr_core.config import get_settings
from cr_core.database import create_migration_engine
from cr_core.tenancy import require_application_role
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, make_url


def ensure_legacy_provisioner(conn: Connection, config: Config, target: str) -> None:
    # The role is required for historical migrations, then removed by 0110.
    # Repeated bootstrap on a newer schema must not recreate it cluster-wide.
    current = MigrationContext.configure(conn).get_current_revision()
    pending = ScriptDirectory.from_config(config).iterate_revisions(target, current or "base")
    if not any(step.revision == "0063_oidc_identity_provisioning" for step in pending):
        return
    if not conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname='cr_identity_provisioner'")):
        conn.exec_driver_sql(
            "CREATE ROLE cr_identity_provisioner NOLOGIN NOINHERIT NOSUPERUSER "
            "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        )
    if not conn.scalar(
        text("""
        SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
            AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
            AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
            AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
            AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
            AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
            AND NOT EXISTS (SELECT 1 FROM pg_namespace
                WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(r.oid,oid,'CREATE'))
            AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
        FROM pg_roles r WHERE rolname='cr_identity_provisioner'
    """)
    ):
        raise RuntimeError("Existing identity provisioner has incompatible privileges")


def bootstrap(settings):
    app_url = make_url(settings.database_url.get_secret_value()).set(
        drivername="postgresql+psycopg"
    )
    if app_url.username != "cr_app" or not app_url.password:
        raise RuntimeError("database_url must contain a dedicated cr_app login")
    if settings.migration_database_url is None:
        raise RuntimeError("Set migration_database_url to the dedicated CR administrator")
    admin_url = make_url(settings.migration_database_url.get_secret_value())
    if admin_url.database in {None, "postgres", "template0", "template1"}:
        raise RuntimeError("Use a dedicated CR database, not a PostgreSQL maintenance database")
    if (app_url.host, app_url.port, app_url.database) != (
        admin_url.host,
        admin_url.port,
        admin_url.database,
    ):
        raise RuntimeError("Application and migration URLs must target the same database endpoint")
    config = Config("alembic.ini")
    engine = create_migration_engine(settings)
    try:
        with engine.begin() as conn:
            if not conn.execute(
                text("SELECT 1 FROM pg_available_extensions WHERE name='vector'")
            ).scalar():
                raise RuntimeError("Install a compatible pgvector extension before provisioning CR")
            exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname='cr_app'")).scalar()
            if exists:
                valid = conn.execute(
                    text("""
                    SELECT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
                        AND NOT rolcreatedb AND NOT rolreplication
                        AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    FROM pg_roles r WHERE rolname='cr_app'
                """)
                ).scalar_one()
                if not valid:
                    raise RuntimeError(
                        "Existing cr_app has incompatible privileges; inspect manually"
                    )
            else:
                # PostgreSQL utility DDL has no bind parameters. psycopg SQL composition
                # quotes the literal; hide_parameters on the engine never logs its value.
                from psycopg import sql

                raw = conn.connection.driver_connection
                raw.execute(
                    sql.SQL(
                        "CREATE ROLE cr_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                        "NOREPLICATION NOBYPASSRLS PASSWORD {}"
                    ).format(sql.Literal(app_url.password))
                )
            # NOLOGIN function identity only; no membership is ever granted to cr_app.
            if not conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname='cr_model_ledger_executor'")
            ):
                conn.exec_driver_sql(
                    "CREATE ROLE cr_model_ledger_executor NOLOGIN NOINHERIT NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                )
            if not conn.scalar(
                text("""
                SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                FROM pg_roles r WHERE rolname='cr_model_ledger_executor'
            """)
            ):
                raise RuntimeError("Existing model executor has incompatible privileges")
            if not conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname='cr_model_consent_executor'")
            ):
                conn.exec_driver_sql(
                    "CREATE ROLE cr_model_consent_executor NOLOGIN NOINHERIT NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                )
            if not conn.scalar(
                text("""
                SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                FROM pg_roles r WHERE rolname='cr_model_consent_executor'
            """)
            ):
                raise RuntimeError("Existing consent executor has incompatible privileges")
            if not conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname='cr_model_publish_executor'")
            ):
                conn.exec_driver_sql(
                    "CREATE ROLE cr_model_publish_executor NOLOGIN NOINHERIT NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                )
            if not conn.scalar(
                text("""
                SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                FROM pg_roles r WHERE rolname='cr_model_publish_executor'
            """)
            ):
                raise RuntimeError("Existing publish executor has incompatible privileges")
            if not conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname='cr_model_resume_executor'")
            ):
                conn.exec_driver_sql(
                    "CREATE ROLE cr_model_resume_executor NOLOGIN NOINHERIT NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                )
            if not conn.scalar(
                text("""
                SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace
                        WHERE has_schema_privilege(r.oid,oid,'CREATE'))
                    AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
                FROM pg_roles r WHERE rolname='cr_model_resume_executor'
            """)
            ):
                raise RuntimeError("Existing resume executor has incompatible privileges")
            if not conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname='cr_personal_data_executor'")
            ):
                conn.exec_driver_sql(
                    "CREATE ROLE cr_personal_data_executor NOLOGIN NOINHERIT NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                )
            if not conn.scalar(
                text("""
                SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace
                        WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(r.oid,oid,'CREATE'))
                    AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
                FROM pg_roles r WHERE rolname='cr_personal_data_executor'
            """)
            ):
                raise RuntimeError("Existing personal data executor has incompatible privileges")
            if not conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname='cr_local_auth_executor'")
            ):
                conn.exec_driver_sql(
                    "CREATE ROLE cr_local_auth_executor NOLOGIN NOINHERIT NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                )
            if not conn.scalar(
                text("""
                SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace
                        WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(r.oid,oid,'CREATE'))
                    AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
                FROM pg_roles r WHERE rolname='cr_local_auth_executor'
            """)
            ):
                raise RuntimeError("Existing local auth executor has incompatible privileges")
            if not conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname='cr_byok_provisioner'")):
                conn.exec_driver_sql(
                    "CREATE ROLE cr_byok_provisioner NOLOGIN NOINHERIT NOSUPERUSER "
                    "NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS"
                )
            if not conn.scalar(
                text("""
                SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper
                    AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
                    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datdba=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner=r.oid)
                    AND NOT EXISTS (SELECT 1 FROM pg_namespace
                        WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(r.oid,oid,'CREATE'))
                    AND NOT has_database_privilege(r.oid,current_database(),'CREATE')
                FROM pg_roles r WHERE rolname='cr_byok_provisioner'
            """)
            ):
                raise RuntimeError("Existing byok provisioner has incompatible privileges")
        check = create_engine(app_url, hide_parameters=True)
        try:
            with check.connect() as conn:
                require_application_role(conn)
        finally:
            check.dispose()
        with engine.begin() as conn:
            # Dedicated database only; don't alter other databases or role passwords.
            conn.exec_driver_sql(
                'REVOKE CREATE, TEMPORARY ON DATABASE "'
                + admin_url.database.replace('"', '""')
                + '" FROM PUBLIC'
            )
            config.attributes["connection"] = conn
            ensure_legacy_provisioner(conn, config, "head")
            command.upgrade(config, "head")
            diagnostic_config = Config()
            with open("diagnostic-alembic.ini", encoding="utf-8") as diagnostic_ini:
                diagnostic_config.file_config.read_file(diagnostic_ini)
            diagnostic_config.attributes["connection"] = conn
            command.upgrade(diagnostic_config, "head")
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        bootstrap(get_settings())
        print("Restricted login verified; migrations at head")
    except Exception as exc:
        print(
            f"Database bootstrap failed: {type(exc).__name__}; inspect configuration/role privileges"
        )
        raise SystemExit(1)

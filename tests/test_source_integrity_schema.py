"""Real isolated PostgreSQL/cr_app schema tests; all records are synthetic."""

import json
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.models import Base, SourceVersion
from cr_core.tenancy import workspace_session
from sqlalchemy import create_engine, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "storage_format,digest",
    [
        ("unknown", "a" * 64),
        ("sha256-v1", None),
        ("sha256-v1", "A" * 64),
        ("sha256-v1", "a" * 63),
        ("legacy-v1", "a" * 64),
        (None, None),
    ],
)
def test_invalid_storage_anchor_rejected_by_database(db, storage_format, digest):
    with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
        session.execute(
            insert(SourceVersion).values(
                workspace_id=db.a.w,
                source_id=db.a.s,
                content_hash=uuid4().hex * 2,
                object_key="synthetic/manifest.json",
                parser_version="synthetic",
                index_config_version="synthetic",
                storage_format=storage_format,
                manifest_sha256=digest,
            )
        )
    assert error.value.orig.sqlstate in {"23514", "23502"}


@pytest.mark.parametrize("status", ["indexing", "ready"])
def test_anchor_is_sealed_and_workspace_isolated(db, status):
    key = uuid4()
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            insert(SourceVersion).values(
                id=key,
                workspace_id=db.a.w,
                source_id=db.a.s,
                content_hash=uuid4().hex * 2,
                object_key="synthetic/manifest.json",
                parser_version="synthetic",
                index_config_version="synthetic",
                storage_format="sha256-v1",
                manifest_sha256="a" * 64,
                index_status=status,
            )
        )
    for values in (
        {"manifest_sha256": "b" * 64},
        {"storage_format": "legacy-v1", "manifest_sha256": None},
    ):
        with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
            session.execute(update(SourceVersion).where(SourceVersion.id == key).values(**values))
        assert error.value.orig.sqlstate == "23514"
    with workspace_session(db.app, db.b.context) as session:
        assert session.scalar(select(SourceVersion).where(SourceVersion.id == key)) is None
    with workspace_session(db.app, db.a.context) as session:
        version = session.get(SourceVersion, key)
        assert version.storage_format == "sha256-v1" and version.manifest_sha256 == "a" * 64


def test_upgrade_preserves_legacy_and_health_rejects_previous_schema(db, monkeypatch, capsys):
    # New retained database on the disposable loopback cluster, never an existing DB.
    name = "cr_integrity_migration_" + uuid4().hex[:12]
    provisioner = create_engine(db.owner.url, isolation_level="AUTOCOMMIT")
    try:
        with provisioner.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        provisioner.dispose()
    owner = create_engine(db.owner.url.set(database=name), hide_parameters=True)
    app = create_engine(db.app.url.set(database=name), hide_parameters=True)
    workspace, source, version = uuid4(), uuid4(), uuid4()
    try:
        with owner.begin() as connection:
            migration(connection, "0010_checkpoint_delete_fence")
            connection.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:id,'synthetic')"), {"id": workspace}
            )
            connection.execute(
                text(
                    "INSERT INTO users(id,issuer,external_subject) VALUES (:u,'https://synthetic.invalid',:subject)"
                ),
                {"u": db.a.u, "subject": str(db.a.u)},
            )
            connection.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
                ),
                {"id": uuid4(), "w": workspace, "u": db.a.u},
            )
            connection.execute(
                text("INSERT INTO sources(id,workspace_id,kind) VALUES (:id,:w,'repository')"),
                {"id": source, "w": workspace},
            )
            connection.execute(
                text("""
                INSERT INTO source_versions(id,workspace_id,source_id,content_hash,object_key,
                    parser_version,index_config_version,index_status)
                VALUES (:id,:w,:s,:hash,'synthetic/legacy','synthetic','synthetic','ready')
            """),
                {"id": version, "w": workspace, "s": source, "hash": "a" * 64},
            )
            before = connection.execute(
                text("SELECT to_jsonb(v) FROM source_versions v WHERE id=:id"), {"id": version}
            ).scalar_one()
        with pytest.raises(RuntimeError, match="migration revision"):
            database_health(app)
        from cr_core.research.workflow import execute_claimed_run

        def forbidden_settings():
            pytest.fail("worker read settings before checking schema")

        monkeypatch.setattr("cr_core.config.get_settings", forbidden_settings)
        with pytest.raises(RuntimeError, match="migration revision"):
            execute_claimed_run(app, db.a.context, None)
        from cr_core.config import Settings
        from cr_core.sources import import_cli, search_cli

        settings = Settings(
            _env_file=None,
            database_url=db.app.url.set(database=name).render_as_string(hide_password=False),
            redis_url="redis://127.0.0.1:1",
            minio_endpoint="http://127.0.0.1:1",
            minio_access_key="synthetic",
            minio_secret_key="synthetic",
        )

        def forbidden_storage(*args):
            pytest.fail("CLI constructed storage before rejecting old schema")

        monkeypatch.setenv("import_workspace_id", str(db.a.w))
        monkeypatch.setenv("import_actor_id", str(db.a.u))
        for module, args, code in (
            (import_cli, ["synthetic-nonexistent-run"], "import_failed"),
            (search_cli, ["query", "synthetic"], "retrieval_failed"),
        ):
            monkeypatch.setattr(module, "get_settings", lambda: settings)
            monkeypatch.setattr(module, "storage_client", forbidden_storage)
            assert module.main(args) == 1
            error = capsys.readouterr().err
            assert json.loads(error) == {"success": False, "error": code}
            assert "postgresql" not in error and "password" not in error
        with owner.begin() as connection:
            migration(connection)
            migration(connection)
            after = connection.execute(
                text("SELECT to_jsonb(v) FROM source_versions v WHERE id=:id"), {"id": version}
            ).scalar_one()
            assert after.pop("storage_format") == "legacy-v1"
            assert after.pop("manifest_sha256") is None
            assert after == before
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
        assert database_health(app)["migration"] == BASELINE_REVISION
    finally:
        app.dispose()
        owner.dispose()

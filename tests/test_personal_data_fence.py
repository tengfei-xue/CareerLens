"""Real PostgreSQL owner-write serialization; erasure cutoff is synthetic only."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from cr_core.database import database_health
from cr_core.profile import get_profile
from cr_core.tenancy import workspace_session
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_memory_storage import add_fact, memory_upgrade
from test_personal_export import profile
from test_roles import new_identity

pytestmark = pytest.mark.integration


def context(connection, identity):
    connection.execute(
        text("SELECT set_config('cr.workspace_id',:w,true),set_config('cr.actor_id',:u,true)"),
        {"w": str(identity.workspace_id), "u": str(identity.actor_id)},
    )


def test_read_only_inventory_does_not_create_fence_but_writer_does(db):
    owner, other = new_identity(db), new_identity(db)
    params = {"w": owner.workspace_id, "u": owner.actor_id}
    assert get_profile(db.app, owner) == {"revision": 0, "content": None}
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM personal_data_fences WHERE workspace_id=:w AND owner_id=:u"
                ),
                params,
            )
            == 0
        )
    profile(db, owner)
    with workspace_session(db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM personal_data_fences")) == 1
        assert session.scalar(text("SELECT last_erased_at FROM personal_data_fences")) is None
    with workspace_session(db.app, other, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM personal_data_fences")) == 0
    for statement in (
        "DELETE FROM personal_data_fences",
        "UPDATE personal_data_fences SET last_erased_at=clock_timestamp()",
        "INSERT INTO personal_data_fences(workspace_id,owner_id) VALUES (:w,:u)",
    ):
        with pytest.raises(DBAPIError) as denied:
            with workspace_session(db.app, owner) as session:
                session.execute(text(statement), params)
        assert denied.value.orig.sqlstate == "42501"
    assert database_health(db.app)["model_consent"] == "ok"


def test_writer_blocks_erasure_row_lock_and_different_owner_remains_available(db):
    owner, other = new_identity(db), new_identity(db)
    profile(db, owner)
    profile(db, other)
    independent = create_engine(db.app.url, hide_parameters=True)
    try:
        with workspace_session(db.app, owner):
            with db.owner.connect() as eraser:
                with pytest.raises(DBAPIError) as blocked:
                    with eraser.begin():
                        eraser.execute(text("SET LOCAL lock_timeout='150ms'"))
                        eraser.execute(
                            text(
                                "SELECT 1 FROM personal_data_fences WHERE workspace_id=:w AND owner_id=:u FOR UPDATE"
                            ),
                            {"w": owner.workspace_id, "u": owner.actor_id},
                        )
                assert blocked.value.orig.sqlstate == "55P03"
            with workspace_session(independent, other) as session:
                assert session.scalar(text("SELECT 1")) == 1
    finally:
        independent.dispose()
    assert get_profile(db.app, other)["revision"] == 1


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_old_transaction_cannot_repopulate_content_after_erasure(db, isolation):
    owner = new_identity(db)
    profile(db, owner)
    app = create_engine(db.app.url, hide_parameters=True, isolation_level=isolation)
    try:
        with app.connect() as stale:
            transaction = stale.begin()
            context(stale, owner)
            stale.scalar(text("SELECT count(*) FROM profile_versions"))
            with db.owner.begin() as eraser:
                eraser.execute(
                    text(
                        "UPDATE personal_data_fences SET last_erased_at=clock_timestamp() WHERE workspace_id=:w AND owner_id=:u"
                    ),
                    {"w": owner.workspace_id, "u": owner.actor_id},
                )
            with pytest.raises(DBAPIError) as rejected:
                stale.execute(text("UPDATE user_preferences SET revision=revision+1"))
            assert rejected.value.orig.sqlstate == "40001"
            transaction.rollback()
        profile(db, owner, 1)
        assert get_profile(db.app, owner)["revision"] == 2
    finally:
        app.dispose()


def test_concurrent_writers_share_fence_without_serializing_each_other(db):
    owner = new_identity(db)
    profile(db, owner)
    engine = create_engine(db.app.url, hide_parameters=True, pool_size=2, max_overflow=0)

    def writer():
        with workspace_session(engine, owner) as session:
            return session.scalar(text("SELECT 1"))

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with workspace_session(engine, owner):
                # reason=verify shared writer locks; dependency=concurrent writer;
                # timeout=4s; poll=future notification; critical_path=true; fallback=fail.
                assert pool.submit(writer).result(timeout=4) == 1
    finally:
        engine.dispose()


def test_optional_memory_installs_gate_without_altering_public_contract(db):
    from test_memory_storage import core_manifest

    with db.owner.begin() as connection:
        before = core_manifest(connection)
        memory_upgrade(connection)
        assert before == core_manifest(connection)
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM pg_trigger WHERE tgrelid='cr_memory.facts'::regclass AND tgname='personal_data_write_fence' AND tgenabled='O'"
                )
            )
            == 1
        )
    owner = new_identity(db)
    add_fact(db, owner)
    with workspace_session(db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM personal_data_fences")) == 1
    assert database_health(db.app)["model_consent"] == "ok"


@pytest.mark.parametrize(
    "tamper",
    [
        "ALTER TABLE profile_versions DISABLE TRIGGER personal_data_write_fence",
        "ALTER TABLE personal_data_fences NO FORCE ROW LEVEL SECURITY",
        "GRANT UPDATE ON personal_data_fences TO cr_app",
        "ALTER ROLE cr_personal_data_executor LOGIN",
        "GRANT cr_personal_data_executor TO cr_app",
    ],
)
def test_readiness_detects_gate_acl_and_executor_drift(db, tamper):
    with db.owner.connect() as connection:
        transaction = connection.begin()
        try:
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is True
            connection.exec_driver_sql(tamper)
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is False
        finally:
            transaction.rollback()


@pytest.mark.parametrize(
    "tamper",
    [
        "ALTER TABLE cr_memory.facts DISABLE TRIGGER personal_data_write_fence",
        "DROP TRIGGER personal_data_write_fence ON cr_memory.facts",
        "ALTER TABLE cr_memory.facts ENABLE REPLICA TRIGGER personal_data_write_fence",
        "CREATE OR REPLACE TRIGGER personal_data_write_fence BEFORE UPDATE ON cr_memory.facts "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.cr_personal_data_write_guard()",
    ],
)
def test_installed_memory_missing_write_protection_fails_startup(db, tamper):
    with db.owner.begin() as connection:
        memory_upgrade(connection)
    with db.owner.connect() as connection:
        transaction = connection.begin()
        try:
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is True
            connection.exec_driver_sql(tamper)
            assert connection.scalar(text("SELECT cr_personal_data_ready()")) is False
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is False
        finally:
            transaction.rollback()
    # Also test the real cr_app startup boundary against committed drift.
    with db.owner.begin() as connection:
        connection.exec_driver_sql(tamper)
    try:
        with pytest.raises(RuntimeError, match="Model consent schema or role is not ready"):
            database_health(db.app)
    finally:
        with db.owner.begin() as connection:
            connection.exec_driver_sql("""
                DROP TRIGGER IF EXISTS personal_data_write_fence ON cr_memory.facts;
                CREATE TRIGGER personal_data_write_fence
                    BEFORE INSERT OR UPDATE OR DELETE ON cr_memory.facts
                    FOR EACH STATEMENT EXECUTE FUNCTION public.cr_personal_data_write_guard();
            """)
    assert database_health(db.app)["model_consent"] == "ok"


def test_memory_before_core_fence_upgrade_installs_protection(db):
    from pathlib import Path
    from unittest.mock import patch
    from uuid import uuid4

    from alembic import command
    from alembic.config import Config
    from test_database import migration

    database = "cr_memory_fence_upgrade_" + uuid4().hex[:12]
    provisioner = create_engine(db.owner.url, isolation_level="AUTOCOMMIT")
    try:
        with provisioner.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        provisioner.dispose()
    owner = create_engine(db.owner.url.set(database=database), hide_parameters=True)
    app = create_engine(db.app.url.set(database=database), hide_parameters=True)
    try:
        with owner.begin() as connection:
            migration(connection, "0036_audit_upgrade_session")
            config = Config(str(Path(__file__).resolve().parents[1] / "memory-alembic.ini"))
            config.attributes["connection"] = connection
            # The historical Memory runner accepted its contemporary core head.
            # Current env.py deliberately requires today's head; adapt only that
            # test-time version constant, leaving old DDL and readiness intact.
            with patch("cr_core.database.BASELINE_REVISION", "0036_audit_upgrade_session"):
                command.upgrade(config, "memory_0001")
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_trigger WHERE tgrelid='cr_memory.facts'::regclass "
                        "AND tgname='personal_data_write_fence'"
                    )
                )
                == 0
            )
            migration(connection)
            assert connection.scalar(text("SELECT cr_personal_data_ready()")) is True
            memory_upgrade(connection)
        assert database_health(app)["model_consent"] == "ok"
    finally:
        app.dispose()
        owner.dispose()

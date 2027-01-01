"""Real PostgreSQL/RLS tests. Creates a new retained database; never uses live data."""

import os
import re
import socket
import subprocess
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from cr_core.config import Settings
from cr_core.database import BASELINE_REVISION, create_db_engine, database_health
from cr_core.models import Base, Chunk, ChunkEmbedding, EmbeddingModel, Source, SourceVersion
from cr_core.tenancy import WorkspaceContext, require_application_role, workspace_session
from psycopg import sql as pg_sql
from sqlalchemy import create_engine, insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm.exc import StaleDataError

pytestmark = pytest.mark.integration


def migration(connection, target="head"):
    from scripts.bootstrap_database import ensure_legacy_provisioner

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["connection"] = connection
    ensure_legacy_provisioner(connection, config, target)
    command.upgrade(config, target)


def _assert_expected_test_cluster(conn, data_directory: str, port: int) -> None:
    identity = (
        conn.execute(
            text(
                "SELECT inet_server_addr()::text AS address, inet_server_port() AS port, "
                "current_setting('data_directory') AS data_directory"
            )
        )
        .mappings()
        .one()
    )
    address = str(identity["address"]).split("/")[0]
    if (
        address != "127.0.0.1"
        or int(identity["port"]) != port
        or Path(identity["data_directory"]).resolve() != Path(data_directory).resolve()
    ):
        raise RuntimeError("db_test_admin_url does not target the expected isolated cluster")


def _sync_existing_application_password(conn, password: str) -> None:
    if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname='cr_app'")).scalar():
        conn.connection.driver_connection.execute(
            pg_sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(
                pg_sql.Identifier("cr_app"), pg_sql.Literal(password)
            )
        )


def _drop_failed_test_database(admin_url, database: str, data_directory: str, port: int) -> None:
    if not re.fullmatch(r"cr_s1b2_test_[0-9a-f]{12}", database):
        raise RuntimeError("refusing to drop a database outside the isolated test naming scheme")
    cleanup = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with cleanup.connect() as conn:
            _assert_expected_test_cluster(conn, data_directory, port)
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": database}
            ).scalar()
            if exists:
                conn.exec_driver_sql(f'DROP DATABASE "{database}" WITH (FORCE)')
    finally:
        cleanup.dispose()


def test_database_fixture_password_sync_uses_safe_sql_composition():
    class Result:
        def scalar(self):
            return 1

    class RawConnection:
        statement = None

        def execute(self, statement):
            self.statement = statement

    raw = RawConnection()

    class Connection:
        connection = SimpleNamespace(driver_connection=raw)

        def execute(self, statement):
            return Result()

    _sync_existing_application_password(Connection(), "fixture-only-value")
    assert isinstance(raw.statement, pg_sql.Composed)
    assert [type(part) for part in raw.statement._obj] == [
        pg_sql.SQL,
        pg_sql.Identifier,
        pg_sql.SQL,
        pg_sql.Literal,
    ]
    assert raw.statement._obj[1]._obj == ("cr_app",)
    assert raw.statement._obj[3]._obj == "fixture-only-value"


def test_database_fixture_rejects_nonmatching_cluster_identity(tmp_path):
    identity = {
        "address": "127.0.0.1/32",
        "port": 54341,
        "data_directory": str(tmp_path / "other-cluster"),
    }

    class Result:
        def mappings(self):
            return self

        def one(self):
            return identity

    class Connection:
        def execute(self, statement):
            return Result()

    with pytest.raises(RuntimeError, match="expected isolated cluster"):
        _assert_expected_test_cluster(Connection(), str(tmp_path / "expected"), 54341)
    identity["data_directory"] = str(tmp_path / "expected")
    identity["port"] = 5432
    with pytest.raises(RuntimeError, match="expected isolated cluster"):
        _assert_expected_test_cluster(Connection(), str(tmp_path / "expected"), 54341)


def test_database_fixture_compares_remote_posix_data_directory_without_host_resolution():
    class Result:
        def mappings(self):
            return self

        def one(self):
            return {
                "address": "127.0.0.1/32",
                "port": 54341,
                "data_directory": "/var/lib/postgresql/data",
            }

    class Connection:
        def execute(self, _statement):
            return Result()

    _assert_expected_test_cluster(Connection(), "/var/lib/postgresql/data", 54341)


def test_database_fixture_drops_only_its_random_database(monkeypatch, tmp_path):
    statements = []

    class Result:
        def scalar(self):
            return 1

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute(self, statement, params=None):
            if "inet_server_addr" in str(statement):
                return IdentityResult()
            assert params == {"name": "cr_s1b2_test_012345abcdef"}
            return Result()

        def exec_driver_sql(self, statement):
            statements.append(statement)

    class Engine:
        def connect(self):
            return Connection()

        def dispose(self):
            pass

    class IdentityResult:
        def mappings(self):
            return self

        def one(self):
            return {
                "address": "127.0.0.1",
                "port": 54341,
                "data_directory": str(tmp_path),
            }

    monkeypatch.setattr("test_database.create_engine", lambda *_args, **_kwargs: Engine())
    _drop_failed_test_database(
        make_url("postgresql://postgres@127.0.0.1:54341/postgres"),
        "cr_s1b2_test_012345abcdef",
        str(tmp_path),
        54341,
    )
    assert statements == ['DROP DATABASE "cr_s1b2_test_012345abcdef" WITH (FORCE)']


def test_database_fixture_refuses_drop_outside_random_database_name(monkeypatch, tmp_path):
    def unexpected_engine(*_args, **_kwargs):
        pytest.fail("must reject the name before opening a database connection")

    monkeypatch.setattr("test_database.create_engine", unexpected_engine)
    with pytest.raises(RuntimeError, match="isolated test naming scheme"):
        _drop_failed_test_database(
            make_url("postgresql://postgres@127.0.0.1:54341/postgres"),
            "shared_database",
            str(tmp_path),
            54341,
        )


def new_building_version(db, session=None):
    values = dict(
        id=uuid4(),
        workspace_id=db.a.w,
        source_id=db.a.s,
        content_hash=uuid4().hex * 2,
        object_key="synthetic/new-build",
        parser_version="test-1",
        index_config_version="test-1",
        index_status="indexing",
    )
    if session is None:
        with workspace_session(db.app, db.a.context) as own:
            own.execute(insert(SourceVersion).values(**values))
    else:
        session.execute(insert(SourceVersion).values(**values))
    return values["id"]


def chunk_values(db, version, **overrides):
    return dict(
        dict(
            id=uuid4(),
            workspace_id=db.a.w,
            source_version_id=version,
            ordinal=0,
            text="synthetic content",
            locator_json={"line": 1},
            content_hash="f" * 64,
        ),
        **overrides,
    )


@pytest.fixture(scope="module")
def db():
    admin = os.getenv("db_test_admin_url")
    password = os.getenv("db_test_app_password")
    if not admin:
        pytest.skip("Set db_test_admin_url to an explicit dedicated PostgreSQL administrator")
    if not password:
        pytest.fail(
            "Set db_test_app_password (new random cr_app password or existing test role password)"
        )
    admin_url = make_url(admin).set(drivername="postgresql+psycopg")
    database = "cr_s1b2_test_" + uuid4().hex[:12]
    expected_data_directory = os.getenv("db_test_expected_data_dir")
    provisioner = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    database_created = False
    try:
        with provisioner.connect() as conn:
            if expected_data_directory:
                _assert_expected_test_cluster(conn, expected_data_directory, 54341)
                _sync_existing_application_password(conn, password)
            conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
            database_created = True
    finally:
        provisioner.dispose()
    owner_url = admin_url.set(database=database)
    owner = create_engine(owner_url, hide_parameters=True)
    app_url = owner_url.set(username="cr_app", password=password)
    # A single pooled physical connection makes reuse tests deterministic.
    app = None
    fixture_completed = False
    try:
        with owner.begin() as conn:
            assert (
                conn.execute(
                    text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")
                ).scalar()
                == 0
            )
            migration(conn, "0002_workspace_sources")
            migration(conn, "0002_workspace_sources")
        import runpy

        bootstrap = runpy.run_path(
            str(Path(__file__).resolve().parents[1] / "scripts/bootstrap_database.py")
        )["bootstrap"]
        settings = Settings(
            _env_file=None,
            database_url=app_url.render_as_string(hide_password=False),
            migration_database_url=owner_url.render_as_string(hide_password=False),
            redis_url="redis://127.0.0.1:1",
            minio_endpoint="http://127.0.0.1:1",
            minio_access_key="synthetic",
            minio_secret_key="synthetic",
        )
        bootstrap(settings)
        app = create_db_engine(settings, pool_size=1, max_overflow=0)
        identities = []
        with owner.begin() as conn:
            for _ in range(2):
                w, u, s, v, c = (uuid4() for _ in range(5))
                conn.execute(
                    text(
                        "INSERT INTO users(id,issuer,external_subject) VALUES (:u,'https://synthetic.invalid',:subject)"
                    ),
                    {"u": u, "subject": str(u)},
                )
                conn.execute(
                    text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic')"), {"w": w}
                )
                conn.execute(
                    text(
                        "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
                    ),
                    {"id": uuid4(), "w": w, "u": u},
                )
                conn.execute(
                    insert(Source).values(
                        id=s,
                        workspace_id=w,
                        owner_id=u,
                        kind="personal_file",
                        canonical_uri="synthetic://same-per-space",
                    )
                )
                conn.execute(
                    insert(SourceVersion).values(
                        id=v,
                        workspace_id=w,
                        source_id=s,
                        content_hash="a" * 64,
                        object_key=f"{w}/synthetic",
                        parser_version="test-1",
                        index_config_version="test-1",
                        index_status="indexing",
                    )
                )
                conn.execute(
                    insert(Chunk).values(
                        id=c,
                        workspace_id=w,
                        source_version_id=v,
                        ordinal=0,
                        text="合成资料😀\r\nPostgreSQL",
                        tokenized_text="合成 资料 PostgreSQL",
                        locator_json={
                            "path": "合成.md",
                            "line_start": 1,
                            "line_end": 2,
                            "char_start": 0,
                            "char_end": 20,
                        },
                        content_hash="b" * 64,
                    )
                )
                conn.execute(
                    text("UPDATE source_versions SET index_status='ready' WHERE id=:version"),
                    {"version": v},
                )
                conn.execute(
                    text("UPDATE sources SET active_version_id=:version WHERE id=:source"),
                    {"version": v, "source": s},
                )
                identities.append(
                    SimpleNamespace(w=w, u=u, s=s, v=v, c=c, context=WorkspaceContext(w, u))
                )
        # Repeat the complete upgrade after fixture writes to verify idempotence.
        bootstrap(settings)
        bootstrap(settings)
        with owner.begin() as conn:
            migration(conn)
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
            assert diff == [], diff
            assert (
                conn.execute(
                    text("SELECT count(*) FROM source_versions WHERE published_at IS NOT NULL")
                ).scalar_one()
                == 2
            )
        yield SimpleNamespace(
            owner=owner, app=app, a=identities[0], b=identities[1], database=database
        )
        fixture_completed = True
    finally:
        if app is not None:
            app.dispose()
        owner.dispose()
        if (
            database_created
            and not fixture_completed
            and expected_data_directory
            and os.getenv("db_test_drop_on_failure") == "1"
        ):
            _drop_failed_test_database(admin_url, database, expected_data_directory, 54341)


def test_empty_upgrade_repeat_and_metadata(db):
    with db.owner.begin() as conn:
        migration(conn)
        assert conn.scalar(text("SELECT public.cr_model_consent_ready()")) is True
        assert (
            conn.scalar(
                text("SELECT to_regprocedure('public.cr_dispatch_targets(integer)') IS NOT NULL")
            )
            is True
        )
        assert (
            conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == BASELINE_REVISION
        )
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
    assert database_health(db.app)["migration"] == BASELINE_REVISION


def test_application_readiness_accepts_migrated_database(db, tmp_path):
    from cr_api.main import create_app
    from fastapi.testclient import TestClient

    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=os.getenv("CR_REDIS_URL", "redis://127.0.0.1:1"),
        recovery_key_file=tmp_path / "recovery-keys.json",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "service": "cr-api"}


def _probe_health(port, path):
    try:
        with urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
            return response.status, response.read().decode("utf-8")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except (URLError, TimeoutError, OSError) as exc:
        return None, str(exc)


def _await_health(process, port, path, deadline):
    last = "no request"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"API exited with code {process.returncode} before {path}")
        status, body = _probe_health(port, path)
        if status == 200:
            return body
        last = f"HTTP {status}: {body[:200]}" if status is not None else body
        time.sleep(0.1)
    raise AssertionError(f"{path} did not become ready: {last}")


def _start_api_process(db, directory, port):
    log_path = directory / "uvicorn.log"
    environment = os.environ.copy()
    environment.update(
        {
            "database_url": db.app.url.render_as_string(hide_password=False),
            "redis_url": os.getenv("CR_REDIS_URL", "redis://127.0.0.1:1"),
            "recovery_key_file": str(directory / "recovery-keys.json"),
            "minio_endpoint": "http://127.0.0.1:1",
            "minio_access_key": "synthetic",
            "minio_secret_key": "synthetic",
        }
    )
    log = log_path.open("wb")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "cr_api.main:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    return process, log, log_path


def _stop_api_process(process, log):
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    finally:
        log.close()


def test_application_process_becomes_ready_with_migrated_database(db, tmp_path):
    password = db.app.url.password or ""
    for attempt in range(3):
        directory = tmp_path / f"cold-start-{attempt}"
        directory.mkdir()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        started = time.monotonic()
        process, log, log_path = _start_api_process(db, directory, port)
        failure = None
        phases = []
        try:
            live = _await_health(process, port, "/health/live", started + 30)
            phases.append(f"live={time.monotonic() - started:.2f}s")
            assert live == '{"status":"ok","service":"cr-api"}'
            ready = _await_health(process, port, "/health/ready", started + 30)
            phases.append(f"ready={time.monotonic() - started:.2f}s")
            assert ready == '{"status":"ready","service":"cr-api"}'
        except AssertionError as exc:
            failure = exc
        finally:
            _stop_api_process(process, log)
        if failure is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
            if password:
                tail = tail.replace(password, "***")
            pytest.fail(
                f"cold start {attempt + 1} failed after "
                f"{time.monotonic() - started:.2f}s ({', '.join(phases) or 'no phase'}): "
                f"{failure}\nuvicorn log:\n{tail}"
            )


def test_dispatch_targets_include_pending_workspace(db):
    from cr_core.research.tasks import create_task
    from cr_worker.dispatcher import discover_targets

    create_task(db.app, db.b.context, "synthetic dispatch discovery")
    assert db.b.context in discover_targets(db.app)


def test_dispatch_target_function_bounds_both_cursor_pages(db):
    with db.owner.connect() as connection:
        definition = connection.scalar(
            text(
                "SELECT pg_get_functiondef('public.cr_dispatch_targets_next(integer)'::regprocedure)"
            )
        )
    assert "LIMIT target_cap" in definition
    assert "LIMIT greatest(1,target_cap-emitted)" in definition


def test_dispatch_cursor_reaches_targets_after_first_two_hundred(db):
    from cr_core.research.tasks import create_task
    from cr_worker.dispatcher import discover_targets

    actor = UUID(int=0xCA57_0000_0000_0000_0000_0000_0000_0000)
    generated = []
    with db.owner.begin() as conn:
        conn.execute(
            text("INSERT INTO users(id,issuer,external_subject) VALUES (:u,'synthetic',:s)"),
            {"u": actor, "s": str(actor)},
        )
        for ordinal in range(205):
            workspace = UUID(int=0xCA57_0000_0000_0000_0000_0000_0000_1000 + ordinal)
            conn.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic cursor')"),
                {"w": workspace},
            )
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) "
                    "VALUES (:id,:w,:u,'owner')"
                ),
                {"id": uuid4(), "w": workspace, "u": actor},
            )
            generated.append(WorkspaceContext(workspace, actor))
        conn.execute(
            text(
                "UPDATE dispatcher_work_cursor SET workspace_id=NULL,actor_id=NULL WHERE singleton"
            )
        )
    for identity in generated:
        create_task(db.app, identity, "synthetic fair cursor")

    first = discover_targets(db.app, limit=200)
    second = discover_targets(db.app, limit=200)
    assert len(first) == 200
    assert generated[-1] not in first
    assert generated[-1] in second
    assert set(generated).issubset(set(first) | set(second))


def test_dispatch_discovery_excludes_future_outbox_until_deliverable(db):
    from cr_core.research.tasks import create_task
    from cr_worker.dispatcher import discover_targets

    workspace, actor = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text("INSERT INTO users(id,issuer,external_subject) VALUES (:u,'synthetic',:s)"),
            {"u": actor, "s": str(actor)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic delayed outbox')"),
            {"w": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": workspace, "u": actor},
        )
        conn.execute(
            text(
                "UPDATE dispatcher_work_cursor SET workspace_id=NULL,actor_id=NULL WHERE singleton"
            )
        )
    identity = WorkspaceContext(workspace, actor)
    task = create_task(db.app, identity, "synthetic delayed dispatch")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET next_attempt_at=now()+interval '1 hour' "
                "WHERE run_id=:run"
            ),
            {"run": task.run_id},
        )
    assert identity not in discover_targets(db.app, limit=200)

    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_outbox_events SET next_attempt_at=now() WHERE run_id=:run"),
            {"run": task.run_id},
        )
    assert identity in discover_targets(db.app, limit=200)


def test_ledger_executor_can_validate_saved_preparation_answers(db):
    with db.owner.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE cr_model_ledger_executor")
        assert conn.exec_driver_sql(
            "SELECT public.cr_task_user_question_batch_valid('[]'::jsonb, '[]'::jsonb), "
            "public.cr_task_user_question_followups('[]'::jsonb, '[]'::jsonb, 2)"
        ).one() == (False, [])


def test_application_login_and_rls_catalog(db):
    with db.app.connect() as conn:
        require_application_role(conn)
        assert conn.execute(text("SELECT current_user,session_user")).one() == ("cr_app", "cr_app")
        rows = conn.execute(
            text(
                "SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('users','workspaces','memberships','sources','source_versions',"
                "'chunks','profile_versions','role_versions','saved_resources','user_preferences')"
            )
        ).all()
        assert len(rows) == 10 and all(r[1] and r[2] for r in rows)
        receipt = conn.execute(
            text(
                "SELECT relrowsecurity,relforcerowsecurity,"
                "has_table_privilege('cr_app','personal_deletion_receipts','SELECT'),"
                "has_table_privilege('cr_app','personal_deletion_receipts','INSERT'),"
                "has_table_privilege('cr_app','personal_deletion_receipts','UPDATE') "
                "FROM pg_class WHERE relname='personal_deletion_receipts'"
            )
        ).one()
        assert receipt == (True, True, True, False, False)
    with db.owner.connect() as conn, pytest.raises(RuntimeError):
        require_application_role(conn)


def test_own_workspace_and_locator_roundtrip(db):
    for identity in (db.a, db.b):
        with workspace_session(db.app, identity.context) as session:
            assert session.scalars(select(Source.id)).all() == [identity.s]
            assert session.scalars(select(SourceVersion.id)).all() == [identity.v]
            chunk = session.get(Chunk, identity.c)
            assert chunk.locator_json["path"] == "合成.md" and "😀\r\n" in chunk.text
            assert (
                session.execute(
                    text(
                        "SELECT count(*) FROM chunks WHERE tsvector @@ to_tsquery('simple','postgresql')"
                    )
                ).scalar()
                == 1
            )
            assert session.execute(text("SELECT id FROM users")).scalars().all() == [identity.u]
            assert session.execute(
                text("SELECT workspace_id FROM memberships")
            ).scalars().all() == [identity.w]


def test_own_create_update_and_delete(db):
    with workspace_session(db.app, db.a.context) as session:
        source = Source(workspace_id=db.a.w, kind="web")
        session.add(source)
        session.flush()
        source.status = "active"
        session.flush()
        assert source.version == 2
        assert (
            session.execute(text("DELETE FROM sources WHERE id=:id"), {"id": source.id}).rowcount
            == 1
        )


@pytest.mark.parametrize("status", ["invalid", ""])
def test_source_version_status_constraint(db, status):
    with pytest.raises(IntegrityError) as exc, workspace_session(db.app, db.a.context) as session:
        session.execute(
            insert(SourceVersion).values(
                id=uuid4(),
                workspace_id=db.a.w,
                source_id=db.a.s,
                content_hash="f" * 64,
                object_key="synthetic",
                parser_version="test-1",
                index_config_version="test-1",
                index_status=status,
            )
        )
    assert exc.value.orig.sqlstate == "23514"


@pytest.mark.parametrize(
    "table,key",
    [
        ("workspaces", "w"),
        ("memberships", "w"),
        ("sources", "s"),
        ("source_versions", "v"),
        ("chunks", "c"),
    ],
)
def test_cross_workspace_read_update_delete(db, table, key):
    column = "workspace_id" if table == "memberships" else "id"
    with workspace_session(db.app, db.a.context) as session:
        params = {"id": getattr(db.b, key)}
        assert (
            session.execute(
                text(f"SELECT count(*) FROM {table} WHERE {column}=:id"), params
            ).scalar()
            == 0
        )
        if table in {"sources", "source_versions", "chunks"}:
            update_column = {
                "sources": "status",
                "source_versions": "index_status",
                "chunks": "text",
            }[table]
            assert (
                session.execute(
                    text(f"UPDATE {table} SET {update_column}={update_column} WHERE {column}=:id"),
                    params,
                ).rowcount
                == 0
            )
            assert (
                session.execute(text(f"DELETE FROM {table} WHERE {column}=:id"), params).rowcount
                == 0
            )


def test_missing_context_is_fail_closed(db):
    with db.app.begin() as conn:
        for table in ("users", "workspaces", "memberships", "sources", "source_versions", "chunks"):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
        assert conn.execute(text("UPDATE sources SET status='disabled'")).rowcount == 0
        assert conn.execute(text("DELETE FROM sources")).rowcount == 0
    with pytest.raises(DBAPIError) as exc, db.app.begin() as conn:
        conn.execute(insert(Source).values(id=uuid4(), workspace_id=db.a.w, kind="web"))
    assert exc.value.orig.sqlstate == "42501"


@pytest.mark.parametrize(
    "setting,value", [("cr.actor_id", "actor"), ("cr.workspace_id", "workspace")]
)
def test_partial_context_is_fail_closed(db, setting, value):
    with db.app.begin() as conn:
        conn.execute(
            text("SELECT set_config(:setting,:value,true)"),
            {"setting": setting, "value": str(db.a.u if value == "actor" else db.a.w)},
        )
        for table in ("users", "workspaces", "memberships", "sources", "source_versions", "chunks"):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


def test_membership_required_and_disabled_identity_rejected(db):
    for context in (WorkspaceContext(db.b.w, db.a.u), WorkspaceContext(db.a.w, uuid4())):
        with pytest.raises(PermissionError), workspace_session(db.app, context):
            pytest.fail("Unauthorized workspace context accepted")
    for table, column, value in (
        ("memberships", "user_id", db.a.u),
        ("users", "id", db.a.u),
        ("workspaces", "id", db.a.w),
    ):
        bad_status = "revoked" if table == "memberships" else "disabled"
        with db.owner.begin() as conn:
            conn.execute(
                text(f"UPDATE {table} SET status=:status WHERE {column}=:id"),
                {"status": bad_status, "id": value},
            )
        try:
            with pytest.raises(PermissionError), workspace_session(db.app, db.a.context):
                pytest.fail("Inactive identity accepted")
        finally:
            with db.owner.begin() as conn:
                conn.execute(
                    text(f"UPDATE {table} SET status='active' WHERE {column}=:id"), {"id": value}
                )


def test_private_source_versions_and_chunks_are_owner_scoped(db):
    assert database_health(db.app)["model_consent"] == "ok"
    other_actor = uuid4()
    with db.owner.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) VALUES (:id,'https://synthetic.invalid',:subject)"
            ),
            {"id": other_actor, "subject": str(other_actor)},
        )
        connection.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:workspace,:actor,'member')"
            ),
            {"id": uuid4(), "workspace": db.a.w, "actor": other_actor},
        )

    private_source, shared_source = uuid4(), uuid4()
    private_version, shared_version = uuid4(), uuid4()
    private_chunk, shared_chunk = uuid4(), uuid4()
    embedding_model = "embedding-v1:" + "e" * 64
    with workspace_session(db.app, db.a.context) as session:
        session.add(
            EmbeddingModel(
                workspace_id=db.a.w,
                id=embedding_model,
                dimension=4096,
                config_json={"dimension": "4096"},
            )
        )
        session.execute(
            text("""
                INSERT INTO sources(id,workspace_id,owner_id,kind,canonical_uri,access_scope)
                VALUES (:id,:workspace,:owner,'personal_file','synthetic://private','private')
            """),
            {"id": private_source, "workspace": db.a.w, "owner": db.a.u},
        )
        session.execute(
            text("""
                INSERT INTO sources(id,workspace_id,owner_id,kind,canonical_uri,access_scope)
                VALUES (:id,:workspace,NULL,'repository','https://example.invalid/shared','workspace')
            """),
            {"id": shared_source, "workspace": db.a.w},
        )
        for source_id, version_id, content_hash, chunk_id in (
            (private_source, private_version, "a" * 64, private_chunk),
            (shared_source, shared_version, "b" * 64, shared_chunk),
        ):
            session.execute(
                text("""
                    INSERT INTO source_versions(
                        id,workspace_id,source_id,content_hash,object_key,parser_version,
                        index_config_version,index_status
                    ) VALUES (:id,:workspace,:source,:hash,:object_key,'test-v1','test-v1','indexing')
                """),
                {
                    "id": version_id,
                    "workspace": db.a.w,
                    "source": source_id,
                    "hash": content_hash,
                    "object_key": f"synthetic/{version_id}",
                },
            )
            session.execute(
                text("""
                    INSERT INTO chunks(id,workspace_id,source_version_id,ordinal,text,locator_json,content_hash)
                    VALUES (:id,:workspace,:version,0,'synthetic chunk',CAST(:locator AS jsonb),:hash)
                """),
                {
                    "id": chunk_id,
                    "workspace": db.a.w,
                    "version": version_id,
                    "hash": content_hash,
                    "locator": '{"line":1}',
                },
            )
        private_embedding_version = SourceVersion(
            id=uuid4(),
            workspace_id=db.a.w,
            source_id=private_source,
            content_hash="c" * 64,
            object_key="synthetic/private-embedding",
            parser_version="test-v1",
            index_config_version="markdown-hybrid-v1:test",
            embedding_model_id=embedding_model,
            index_status="indexing",
        )
        session.add(private_embedding_version)
        session.flush()
        private_embedding_chunk = Chunk(
            id=uuid4(),
            workspace_id=db.a.w,
            source_version_id=private_embedding_version.id,
            ordinal=0,
            text="private embedding content",
            locator_json={"line": 2},
            content_hash="d" * 64,
        )
        session.add(private_embedding_chunk)
        session.flush()
        session.add(
            ChunkEmbedding(
                workspace_id=db.a.w,
                chunk_id=private_embedding_chunk.id,
                source_version_id=private_embedding_version.id,
                model_id=embedding_model,
                vector=[1.0, *([0.0] * 4095)],
                windows_json=[{"start": 0, "end": 1}],
            )
        )

    for executor in ("cr_model_ledger_executor", "cr_model_publish_executor"):
        for actor, expected_count in ((db.a.u, 1), (other_actor, 0)):
            with db.owner.begin() as connection:
                connection.exec_driver_sql(f"SET LOCAL ROLE {executor}")
                connection.execute(
                    text(
                        "SELECT set_config('cr.workspace_id',:workspace,true),"
                        "set_config('cr.actor_id',:actor,true)"
                    ),
                    {"workspace": str(db.a.w), "actor": str(actor)},
                )
                for table, private_id in (
                    ("sources", private_source),
                    ("source_versions", private_version),
                    ("chunks", private_chunk),
                ):
                    assert (
                        connection.scalar(
                            text(f"SELECT count(*) FROM {table} WHERE id=:id"), {"id": private_id}
                        )
                        == expected_count
                    )
    with workspace_session(db.app, db.a.context, read_only=True) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM chunk_embeddings WHERE chunk_id=:id"),
                {"id": private_embedding_chunk.id},
            )
            == 1
        )

    other_private_source = uuid4()
    with db.owner.begin() as connection:
        connection.execute(
            insert(Source).values(
                id=other_private_source,
                workspace_id=db.a.w,
                owner_id=other_actor,
                kind="personal_file",
                canonical_uri="synthetic://private",
                access_scope="private",
            )
        )
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(
                insert(Source).values(
                    id=uuid4(),
                    workspace_id=db.a.w,
                    owner_id=db.a.u,
                    kind="personal_file",
                    canonical_uri="synthetic://private",
                    access_scope="private",
                )
            )

    other_context = WorkspaceContext(db.a.w, other_actor)
    for table, key, private_id, shared_id in (
        ("sources", "id", private_source, shared_source),
        ("source_versions", "id", private_version, shared_version),
        ("chunks", "id", private_chunk, shared_chunk),
    ):
        with workspace_session(db.app, db.a.context, read_only=True) as session:
            assert (
                session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE {key}=:id"), {"id": private_id}
                )
                == 1
            )
            assert (
                session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE {key}=:id"), {"id": shared_id}
                )
                == 1
            )
        with workspace_session(db.app, other_context, read_only=True) as session:
            assert (
                session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE {key}=:id"), {"id": private_id}
                )
                == 0
            )
            assert (
                session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE {key}=:id"), {"id": shared_id}
                )
                == 1
            )

    with workspace_session(db.app, other_context, read_only=True) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM chunk_embeddings WHERE chunk_id=:id"),
                {"id": private_embedding_chunk.id},
            )
            == 0
        )

    with pytest.raises(DBAPIError), workspace_session(db.app, other_context) as session:
        session.execute(
            text("""
                INSERT INTO sources(id,workspace_id,owner_id,kind,canonical_uri,access_scope)
                VALUES (:id,:workspace,:owner,'personal_file','synthetic://forged','private')
            """),
            {"id": uuid4(), "workspace": db.a.w, "owner": db.a.u},
        )


def test_private_source_cannot_be_made_workspace_visible(db):
    with (
        pytest.raises(DBAPIError, match="source ownership and visibility are immutable"),
        workspace_session(db.app, db.a.context) as session,
    ):
        session.execute(
            text("UPDATE sources SET access_scope='workspace' WHERE id=:id"),
            {"id": db.a.s},
        )


def test_cross_workspace_insert_and_workspace_move_denied(db):
    for statement in (
        insert(Source).values(id=uuid4(), workspace_id=db.b.w, kind="web"),
        text("UPDATE sources SET workspace_id=:other WHERE id=:id"),
    ):
        with pytest.raises(DBAPIError) as exc, workspace_session(db.app, db.a.context) as session:
            session.execute(statement, {"other": db.b.w, "id": db.a.s})
        # A composite active-version FK can reject a workspace move before RLS.
        assert exc.value.orig.sqlstate in {"42501", "23503"}


@pytest.mark.parametrize(
    "case", ["cross_source", "cross_chunk", "wrong_active_source", "cross_active"]
)
def test_composite_foreign_keys(db, case):
    # 0067 owner-scope RLS can reject a cross-workspace row (ProgrammingError,
    # 42501) before the composite FK (IntegrityError, 23503) is evaluated.
    with (
        pytest.raises((IntegrityError, ProgrammingError)) as exc,
        workspace_session(db.app, db.a.context) as session,
    ):
        if case == "cross_source":
            session.execute(
                insert(SourceVersion).values(
                    id=uuid4(),
                    workspace_id=db.a.w,
                    source_id=db.b.s,
                    content_hash="c" * 64,
                    object_key="synthetic",
                    parser_version="v1",
                    index_config_version="v1",
                )
            )
        elif case == "cross_chunk":
            session.execute(
                insert(Chunk).values(
                    id=uuid4(),
                    workspace_id=db.a.w,
                    source_version_id=db.b.v,
                    ordinal=1,
                    text="synthetic",
                    locator_json={"path": "test"},
                    content_hash="d" * 64,
                )
            )
        else:
            target = db.a.s
            version = db.b.v
            if case == "wrong_active_source":
                target = uuid4()
                session.execute(insert(Source).values(id=target, workspace_id=db.a.w, kind="web"))
                version = db.a.v
            session.execute(
                text("UPDATE sources SET active_version_id=:v WHERE id=:s"),
                {"v": version, "s": target},
            )
    assert exc.value.orig.sqlstate in {"42501", "23503"}


@pytest.mark.parametrize(
    "case", ["source_uri", "version_hash", "chunk_ordinal", "identity", "membership"]
)
def test_unique_constraints(db, case):
    with pytest.raises(IntegrityError) as exc:
        if case in {"identity", "membership"}:
            with db.owner.begin() as conn:
                if case == "identity":
                    conn.execute(
                        text(
                            "INSERT INTO users(id,issuer,external_subject) VALUES (:id,'https://synthetic.invalid',:subject)"
                        ),
                        {"id": uuid4(), "subject": str(db.a.u)},
                    )
                else:
                    conn.execute(
                        text(
                            "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
                        ),
                        {"id": uuid4(), "w": db.a.w, "u": db.a.u},
                    )
        else:
            with workspace_session(db.app, db.a.context) as session:
                if case == "source_uri":
                    session.execute(
                        insert(Source).values(
                            id=uuid4(),
                            workspace_id=db.a.w,
                            kind="web",
                            canonical_uri="synthetic://same-per-space",
                        )
                    )
                elif case == "version_hash":
                    session.execute(
                        insert(SourceVersion).values(
                            id=uuid4(),
                            workspace_id=db.a.w,
                            source_id=db.a.s,
                            content_hash="a" * 64,
                            object_key="synthetic",
                            parser_version="test-1",
                            index_config_version="test-1",
                        )
                    )
                else:
                    version = new_building_version(db, session)
                    session.execute(insert(Chunk).values(**chunk_values(db, version)))
                    session.execute(
                        insert(Chunk).values(
                            id=uuid4(),
                            workspace_id=db.a.w,
                            source_version_id=version,
                            ordinal=0,
                            text="synthetic",
                            locator_json={"path": "test"},
                            content_hash="d" * 64,
                        )
                    )
    assert exc.value.orig.sqlstate == "23505"


@pytest.mark.parametrize(
    "field,value",
    [
        ("kind", "invalid"),
        ("status", "invalid"),
        ("version", 0),
        ("access_scope", "public"),
        ("canonical_uri", ""),
    ],
)
def test_source_checks(db, field, value):
    values = dict(id=uuid4(), workspace_id=db.a.w, kind="web")
    values[field] = value
    with pytest.raises(IntegrityError) as exc, workspace_session(db.app, db.a.context) as session:
        session.execute(insert(Source).values(**values))
    assert exc.value.orig.sqlstate == "23514"


@pytest.mark.parametrize(
    "field,value",
    [
        ("ordinal", -1),
        ("locator_json", {}),
        ("locator_json", []),
        ("content_hash", "invalid"),
        ("text", ""),
    ],
)
def test_chunk_checks(db, field, value):
    version = new_building_version(db)
    values = dict(
        id=uuid4(),
        workspace_id=db.a.w,
        source_version_id=version,
        ordinal=1,
        text="synthetic",
        locator_json={"path": "test"},
        content_hash="c" * 64,
    )
    values[field] = value
    with pytest.raises(IntegrityError) as exc, workspace_session(db.app, db.a.context) as session:
        session.execute(insert(Chunk).values(**values))
    assert exc.value.orig.sqlstate == "23514"


def test_immutable_source_content_and_new_version(db):
    for statement in (
        "UPDATE source_versions SET object_key='rewritten' WHERE id=:id",
        "UPDATE chunks SET text='rewritten' WHERE id=:id",
    ):
        with (
            pytest.raises(IntegrityError) as exc,
            workspace_session(db.app, db.a.context) as session,
        ):
            session.execute(
                text(statement), {"id": db.a.v if "source_versions" in statement else db.a.c}
            )
        assert exc.value.orig.sqlstate == "23514"
    with workspace_session(db.app, db.a.context) as session:
        new = SourceVersion(
            workspace_id=db.a.w,
            source_id=db.a.s,
            content_hash="e" * 64,
            object_key="synthetic/new",
            parser_version="test-1",
            index_config_version="test-1",
            index_status="ready",
        )
        session.add(new)
        session.flush()
        source = session.get(Source, db.a.s)
        before = source.version
        source.active_version_id = new.id
        session.flush()
        session.refresh(source)
        assert source.version == before + 1
        assert session.get(Chunk, db.a.c).source_version_id == db.a.v


def test_optimistic_version_rejects_stale_write(db):
    with workspace_session(db.app, db.a.context) as session:
        source = session.get(Source, db.a.s)
        session.expunge(source)
    with workspace_session(db.app, db.a.context) as session:
        current = session.get(Source, db.a.s)
        current.status = "active"
    source.status = "disabled"
    with pytest.raises(StaleDataError), workspace_session(db.app, db.a.context) as session:
        session.add(source)


def test_index_status_optimistic_lock_and_utc_timestamp(db):
    version = new_building_version(db)
    with workspace_session(db.app, db.a.context) as session:
        original = session.get(SourceVersion, version)
        assert original.created_at.utcoffset().total_seconds() == 0
        session.expunge(original)
    with workspace_session(db.app, db.a.context) as session:
        current = session.get(SourceVersion, version)
        before = current.version
        current.index_status = "pending"
        session.flush()
        session.refresh(current)
        assert current.version == before + 1
        assert current.updated_at >= current.created_at
    original.index_status = "failed"
    with pytest.raises(StaleDataError), workspace_session(db.app, db.a.context) as session:
        session.add(original)


@pytest.mark.parametrize("exit_mode", ["commit", "exception", "integrity", "savepoint"])
def test_pooled_context_cleared_after_every_transaction(db, exit_mode):
    class SyntheticRollback(Exception):
        pass

    pid = None
    try:
        with workspace_session(db.app, db.a.context) as session:
            pid = session.execute(text("SELECT pg_backend_pid()")).scalar()
            if exit_mode == "exception":
                raise SyntheticRollback()
            if exit_mode == "integrity":
                session.execute(
                    insert(Source).values(id=uuid4(), workspace_id=db.a.w, kind="invalid")
                )
            if exit_mode == "savepoint":
                session.rollback()
                assert session.execute(text("SELECT cr_workspace_id()")).scalar() == db.a.w
                session.commit()
                assert session.execute(text("SELECT cr_workspace_id()")).scalar() == db.a.w
    except (SyntheticRollback, IntegrityError):
        assert exit_mode in {"exception", "integrity"}
    with db.app.begin() as conn:
        assert conn.execute(text("SELECT pg_backend_pid()")).scalar() == pid
        assert conn.execute(text("SELECT cr_workspace_id(),cr_actor_id()")).one() == (None, None)
        assert conn.execute(text("SELECT count(*) FROM sources")).scalar() == 0
    with workspace_session(db.app, db.b.context) as session:
        assert session.scalars(select(Source.workspace_id)).all() == [db.b.w]


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE sources DISABLE ROW LEVEL SECURITY",
        "TRUNCATE sources CASCADE",
        "CREATE TABLE public.unauthorized(id int)",
        "CREATE TEMP TABLE unauthorized(id int)",
        "INSERT INTO workspaces(id,name) VALUES (gen_random_uuid(),'unauthorized')",
        "UPDATE memberships SET role='owner'",
        "DELETE FROM users",
        "SET ROLE migration_admin",
    ],
)
def test_application_cannot_escalate_or_administer_identity(db, statement):
    if statement == "SET ROLE migration_admin":
        statement = "SET ROLE " + db.app.dialect.identifier_preparer.quote(db.owner.url.username)
    with pytest.raises(DBAPIError) as exc, db.app.begin() as conn:
        conn.execute(text(statement))
    assert exc.value.orig.sqlstate == "42501"


def test_diagnostics_remain_usable_without_tenant(db):
    check = uuid4()
    with db.app.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO infrastructure_checks(id,status,attempts) VALUES (:id,'succeeded',1)"
            ),
            {"id": check},
        )
        assert (
            conn.execute(
                text("SELECT attempts FROM infrastructure_checks WHERE id=:id"), {"id": check}
            ).scalar()
            == 1
        )


def test_build_publish_and_new_parse_version(db):
    version = new_building_version(db)
    values = chunk_values(db, version)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(insert(Chunk).values(**values))
        session.execute(text("DELETE FROM chunks WHERE id=:id"), {"id": values["id"]})
        session.execute(insert(Chunk).values(**dict(values, text="corrected before publication")))
        session.execute(
            text("UPDATE source_versions SET index_status='ready' WHERE id=:id"), {"id": version}
        )
        sealed = session.get(SourceVersion, version)
        assert sealed.published_at is not None
        assert session.get(Chunk, values["id"]).text == "corrected before publication"
    next_version = new_building_version(db)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(insert(Chunk).values(**chunk_values(db, next_version)))
        session.execute(
            text("UPDATE source_versions SET index_status='ready' WHERE id=:id"),
            {"id": next_version},
        )
        assert session.get(SourceVersion, version).published_at == sealed.published_at


@pytest.mark.parametrize(
    "operation",
    [
        "append",
        "update",
        "delete_recreate",
        "delete_version",
        "pending",
        "indexing",
        "failed",
        "clear_seal",
        "forge_seal",
    ],
)
def test_published_content_cannot_be_rewritten(db, operation):
    with pytest.raises(IntegrityError) as exc, workspace_session(db.app, db.a.context) as session:
        if operation == "append":
            session.execute(insert(Chunk).values(**chunk_values(db, db.a.v, ordinal=99)))
        elif operation == "update":
            session.execute(text("UPDATE chunks SET text='rewritten' WHERE id=:id"), {"id": db.a.c})
        elif operation == "delete_recreate":
            session.execute(text("DELETE FROM chunks WHERE id=:id"), {"id": db.a.c})
            session.execute(insert(Chunk).values(**chunk_values(db, db.a.v, id=db.a.c)))
        elif operation == "delete_version":
            session.execute(text("DELETE FROM source_versions WHERE id=:id"), {"id": db.a.v})
        elif operation in {"clear_seal", "forge_seal"}:
            value = "NULL" if operation == "clear_seal" else "clock_timestamp()"
            session.execute(
                text(f"UPDATE source_versions SET published_at={value} WHERE id=:id"),
                {"id": db.a.v},
            )
        else:
            session.execute(
                text("UPDATE source_versions SET index_status=:status WHERE id=:id"),
                {"id": db.a.v, "status": operation},
            )
    assert exc.value.orig.sqlstate == "23514"
    with workspace_session(db.app, db.a.context) as session:
        assert session.get(Chunk, db.a.c).text == "合成资料😀\r\nPostgreSQL"


def test_activation_requires_publication_and_deletion_is_terminal(db):
    version = new_building_version(db)
    with pytest.raises(IntegrityError) as exc, workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("UPDATE sources SET active_version_id=:v WHERE id=:s"), {"v": version, "s": db.a.s}
        )
    assert exc.value.orig.sqlstate == "23514"
    with workspace_session(db.app, db.a.context) as session:
        session.execute(insert(Chunk).values(**chunk_values(db, version)))
        session.execute(
            text("UPDATE source_versions SET index_status='ready' WHERE id=:v"), {"v": version}
        )
        session.execute(
            text("UPDATE sources SET active_version_id=:v WHERE id=:s"), {"v": version, "s": db.a.s}
        )
    with pytest.raises(IntegrityError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("UPDATE source_versions SET index_status='deleted' WHERE id=:v"), {"v": version}
        )
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("UPDATE sources SET active_version_id=NULL WHERE id=:s"), {"s": db.a.s}
        )
        session.execute(
            text("UPDATE source_versions SET index_status='deleted' WHERE id=:v"), {"v": version}
        )
    for sql in [
        "UPDATE source_versions SET index_status='ready' WHERE id=:v",
        "DELETE FROM source_versions WHERE id=:v",
        "DELETE FROM chunks WHERE source_version_id=:v",
    ]:
        with pytest.raises(IntegrityError), workspace_session(db.app, db.a.context) as session:
            session.execute(text(sql), {"v": version})
    # Even the migration owner cannot accidentally purge sealed content with normal DML.
    with pytest.raises(IntegrityError), db.owner.begin() as conn:
        conn.execute(text("DELETE FROM chunks WHERE source_version_id=:v"), {"v": version})


@pytest.mark.parametrize("first", ["writer", "publisher"])
@pytest.mark.parametrize("write", ["insert", "delete"])
@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_publication_serializes_with_chunk_writers(db, first, write, isolation):
    version = new_building_version(db)
    values = chunk_values(db, version)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(insert(Chunk).values(**values))
    # Independent application connections; no administrator bypass for either participant.
    other = create_engine(db.app.url, hide_parameters=True, isolation_level=isolation)
    blocker_pid = None

    def action(session, role):
        if role == "publisher":
            session.execute(
                text("UPDATE source_versions SET index_status='ready' WHERE id=:v"), {"v": version}
            )
        elif write == "insert":
            session.execute(insert(Chunk).values(**chunk_values(db, version, ordinal=1)))
        else:
            session.execute(text("DELETE FROM chunks WHERE id=:id"), {"id": values["id"]})

    def contender():
        try:
            with workspace_session(other, db.a.context) as session:
                session.execute(text("SET LOCAL statement_timeout='8s'"))
                action(session, "publisher" if first == "writer" else "writer")
            return "committed"
        except DBAPIError as exc:
            return exc.orig.sqlstate

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with workspace_session(db.app, db.a.context) as session:
                blocker_pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                action(session, first)
                future = pool.submit(contender)
                deadline = time.monotonic() + 4
                blocked = False
                while time.monotonic() < deadline:
                    with db.owner.connect() as observer:
                        blocked = observer.execute(
                            text(
                                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                                "WHERE :pid=ANY(pg_blocking_pids(pid)))"
                            ),
                            {"pid": blocker_pid},
                        ).scalar_one()
                    if blocked:
                        break
                    time.sleep(0.02)
                assert blocked, "contender did not wait on the parent version row"
                assert not future.done()
            rejected = "40001" if isolation == "REPEATABLE READ" else "23514"
            assert future.result(timeout=9) == ("committed" if first == "writer" else rejected)
        with workspace_session(db.app, db.a.context) as session:
            assert session.get(SourceVersion, version).published_at is not None
            count = session.execute(
                text("SELECT count(*) FROM chunks WHERE source_version_id=:v"), {"v": version}
            ).scalar_one()
            expected = (2 if write == "insert" else 0) if first == "writer" else 1
            assert count == expected
    finally:
        other.dispose()


def published_activation_pair(db):
    source, version = uuid4(), uuid4()
    with workspace_session(db.app, db.a.context) as session:
        session.execute(insert(Source).values(id=source, workspace_id=db.a.w, kind="web"))
        session.execute(
            insert(SourceVersion).values(
                id=version,
                workspace_id=db.a.w,
                source_id=source,
                content_hash=uuid4().hex * 2,
                object_key="synthetic/activation",
                parser_version="test-1",
                index_config_version="test-1",
                index_status="ready",
            )
        )
    return {"s": source, "v": version}


def activation_action(session, operation, pair):
    if operation == "activate":
        session.execute(text("UPDATE sources SET active_version_id=:v WHERE id=:s"), pair)
    else:
        session.execute(text("UPDATE source_versions SET index_status='deleted' WHERE id=:v"), pair)


def assert_fresh_activation_invariant(db, pair, active):
    # A separate transaction, after both participants have committed/rolled back.
    with workspace_session(db.app, db.a.context) as session:
        pointer, status, published, workspace, source = session.execute(
            text(
                "SELECT s.active_version_id,v.index_status,v.published_at,v.workspace_id,v.source_id "
                "FROM sources s JOIN source_versions v ON v.id=:v WHERE s.id=:s"
            ),
            pair,
        ).one()
        assert workspace == db.a.w and source == pair["s"] and published is not None
        assert pointer == (pair["v"] if active else None)
        assert status == ("ready" if active else "deleted")
        assert not session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM sources s JOIN source_versions v "
                "ON v.id=s.active_version_id WHERE v.index_status <> 'ready' "
                "OR v.published_at IS NULL OR v.workspace_id <> s.workspace_id OR v.source_id <> s.id)"
            )
        ).scalar_one()


def wait_for_activation_lock(db, blocker, waiter):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        with db.owner.connect() as observer:
            if observer.execute(
                text("SELECT :blocker=ANY(pg_blocking_pids(:waiter))"),
                {"blocker": blocker, "waiter": waiter},
            ).scalar_one():
                return
        time.sleep(0.02)
    pytest.fail("expected participant did not block on the other participant's row lock")


def test_repeatable_read_old_snapshot_cannot_tombstone_newly_active_version(db):
    pair = published_activation_pair(db)
    stale = create_engine(db.app.url, hide_parameters=True, isolation_level="REPEATABLE READ")
    try:
        with pytest.raises(DBAPIError) as exc, workspace_session(stale, db.a.context) as session:
            assert (
                session.execute(
                    text("SELECT active_version_id FROM sources WHERE id=:s"), pair
                ).scalar_one()
                is None
            )
            with workspace_session(db.app, db.a.context) as activator:
                activation_action(activator, "activate", pair)
            # The reader still sees inactive in the original snapshot.
            assert (
                session.execute(
                    text("SELECT active_version_id FROM sources WHERE id=:s"), pair
                ).scalar_one()
                is None
            )
            activation_action(session, "tombstone", pair)
        assert exc.value.orig.sqlstate == "40001"
        assert_fresh_activation_invariant(db, pair, active=True)
    finally:
        stale.dispose()


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
@pytest.mark.parametrize("first", ["activate", "tombstone"])
def test_activation_and_tombstone_serialize(db, isolation, first):
    pair = published_activation_pair(db)
    participants = create_engine(
        db.app.url, hide_parameters=True, isolation_level=isolation, pool_size=2, max_overflow=0
    )
    contender_pid = Future()

    def contender():
        try:
            with workspace_session(participants, db.a.context) as session:
                session.execute(text("SET LOCAL statement_timeout='8s'"))
                contender_pid.set_result(
                    session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                )
                activation_action(session, "tombstone" if first == "activate" else "activate", pair)
            return "committed"
        except DBAPIError as exc:
            return exc.orig.sqlstate

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with workspace_session(participants, db.a.context) as session:
                blocker = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                activation_action(session, first, pair)
                result = pool.submit(contender)
                wait_for_activation_lock(db, blocker, contender_pid.result(timeout=4))
                assert not result.done()
            assert result.result(timeout=9) == (
                "40001" if isolation == "REPEATABLE READ" else "23514"
            )
        assert_fresh_activation_invariant(db, pair, active=first == "activate")
    finally:
        participants.dispose()


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_deactivation_then_tombstone_still_commits(db, isolation):
    pair = published_activation_pair(db)
    engine = create_engine(db.app.url, hide_parameters=True, isolation_level=isolation)
    try:
        with workspace_session(engine, db.a.context) as session:
            activation_action(session, "activate", pair)
        with workspace_session(engine, db.a.context) as session:
            session.execute(text("UPDATE sources SET active_version_id=NULL WHERE id=:s"), pair)
            activation_action(session, "tombstone", pair)
        assert_fresh_activation_invariant(db, pair, active=False)
    finally:
        engine.dispose()


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_activation_tombstone_deadlock_is_rolled_back_and_surfaced(db, isolation):
    pair = published_activation_pair(db)
    participants = create_engine(
        db.app.url, hide_parameters=True, isolation_level=isolation, pool_size=2, max_overflow=0
    )
    contender_pid = Future()

    def tombstoner():
        try:
            with workspace_session(participants, db.a.context) as session:
                session.execute(text("SET LOCAL statement_timeout='10s'"))
                contender_pid.set_result(
                    session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                )
                activation_action(session, "tombstone", pair)
            return "committed"
        except DBAPIError as exc:
            return exc.orig.sqlstate

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                with workspace_session(participants, db.a.context) as session:
                    session.execute(text("SET LOCAL statement_timeout='10s'"))
                    blocker = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                    # Source -> version versus the tombstoner's version -> source.
                    session.execute(text("SELECT id FROM sources WHERE id=:s FOR UPDATE"), pair)
                    result = pool.submit(tombstoner)
                    wait_for_activation_lock(db, blocker, contender_pid.result(timeout=4))
                    assert not result.done()
                    activation_action(session, "activate", pair)
                activation_result = "committed"
            except DBAPIError as exc:
                activation_result = exc.orig.sqlstate
            tombstone_result = result.result(timeout=11)
        assert sorted([activation_result, tombstone_result]) == ["40P01", "committed"]
        assert_fresh_activation_invariant(db, pair, active=activation_result == "committed")
    finally:
        participants.dispose()


def test_dispatcher_retires_terminal_orphaned_initial_outbox(db):
    from cr_core.research.tasks import create_task
    from cr_worker.dispatcher import discover_targets, run_dispatch_loop

    workspace, actor = UUID(int=1), UUID(int=2)
    identity = WorkspaceContext(workspace, actor)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:actor,'synthetic','orphan-dispatcher-user')"
            ),
            {"actor": actor},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:workspace,'orphan dispatcher')"),
            {"workspace": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:workspace,:actor,'owner')"
            ),
            {"id": uuid4(), "workspace": workspace, "actor": actor},
        )
        conn.execute(
            text(
                "UPDATE dispatcher_work_cursor SET workspace_id=NULL,actor_id=NULL WHERE singleton"
            )
        )
    task = create_task(db.app, identity, "synthetic terminal orphan")
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_tasks SET status='failed' WHERE id=:task"),
            {"task": task.task_id},
        )
        conn.execute(
            text("UPDATE research_runs SET status='failed' WHERE id=:run"),
            {"run": task.run_id},
        )

    assert discover_targets(db.app, limit=1) == (identity,)

    class StopAfterRetirement:
        def is_set(self):
            with db.owner.connect() as conn:
                return bool(
                    conn.scalar(
                        text(
                            "SELECT published_at IS NOT NULL FROM research_outbox_events "
                            "WHERE run_id=:run"
                        ),
                        {"run": task.run_id},
                    )
                )

        def wait(self, timeout):
            pytest.fail(f"orphan cleanup did not complete during dispatch: {timeout}")

    run_dispatch_loop(
        db.app,
        (),
        "synthetic-dispatcher",
        lambda _: None,
        StopAfterRetirement(),
        enable_recovery=True,
        refresh_targets=lambda: discover_targets(db.app, limit=1),
    )

    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT published_at FROM research_outbox_events WHERE run_id=:run"),
                {"run": task.run_id},
            )
            is not None
        )


def test_dispatch_cursor_pages_cover_more_than_six_hundred_targets(db):
    from cr_core.research.tasks import create_task
    from cr_worker.dispatcher import discover_targets

    actor = UUID(int=0xCA58_0000_0000_0000_0000_0000_0000_0000)
    generated = []
    with db.owner.begin() as conn:
        conn.execute(
            text("INSERT INTO users(id,issuer,external_subject) VALUES (:u,'synthetic',:s)"),
            {"u": actor, "s": str(actor)},
        )
        for ordinal in range(620):
            workspace = UUID(int=0xCA58_0000_0000_0000_0000_0000_0000_1000 + ordinal)
            conn.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic scale cursor')"),
                {"w": workspace},
            )
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) "
                    "VALUES (:id,:w,:u,'owner')"
                ),
                {"id": uuid4(), "w": workspace, "u": actor},
            )
            generated.append(WorkspaceContext(workspace, actor))
        conn.execute(
            text(
                "UPDATE dispatcher_work_cursor SET workspace_id=NULL,actor_id=NULL WHERE singleton"
            )
        )
    for identity in generated:
        create_task(db.app, identity, "synthetic scale cursor")

    pages = []
    durations = []
    for _ in range(4):
        started = time.perf_counter()
        page = discover_targets(db.app, limit=200)
        durations.append(time.perf_counter() - started)
        pages.append(page)
    assert [len(page) for page in pages] == [200, 200, 200, 200]
    assert all(len(set(page)) == len(page) for page in pages)
    assert set(generated).issubset(set().union(*pages))
    assert max(durations) < 3.5
    print("dispatcher_scale_page_seconds=" + ",".join(f"{duration:.6f}" for duration in durations))

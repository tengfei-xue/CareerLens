"""Real PostgreSQL/cr_app publication tests with explicitly synthetic source/S3 data.

The in-memory S3 test double is only for deterministic object fault injection. A
separate test exercises the real boto3 client against a synthetic local HTTP service.
Never represents successful upstream acquisition or production MinIO validation.
"""

import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from cr_core.config import Settings
from cr_core.models import Chunk, Source, SourceVersion
from cr_core.sources.acquire import acquisition_version, validate_url
from cr_core.sources.import_cli import main as import_main
from cr_core.sources.markdown import MarkdownConfig, MarkdownLocator, chunk_markdown, restore_quote
from cr_core.sources.publication import PublicationError, SnapshotObjects, publish_bundle
from cr_core.sources.snapshot import (
    AcquisitionConfig,
    Snapshot,
    SnapshotMetadata,
    SourceError,
    save_snapshot,
    sha256,
)
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import create_engine, event, func, select, text, update
from sqlalchemy.exc import DBAPIError, OperationalError
from test_database import db as db  # Reuse real, retained, randomized test DB provisioning.

pytestmark = pytest.mark.integration
SYNTHETIC_TEXT = "\n\n        \n# 合成😀\r\n重复段落\n重复段落\r\n末尾无换行"


class SyntheticS3:
    """Test-only overwritable FS-like storage; never a real MinIO validation."""

    def __init__(self, engine=None):
        self.data = {}
        self.puts = []
        self.gets = []
        self.fail_put = None
        self.corrupt_read = False
        self.ambiguous_put = False
        self.closed = False
        self.engine = engine

    def put_object(self, *, Bucket, Key, Body, ContentType):
        if self.engine is not None:
            assert self.engine.pool.checkedout() == 0, "S3 operation inside DB transaction"
        assert Key.startswith("sources/") and not Key.startswith("infrastructure-checks/")
        self.puts.append(Key)
        if self.fail_put == len(self.puts):
            if self.ambiguous_put:
                self.data[Key] = Body
                raise TimeoutError("synthetic lost PUT acknowledgement")
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")
        self.data[Key] = Body
        return {}

    def get_object(self, *, Bucket, Key):
        if self.engine is not None:
            assert self.engine.pool.checkedout() == 0, "S3 operation inside DB transaction"
        self.gets.append(Key)
        return {"Body": io.BytesIO(b"corrupted" if self.corrupt_read else self.data[Key])}

    def close(self):
        self.closed = True


@pytest.fixture
def artifact(tmp_path):
    def create(
        content=SYNTHETIC_TEXT,
        *,
        path=None,
        commit="a" * 40,
        max_chars=8,
        fetched_at=None,
        repository="langchain-ai/langgraph",
    ):
        # Fake full-length SHA is deliberately labelled synthetic, never fetched.
        url = (
            f"https://raw.githubusercontent.com/{repository}/{commit}/{path or uuid4().hex + '.md'}"
        )
        identity = validate_url(url)
        raw = content.encode()
        snapshot = Snapshot(
            raw=raw,
            metadata=SnapshotMetadata(
                source=identity,
                request_url=url,
                final_url=url,
                fetched_at=fetched_at or datetime(2026, 10, 20, tzinfo=UTC),
                content_sha256=sha256(raw),
                byte_count=len(raw),
                acquisition=AcquisitionConfig(version=acquisition_version(identity)),
            ),
        )
        bundle = chunk_markdown(snapshot, MarkdownConfig(max_chars=max_chars))
        run = save_snapshot(snapshot, tmp_path)
        (run / "chunks.json").write_text(bundle.model_dump_json(), encoding="utf-8")
        (run / "verification.json").write_text('{"success": true}', encoding="utf-8")
        return run, snapshot, bundle

    return create


def counts(db, context):
    with workspace_session(db.app, context) as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (Source, SourceVersion, Chunk)
        )


def test_publish_roundtrip_seal_activation_and_locator(db, artifact, record_testsuite_property):
    record_testsuite_property("publication_test_database", db.database)
    record_testsuite_property("publication_runtime_login", "cr_app (real LOGIN, no SET ROLE)")
    run, snapshot, bundle = artifact()
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic-private-bucket")
    result = publish_bundle(run, db.app, db.a.context, objects)
    assert not result.reused and result.retained_prefix is None
    assert result.chunk_count == len([c for c in bundle.chunks if not c.text.isspace()])
    manifest = json.loads(client.data[result.object_key])
    assert client.data[manifest["raw_key"]] == snapshot.raw
    assert manifest["snapshot"]["acquisition"]["version"] == "github-raw-markdown-v2"
    assert manifest["omitted_whitespace_ordinals"]
    with workspace_session(db.app, db.a.context) as session:
        assert session.execute(text("SELECT current_user,session_user")).one() == (
            "cr_app",
            "cr_app",
        )
        source = session.get(Source, result.source_id)
        version = session.get(SourceVersion, result.source_version_id)
        assert source.active_version_id == version.id and source.status == "active"
        assert version.index_status == "ready" and version.published_at is not None
        assert version.content_hash == snapshot.metadata.content_sha256
        assert version.commit_sha == snapshot.metadata.source.commit_sha
        assert version.fetched_at == snapshot.metadata.fetched_at
        assert version.object_key == result.object_key
        assert version.storage_format == result.storage_format == "sha256-v1"
        assert (
            version.manifest_sha256
            == result.manifest_sha256
            == sha256(client.data[result.object_key])
        )
        rows = session.scalars(
            select(Chunk).where(Chunk.source_version_id == version.id).order_by(Chunk.ordinal)
        ).all()
        for row in rows:
            locator = MarkdownLocator.model_validate_json(json.dumps(row.locator_json))
            assert restore_quote(snapshot, locator, row.text) == row.text
            assert row.ordinal == bundle.chunks[row.ordinal].ordinal
            assert row.content_hash == locator.chunk_sha256
        row_id = rows[0].id
    # New business rows have the same immutable DB enforcement as prior schema tests.
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, db.a.context) as session:
            session.execute(update(Chunk).where(Chunk.id == row_id).values(text="changed"))
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                update(SourceVersion)
                .where(SourceVersion.id == result.source_version_id)
                .values(object_key="changed")
            )


def test_duplicate_reuses_first_metadata_and_does_not_write_objects(db, artifact):
    path = uuid4().hex + ".md"
    run, snapshot, _ = artifact(path=path)
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")
    first = publish_bundle(run, db.app, db.a.context, objects)
    before = counts(db, db.a.context)
    newer, _, _ = artifact(path=path, fetched_at=snapshot.metadata.fetched_at + timedelta(hours=1))
    again = publish_bundle(newer, db.app, db.a.context, objects)
    assert again.reused and again.source_version_id == first.source_version_id
    assert len(client.puts) == 3 and counts(db, db.a.context) == before
    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.get(SourceVersion, first.source_version_id).fetched_at
            == snapshot.metadata.fetched_at
        )
    # Missing/corrupted sealed object must fail, never silently rewrite it.
    client.corrupt_read = True
    with pytest.raises(PublicationError, match="object_verification_failed"):
        publish_bundle(run, db.app, db.a.context, objects)
    assert len(client.puts) == 3


def test_same_file_new_commit_or_chunk_config_creates_new_version(db, artifact):
    path = uuid4().hex + ".md"
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")
    results = [
        publish_bundle(
            artifact(path=path, commit=commit, max_chars=size)[0], db.app, db.a.context, objects
        )
        for commit, size in [("a" * 40, 8), ("b" * 40, 8), ("b" * 40, 12)]
    ]
    assert len({r.source_id for r in results}) == 1
    assert len({r.source_version_id for r in results}) == 3
    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.get(Source, results[0].source_id).active_version_id
            == results[-1].source_version_id
        )
        assert session.get(SourceVersion, results[0].source_version_id).index_status == "ready"
    # Reimporting the old version does not reactivate it or move historical quotes.
    old = publish_bundle(artifact(path=path)[0], db.app, db.a.context, objects)
    assert old.reused
    with workspace_session(db.app, db.a.context) as session:
        assert session.get(Source, old.source_id).active_version_id == results[-1].source_version_id


def test_workspace_isolation_and_no_storage_before_authorization(db, artifact):
    run, _, _ = artifact()
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")
    wrong = WorkspaceContext(db.b.w, db.a.u)
    with pytest.raises(PermissionError):
        publish_bundle(run, db.app, wrong, objects)
    assert not client.puts and not client.gets
    with pytest.raises(RuntimeError, match="restricted cr_app"):
        publish_bundle(run, db.owner, db.a.context, objects)
    assert not client.puts
    a = publish_bundle(run, db.app, db.a.context, objects)
    b = publish_bundle(run, db.app, db.b.context, objects)
    assert a.source_id != b.source_id and a.object_key != b.object_key
    with workspace_session(db.app, db.b.context) as session:
        assert session.get(Source, a.source_id) is None
        assert session.get(SourceVersion, a.source_version_id) is None
        assert not session.scalars(
            select(Chunk).where(Chunk.source_version_id == a.source_version_id)
        ).all()
    with pytest.raises(PublicationError, match="object_key_mismatch"):
        objects.verify(db.b.context, a.object_reference, *artifact()[1:])


@pytest.mark.parametrize("part", ["snapshot.bin", "chunks.json"])
def test_rechecks_artifacts_instead_of_success_flag(db, artifact, part):
    run, _, _ = artifact()
    (run / part).write_bytes(b"tampered")
    client = SyntheticS3(db.app)
    with pytest.raises((SourceError, ValueError)):
        publish_bundle(run, db.app, db.a.context, SnapshotObjects(client, "synthetic"))
    assert not client.puts


@pytest.mark.parametrize(
    "content,code",
    [
        ("", "empty_or_whitespace_document"),
        (" \r\n\t \n", "empty_or_whitespace_document"),
        ("# text\x00data", "postgres_text_nul_not_supported"),
    ],
)
def test_non_importable_text_rejected_without_alteration(db, artifact, content, code):
    run, snapshot, _ = artifact(content)
    client = SyntheticS3(db.app)
    before = counts(db, db.a.context)
    with pytest.raises(PublicationError, match=code):
        publish_bundle(run, db.app, db.a.context, SnapshotObjects(client, "synthetic"))
    assert not client.puts and counts(db, db.a.context) == before
    assert (run / "snapshot.bin").read_bytes() == snapshot.raw


@pytest.mark.parametrize("fault", ["put", "readback", "ambiguous_put"])
def test_object_failure_never_opens_publication_transaction(db, artifact, fault):
    run, _, _ = artifact()
    before = counts(db, db.a.context)
    client = SyntheticS3(db.app)
    if fault in {"put", "ambiguous_put"}:
        client.fail_put = 2
        client.ambiguous_put = fault == "ambiguous_put"
    else:
        client.corrupt_read = True
    with pytest.raises(PublicationError, match="object_stage_failed") as caught:
        publish_bundle(run, db.app, db.a.context, SnapshotObjects(client, "synthetic"))
    assert caught.value.retained_prefix.startswith(f"sources/{db.a.w}/")
    assert counts(db, db.a.context) == before
    assert client.data  # Partial candidates retained, not mistaken for published objects.


def test_database_failure_after_ready_rolls_back_all_and_retry_uses_new_keys(db, artifact):
    run, _, _ = artifact()
    before = counts(db, db.a.context)
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")

    def fail_activation(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE sources SET"):
            raise RuntimeError("synthetic failure after ready, before activation/commit")

    event.listen(db.app, "before_cursor_execute", fail_activation)
    try:
        with pytest.raises(PublicationError, match="database_publication_failed") as caught:
            publish_bundle(run, db.app, db.a.context, objects)
        prefix = caught.value.retained_prefix
    finally:
        event.remove(db.app, "before_cursor_execute", fail_activation)
    assert counts(db, db.a.context) == before  # Even the ready seal was rolled back.
    assert len(client.data) == 3
    result = publish_bundle(run, db.app, db.a.context, objects)
    assert not result.object_key.startswith(prefix)
    assert len(client.data) == 6


def test_lost_commit_ack_retains_referenced_objects_and_retry_deduplicates(
    db, artifact, monkeypatch
):
    run, _, _ = artifact()
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")
    armed = False
    real_commit = db.app.dialect.do_commit

    def observe_activation(conn, cursor, statement, parameters, context, executemany):
        nonlocal armed
        if statement.startswith("UPDATE sources SET"):
            armed = True

    def commit_then_lose_ack(connection):
        nonlocal armed
        real_commit(connection)
        if armed:
            armed = False
            raise OperationalError(
                "COMMIT", None, RuntimeError("synthetic lost commit acknowledgement")
            )

    event.listen(db.app, "before_cursor_execute", observe_activation)
    monkeypatch.setattr(db.app.dialect, "do_commit", commit_then_lose_ack)
    try:
        with pytest.raises(PublicationError, match="database_publication_failed") as caught:
            publish_bundle(run, db.app, db.a.context, objects)
    finally:
        event.remove(db.app, "before_cursor_execute", observe_activation)
        monkeypatch.setattr(db.app.dialect, "do_commit", real_commit)
    assert len(client.data) == 3
    # The DB really committed. Retrying reads the sealed result without overwriting.
    retry = publish_bundle(run, db.app, db.a.context, objects)
    assert retry.reused and retry.object_key.startswith(caught.value.retained_prefix)
    assert len(client.puts) == 3


@pytest.mark.parametrize("status", ["disabled", "deleted"])
def test_non_importable_source_state_fails_closed(db, artifact, status):
    run, _, _ = artifact()
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")
    result = publish_bundle(run, db.app, db.a.context, objects)
    with workspace_session(db.app, db.a.context) as session:
        source = session.get(Source, result.source_id)
        source.status = status
    with pytest.raises(PublicationError, match="source_not_importable"):
        publish_bundle(run, db.app, db.a.context, objects)
    assert len(client.puts) == 3


def test_deleted_version_not_republished(db, artifact):
    run, _, _ = artifact()
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")
    result = publish_bundle(run, db.app, db.a.context, objects)
    with workspace_session(db.app, db.a.context) as session:
        source = session.get(Source, result.source_id)
        source.active_version_id = None
        session.flush()
        version = session.get(SourceVersion, result.source_version_id)
        version.index_status = "deleted"
    with pytest.raises(PublicationError, match="existing_version_not_ready"):
        publish_bundle(run, db.app, db.a.context, objects)
    assert len(client.puts) == 3


@pytest.mark.parametrize("fail_existing_verification", [False, True])
def test_concurrent_imports_publish_once_and_keep_loser_candidates(
    db, artifact, fail_existing_verification
):
    run, _, _ = artifact()
    # pool_size=1 deliberately shared; these object calls occur after pool release.
    client = SyntheticS3()
    barrier = threading.Barrier(2)

    class ConcurrentObjects(SnapshotObjects):
        def stage(self, *args):
            key = super().stage(*args)
            barrier.wait(timeout=5)
            return key

        def verify(self, *args):
            if fail_existing_verification:
                raise PublicationError("object_verification_failed")
            return super().verify(*args)

    objects = ConcurrentObjects(client, "synthetic")
    before = counts(db, db.a.context)
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(publish_bundle, run, db.app, db.a.context, objects) for _ in range(2)
        ]
        results, errors = [], []
        for future in futures:
            try:
                results.append(future.result(timeout=15))
            except PublicationError as exc:
                errors.append(exc)
    if fail_existing_verification:
        assert len(results) == len(errors) == 1
        assert errors[0].code == "object_verification_failed"
        assert errors[0].retained_prefix and not results[0].object_key.startswith(
            errors[0].retained_prefix
        )
        assert len(client.data) == 6
        return
    assert len({r.source_version_id for r in results}) == 1
    assert sorted(r.reused for r in results) == [False, True]
    loser = next(r for r in results if r.reused)
    assert results[0].object_reference == results[1].object_reference
    assert loser.manifest_sha256 == sha256(client.data[loser.object_key])
    assert loser.retained_prefix and not loser.object_key.startswith(loser.retained_prefix)
    after = counts(db, db.a.context)
    assert after[:2] == (before[0] + 1, before[1] + 1)
    assert len(client.data) == 6


@pytest.mark.parametrize("existing_source", [False, True])
def test_two_backend_publication_race(db, artifact, existing_source, record_testsuite_property):
    """Real lock contention; object bytes are explicitly synthetic, not MinIO."""
    run, snapshot, bundle = artifact()
    if existing_source:
        with workspace_session(db.app, db.a.context) as session:
            session.add(
                Source(
                    workspace_id=db.a.w,
                    access_scope="workspace",
                    kind="repository",
                    canonical_uri=snapshot.metadata.source.repository_uri
                    + "#"
                    + snapshot.metadata.source.path,
                )
            )
    before = counts(db, db.a.context)
    engine = create_engine(db.app.url, pool_size=2, max_overflow=0)
    client = SyntheticS3()
    objects = SnapshotObjects(client, "synthetic")
    barrier = threading.Barrier(2)
    held, release = threading.Event(), threading.Event()
    guard = threading.Lock()
    pids = set()
    winner = []

    def critical(statement):
        return (
            statement.startswith("SELECT sources.") and "FOR UPDATE" in statement
            if existing_source
            else statement.startswith("INSERT INTO sources ")
        )

    def before_sql(conn, cursor, statement, parameters, context, executemany):
        if critical(statement):
            with guard:
                pids.add(conn.connection.driver_connection.info.backend_pid)
            barrier.wait(timeout=5)

    def after_sql(conn, cursor, statement, parameters, context, executemany):
        if critical(statement):
            with guard:
                first = not winner
                if first:
                    winner.append(conn.connection.driver_connection.info.backend_pid)
            if first:
                held.set()
                assert release.wait(timeout=5)

    event.listen(engine, "before_cursor_execute", before_sql)
    event.listen(engine, "after_cursor_execute", after_sql)
    try:
        with ThreadPoolExecutor(2) as pool:
            futures = [
                pool.submit(publish_bundle, run, engine, db.a.context, objects) for _ in range(2)
            ]
            try:
                assert held.wait(timeout=5)
                assert len(pids) == 2
                blocked = False
                deadline = time.monotonic() + 2
                with db.owner.connect() as observer:
                    while time.monotonic() < deadline:
                        blocked = observer.scalar(
                            text(
                                "SELECT EXISTS (SELECT FROM pg_stat_activity "
                                "WHERE pid = ANY(:pids) AND :winner = ANY(pg_blocking_pids(pid)))"
                            ),
                            {"pids": list(pids), "winner": winner[0]},
                        )
                        if blocked:
                            break
                        time.sleep(0.01)
                assert blocked, "second backend never competed for the publication lock"
                record_testsuite_property(
                    f"publication_backend_pids_{existing_source}", sorted(pids)
                )
                record_testsuite_property(f"publication_blocking_pid_{existing_source}", winner[0])
            finally:
                release.set()
            results = [future.result(timeout=10) for future in futures]
    finally:
        release.set()
        engine.dispose()
    assert sorted(r.reused for r in results) == [False, True]
    assert len({r.source_version_id for r in results}) == 1
    loser = next(r for r in results if r.reused)
    assert loser.retained_prefix and not loser.object_key.startswith(loser.retained_prefix)
    assert len(client.data) == 6
    assert sum(k.startswith(loser.retained_prefix) for k in client.data) == 3
    after = counts(db, db.a.context)
    assert after[:2] == (before[0] + (not existing_source), before[1] + 1)
    with workspace_session(db.app, db.a.context) as session:
        source = session.get(Source, loser.source_id)
        version = session.get(SourceVersion, loser.source_version_id)
        assert source.active_version_id == version.id and source.status == "active"
        assert version.index_status == "ready" and version.published_at is not None
        assert version.object_key == loser.object_key
        rows = session.scalars(
            select(Chunk).where(Chunk.source_version_id == version.id).order_by(Chunk.ordinal)
        ).all()
        expected = [c for c in bundle.chunks if c.text and not c.text.isspace()]
        assert len(rows) == loser.chunk_count == len(expected)
        for row, chunk in zip(rows, expected, strict=True):
            assert (row.ordinal, row.text, row.content_hash, row.locator_json) == (
                chunk.ordinal,
                chunk.text,
                chunk.locator.chunk_sha256,
                chunk.locator.model_dump(mode="json"),
            )
            assert restore_quote(snapshot, chunk.locator, row.text) == row.text


def test_real_boto3_wire_roundtrip_with_synthetic_http_s3(artifact):
    # No MinIO, external credentials, policy edits or new dependencies required.
    data, conditional_headers = {}, []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_PUT(self):
            conditional_headers.append(self.headers.get("If-None-Match"))
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path in data:
                self.send_response(412)
            else:
                data[self.path] = body
                self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(data[self.path])))
            self.end_headers()
            self.wfile.write(data[self.path])

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    settings = Settings(
        _env_file=None,
        database_url="postgresql://synthetic",
        redis_url="redis://synthetic",
        minio_endpoint=f"http://127.0.0.1:{server.server_port}",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket="synthetic",
    )
    client = storage_client(settings)
    try:
        _, snapshot, bundle = artifact()
        identity = WorkspaceContext(uuid4(), uuid4())
        objects = SnapshotObjects(client, settings.minio_bucket)
        reference = objects.stage(identity, snapshot, bundle)
        key = reference.object_key
        objects.verify(identity, reference, snapshot, bundle)
        loaded, saved_bundle, config_id = objects.load(identity, reference)
        assert loaded == snapshot and saved_bundle == bundle
        assert config_id == json.loads(data["/synthetic/" + key])["index_config_version"]
        assert conditional_headers == [None, None, None]
        assert len(data) == 3
        # A valid JSON scalar/list is still an invalid manifest, with a safe error.
        data["/synthetic/" + key] = b"[]"
        with pytest.raises(PublicationError, match="object_verification_failed"):
            objects.verify(identity, reference, snapshot, bundle)
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_local_import_cli_with_real_database(db, artifact, monkeypatch, capsys):
    run, _, _ = artifact()
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://synthetic",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket="synthetic",
    )
    client = SyntheticS3()
    monkeypatch.setenv("import_workspace_id", str(db.a.w))
    monkeypatch.setenv("import_actor_id", str(db.a.u))
    monkeypatch.setattr("cr_core.sources.import_cli.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.sources.import_cli.storage_client", lambda _: client)
    assert import_main([str(run), "--keyword-only"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["success"] and not result["reused"] and client.closed
    assert import_main([str(run), "--keyword-only"]) == 0
    assert json.loads(capsys.readouterr().out)["reused"]
    monkeypatch.setenv("import_actor_id", str(db.b.u))
    assert import_main([str(run), "--keyword-only"]) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.err)["error"] == "permission_denied"
    assert len(client.puts) == 3


def test_import_cli_requires_explicit_operator_identity(monkeypatch, capsys):
    monkeypatch.delenv("import_workspace_id", raising=False)
    monkeypatch.delenv("import_actor_id", raising=False)
    assert import_main(["unused-path"]) == 1
    assert json.loads(capsys.readouterr().err) == {"success": False, "error": "import_failed"}


def test_existing_unpublished_version_is_not_resumed_or_overwritten(db, artifact):
    run, snapshot, bundle = artifact()
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic")
    staged = objects.stage(db.a.context, snapshot, bundle)
    key = staged.object_key
    manifest = json.loads(client.data[key])
    source_id, version_id = uuid4(), uuid4()
    with workspace_session(db.app, db.a.context) as session:
        session.add(
            Source(
                id=source_id,
                workspace_id=db.a.w,
                access_scope="workspace",
                kind="repository",
                canonical_uri=snapshot.metadata.source.repository_uri
                + "#"
                + snapshot.metadata.source.path,
            )
        )
        session.flush()
        session.add(
            SourceVersion(
                id=version_id,
                workspace_id=db.a.w,
                source_id=source_id,
                content_hash=snapshot.metadata.content_sha256,
                fetched_at=snapshot.metadata.fetched_at,
                commit_sha=snapshot.metadata.source.commit_sha,
                object_key=key,
                storage_format=staged.storage_format,
                manifest_sha256=staged.manifest_sha256,
                parser_version=bundle.config.parser_version,
                index_config_version=manifest["index_config_version"],
                index_status="indexing",
            )
        )
    with pytest.raises(PublicationError, match="existing_version_not_ready"):
        publish_bundle(run, db.app, db.a.context, objects)
    assert len(client.puts) == 3
    with workspace_session(db.app, db.a.context) as session:
        version = session.get(SourceVersion, version_id)
        assert version.index_status == "indexing" and version.published_at is None
        assert session.get(Source, source_id).active_version_id is None


@pytest.mark.parametrize(
    "failure,expected",
    [
        (TimeoutError(), "object_read_unavailable"),
        (ClientError({"Error": {"Code": "SlowDown"}}, "GetObject"), "object_read_unavailable"),
        (
            ClientError({"ResponseMetadata": {"HTTPStatusCode": 503}}, "GetObject"),
            "object_read_unavailable",
        ),
        (
            ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject"),
            "object_verification_failed",
        ),
        (ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject"), "object_verification_failed"),
    ],
)
def test_blob_storage_transient_failure_is_distinct_from_unverifiable_content(
    db, artifact, monkeypatch, failure, expected
):
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic-private-bucket")
    run, _, _ = artifact()
    published = publish_bundle(run, db.app, db.a.context, objects)

    def fail(**kwargs):
        raise failure

    monkeypatch.setattr(client, "get_object", fail)
    with pytest.raises(PublicationError, match=expected):
        objects.load(db.a.context, published.object_reference)

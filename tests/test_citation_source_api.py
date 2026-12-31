"""HTTP contract for reading the immutable source of an existing report citation."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cr_api import research_routes
from cr_api.main import create_app
from cr_core.models import Chunk, Source
from cr_core.research.report import ReportError, build_deterministic_report, persist_report
from cr_core.research.tasks import claim_run, create_task
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_source_publication import SyntheticS3
from test_source_publication import artifact as artifact


def _published_reference_report(
    db,
    artifact,
    content: str = "citation source quote",
):
    store = SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")
    run, snapshot, _ = artifact(content, max_chars=16_000)
    published = publish_bundle(run, db.app, db.a.context, store)
    with workspace_session(db.app, db.a.context) as session:
        chunk = session.scalars(
            select(Chunk)
            .where(Chunk.source_version_id == published.source_version_id)
            .order_by(Chunk.ordinal)
        ).first()
        assert chunk is not None
        reference = EvidenceReference(
            source_id=published.source_id,
            source_version_id=published.source_version_id,
            chunk_id=chunk.id,
            text=chunk.text,
            locator=chunk.locator_json,
        )
    task = create_task(
        db.app,
        db.a.context,
        "读取已保存原文",
        task_id=uuid4(),
        input_snapshot={
            "goal": "读取已保存原文",
            "source_urls": [snapshot.metadata.request_url],
        },
    )
    lease = claim_run(db.app, db.a.context, task.run_id, "citation-source-test")
    draft = build_deterministic_report(
        lease.goal,
        (reference,),
        lambda item: read_evidence(db.app, db.a.context, store, item),
    )
    persist_report(db.app, db.a.context, lease, draft, outcome="succeeded")
    return SimpleNamespace(store=store, snapshot=snapshot, reference=reference, task=task)


def test_citation_source_route_returns_plain_markdown(monkeypatch, local_headers):
    task_id, chunk_id = uuid4(), uuid4()
    markdown = "# 已保存原文\n\n<script>按纯文本显示</script>\n"
    calls = []

    monkeypatch.setattr(
        research_routes,
        "storage_client",
        lambda settings: SimpleNamespace(bucket=settings.minio_bucket),
        raising=False,
    )
    monkeypatch.setattr(
        research_routes,
        "SnapshotObjects",
        lambda client, bucket: SimpleNamespace(client=client, bucket=bucket),
        raising=False,
    )

    def read_source(engine, identity, objects, requested_task, requested_chunk):
        calls.append((engine, identity, objects, requested_task, requested_chunk))
        return SimpleNamespace(text=markdown)

    monkeypatch.setattr(research_routes, "read_citation_source", read_source, raising=False)
    with TestClient(create_app(research_settings())) as client:
        response = client.get(
            f"/v1/research-tasks/{task_id}/citations/{chunk_id}/source",
            headers=local_headers,
        )

    assert response.status_code == 200
    assert response.text == markdown
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert len(calls) == 1
    assert calls[0][3:] == (task_id, chunk_id)


@pytest.mark.parametrize(
    "error",
    [
        ReportError("report_not_found"),
        SourceError("evidence_unavailable"),
        PermissionError("cross-workspace"),
        ValueError("invalid reference"),
    ],
)
def test_citation_source_errors_are_indistinguishable(monkeypatch, local_headers, error):
    task_id, chunk_id = uuid4(), uuid4()
    monkeypatch.setattr(
        research_routes,
        "storage_client",
        lambda settings: SimpleNamespace(bucket=settings.minio_bucket),
        raising=False,
    )
    monkeypatch.setattr(
        research_routes,
        "SnapshotObjects",
        lambda client, bucket: SimpleNamespace(client=client, bucket=bucket),
        raising=False,
    )
    monkeypatch.setattr(
        research_routes,
        "read_citation_source",
        lambda *args: (_ for _ in ()).throw(error),
        raising=False,
    )
    with TestClient(create_app(research_settings())) as client:
        response = client.get(
            f"/v1/research-tasks/{task_id}/citations/{chunk_id}/source",
            headers=local_headers,
        )

    assert response.status_code == 404
    body = response.json()
    assert body["error"] == {
        "code": "CITATION_SOURCE_NOT_FOUND",
        "message": "Citation source unavailable",
    }
    assert UUID(body["request_id"])


def test_citation_source_requires_the_claim_binding_before_snapshot_read(monkeypatch):
    from cr_core.research import report as report_module

    source_reader = getattr(report_module, "read_citation_source", None)
    assert source_reader is not None, "citation source reader is not implemented"
    task_id, claim_id, chunk_id = uuid4(), uuid4(), uuid4()
    monkeypatch.setattr(
        report_module,
        "load_task_report",
        lambda *args: {
            "body_json": {
                "claims": [
                    {
                        "id": str(claim_id),
                        "citation_ids": [],
                    }
                ]
            },
            "citations": [
                {
                    "claim_id": str(claim_id),
                    "source_id": str(uuid4()),
                    "source_version_id": str(uuid4()),
                    "chunk_id": str(chunk_id),
                    "quote": "quote",
                    "locator_json": {},
                }
            ],
        },
    )
    monkeypatch.setattr(
        report_module,
        "read_snapshot_markdown",
        lambda *args: pytest.fail("snapshot must not be read before claim/citation validation"),
        raising=False,
    )

    with pytest.raises(ReportError, match="citation_source_unavailable"):
        source_reader(object(), WorkspaceContext(uuid4(), uuid4()), object(), task_id, chunk_id)


@pytest.mark.integration
def test_citation_source_reads_the_complete_verified_snapshot(
    db, artifact, monkeypatch, local_headers, authenticate_as
):
    from cr_core.research.report import read_citation_source

    authenticate_as(db.a.context)

    fixture = _published_reference_report(
        db,
        artifact,
        "# 保存原文\r\n\r\n测试集应覆盖失败案例。\r\n<script>只作为文本</script>",
    )

    saved = read_citation_source(
        db.app,
        db.a.context,
        fixture.store,
        fixture.task.task_id,
        fixture.reference.chunk_id,
    )
    assert saved.text == fixture.snapshot.verify()
    assert saved.sha256 == fixture.snapshot.metadata.content_sha256
    assert saved.byte_count == fixture.snapshot.metadata.byte_count

    monkeypatch.setattr(research_routes, "storage_client", lambda settings: fixture.store.client)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        minio_bucket=fixture.store.bucket,
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    with TestClient(create_app(settings)) as client:
        response = client.get(
            f"/v1/research-tasks/{fixture.task.task_id}/citations/{fixture.reference.chunk_id}/source",
            headers=local_headers,
        )
    assert response.status_code == 200
    assert response.text == fixture.snapshot.verify()
    assert response.headers["content-type"].startswith("text/plain")


@pytest.mark.integration
def test_citation_source_denies_unreferenced_and_revoked_without_object_reads(db, artifact):
    from cr_core.research.report import read_citation_source

    fixture = _published_reference_report(db, artifact, "active source quote")

    fixture.store.client.gets.clear()
    with pytest.raises(ReportError, match="citation_source_unavailable"):
        read_citation_source(
            db.app,
            db.a.context,
            fixture.store,
            fixture.task.task_id,
            uuid4(),
        )
    assert not fixture.store.client.gets

    with workspace_session(db.app, db.a.context) as session:
        session.get(Source, fixture.reference.source_id).status = "disabled"
    with pytest.raises(SourceError, match="evidence_unavailable"):
        read_citation_source(
            db.app,
            db.a.context,
            fixture.store,
            fixture.task.task_id,
            fixture.reference.chunk_id,
        )
    assert not fixture.store.client.gets


@pytest.mark.integration
def test_citation_source_cross_workspace_is_a_safe_404(db, artifact):
    from cr_core.research.report import read_citation_source

    fixture = _published_reference_report(db, artifact, "workspace source quote")

    with pytest.raises(ReportError, match="report_not_found"):
        read_citation_source(
            db.app,
            db.b.context,
            fixture.store,
            fixture.task.task_id,
            fixture.reference.chunk_id,
        )


@pytest.mark.integration
def test_citation_source_rechecks_authorization_after_storage_read(db, artifact):
    from cr_core.research.report import read_citation_source

    fixture = _published_reference_report(db, artifact, "authorization recheck quote")

    class RevokingObjects(SnapshotObjects):
        def load(self, *args):
            saved = super().load(*args)
            with workspace_session(db.app, db.a.context) as session:
                session.get(Source, fixture.reference.source_id).status = "disabled"
            return saved

    with pytest.raises(SourceError, match="evidence_unavailable"):
        read_citation_source(
            db.app,
            db.a.context,
            RevokingObjects(fixture.store.client, fixture.store.bucket),
            fixture.task.task_id,
            fixture.reference.chunk_id,
        )


@pytest.mark.integration
def test_citation_source_rejects_corrupt_snapshot_bytes(db, artifact):
    from cr_core.research.report import read_citation_source

    fixture = _published_reference_report(db, artifact, "snapshot integrity quote")
    manifest_key = next(key for key in fixture.store.client.data if key.endswith("/manifest.json"))
    snapshot_key = manifest_key.removesuffix("manifest.json") + "snapshot.bin"
    fixture.store.client.data[snapshot_key] = b"tampered snapshot"

    with pytest.raises(SourceError, match="object_verification_failed"):
        read_citation_source(
            db.app,
            db.a.context,
            fixture.store,
            fixture.task.task_id,
            fixture.reference.chunk_id,
        )

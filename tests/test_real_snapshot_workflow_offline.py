"""Real public snapshot through the v1 research workflow on real PostgreSQL.

Provenance labels for every result in this module:

- REAL public snapshot: ``.local/live-source-02/downloaded-live-snapshot/`` is a
  downloaded copy of ``langchain-ai/langgraph`` ``README.md`` at commit
  ``a24fc97778fca67cfac4cd3fc63e508ee1d29f59``, re-hashed against its own
  ``verification.json``/``readback.json`` before use. Nothing is refetched.
- acquire_markdown disk substitution: the ONLY replaced I/O is the network fetch.
  ``acquire_markdown`` returns the already-downloaded snapshot object; the real
  save_snapshot/chunk_markdown/publish_bundle path still runs on the real bytes.
- SYNTHETIC object store: ``SyntheticS3`` in-memory client. No MinIO/S3 call.
- Real PostgreSQL, real local ONNX embeddings, real PostgresSaver checkpoints.
- NOT quality evaluation: no relevance, recall, ranking or answer-quality claim.

``profile-plan-v2`` stays rejected by the v1 route; this module does not bypass it.
"""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.config import Settings
from cr_core.research.graph import build_research_graph
from cr_core.research.report import load_report
from cr_core.research.tasks import claim_run, create_task, get_task
from cr_core.research.workflow import execute_claimed_run
from cr_core.sources.embedding import LocalEmbedding
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import SourceError, load_snapshot
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import text
from test_database import db as db
from test_source_publication import SyntheticS3

pytestmark = [pytest.mark.integration, pytest.mark.local_model]

SNAPSHOT = Path(__file__).resolve().parents[1] / ".local/live-source-02/downloaded-live-snapshot"
EXPECTED_COMMIT = "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
GOAL = "LangGraph Pregel"
LABELS = (
    "REAL public snapshot langchain-ai/langgraph README.md @ "
    + EXPECTED_COMMIT
    + " / SYNTHETIC object store / acquire_markdown disk substitution / NOT quality evaluation"
)


@pytest.fixture(autouse=True)
def isolated_workspace(db):
    """Admin provisions only a fresh SYNTHETIC actor/space; runtime stays cr_app."""
    saved = db.a
    workspace, actor = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject)"
            ),
            {"u": actor, "subject": str(actor)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'real snapshot workflow fixture')"),
            {"w": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": workspace, "u": actor},
        )
    db.a = SimpleNamespace(w=workspace, u=actor, context=WorkspaceContext(workspace, actor))
    try:
        yield
    finally:
        db.a = saved


@pytest.fixture(scope="module")
def snapshot_dir():
    if not (SNAPSHOT / "snapshot.bin").is_file():
        pytest.skip("UNVERIFIED real snapshot: .local/live-source-02/downloaded-live-snapshot")
    return SNAPSHOT


@pytest.fixture(scope="module")
def model_dir():
    root = os.environ.get("local_embedding_dir")
    if not root:
        pytest.skip("UNVERIFIED real local model: set local_embedding_dir; never download")
    return Path(root)


@pytest.fixture
def store(db):
    return SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")


@pytest.fixture
def backend(model_dir):
    return LocalEmbedding(model_dir)


@pytest.fixture
def settings(db, store):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )


def assert_recorded_snapshot(snapshot_dir, snapshot):
    verification = json.loads((snapshot_dir / "verification.json").read_text(encoding="utf-8"))
    readback = json.loads((snapshot_dir / "readback.json").read_text(encoding="utf-8"))
    assert verification["success"] is True
    assert verification["snapshot_sha256"] == snapshot.metadata.content_sha256
    assert snapshot.metadata.source.commit_sha == EXPECTED_COMMIT
    assert snapshot.verify()
    for name, recorded in readback["artifact_hashes"].items():
        assert hashlib.sha256((snapshot_dir / name).read_bytes()).hexdigest() == recorded, name


def reference_of(citation):
    return EvidenceReference(
        source_id=citation["source_id"],
        source_version_id=citation["source_version_id"],
        chunk_id=citation["chunk_id"],
        text=citation["quote"],
        locator=citation["locator_json"],
    )


def published_real_snapshot(db, snapshot_dir, store, backend):
    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    published = publish_bundle(snapshot_dir, db.app, db.a.context, store, embedding=backend)
    hits = search_hybrid(db.app, db.a.context, GOAL, backend, top_k=5)
    assert hits and {hit.source_version_id for hit in hits} == {published.source_version_id}
    references = tuple(
        EvidenceReference(
            source_id=hit.source_id,
            source_version_id=hit.source_version_id,
            chunk_id=hit.chunk_id,
            text=hit.text,
            locator=hit.locator,
        )
        for hit in hits
    )
    return snapshot, published, references


def test_real_snapshot_workflow_returns_report_and_succeeds(
    db, snapshot_dir, model_dir, store, settings, monkeypatch, record_testsuite_property
):
    record_testsuite_property("real_snapshot_workflow", LABELS)
    record_testsuite_property("real_snapshot_workflow_database", db.database)

    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    url = snapshot.metadata.request_url

    task = create_task(
        db.app,
        db.a.context,
        GOAL,
        task_id=uuid4(),
        input_snapshot={"goal": GOAL, "source_urls": [url]},
    )
    lease = claim_run(db.app, db.a.context, task.run_id, "real-snapshot-v1-worker")

    monkeypatch.setenv("research_model_dir", str(model_dir))
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    # The only substituted I/O: the network acquisition returns the downloaded bytes.
    monkeypatch.setattr("cr_core.research.workflow.acquire_markdown", lambda _: snapshot)

    outcome = execute_claimed_run(db.app, db.a.context, lease)
    assert outcome["report_id"]
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "succeeded"

    report = load_report(db.app, db.a.context, task.task_id)
    assert report["body_json"]["adapter"] == "deterministic-copy-v1"
    assert report["body_json"]["schema_version"] == "research-report-v1"
    assert report["body_json"]["unknowns"] == []
    assert report["body_json"]["claims"]
    assert len(report["citations"]) == len(report["body_json"]["claims"])

    # The workflow published exactly one real version for this source.
    with db.owner.connect() as conn:
        row = conn.execute(
            text(
                "SELECT s.id,s.active_version_id,v.content_hash,v.commit_sha,v.index_status,"
                "(SELECT count(*) FROM source_versions x WHERE x.source_id=s.id) AS versions "
                "FROM sources s JOIN source_versions v ON v.id=s.active_version_id "
                "WHERE s.workspace_id=:workspace AND v.workspace_id=:workspace"
            ),
            {"workspace": db.a.w},
        ).one()
    assert row.versions == 1
    assert row.active_version_id is not None
    assert (row.content_hash, row.commit_sha, row.index_status) == (
        snapshot.metadata.content_sha256,
        EXPECTED_COMMIT,
        "ready",
    )

    original = snapshot.verify()
    for citation in report["citations"]:
        assert citation["source_version_id"] == row.active_version_id
        assert citation["source_id"] == row.id
        stored = reference_of(citation)
        quote = read_evidence(db.app, db.a.context, store, stored)
        assert quote == citation["quote"]
        # Compare against the real snapshot slices and the recorded chunk digest.
        assert original[stored.locator.char_start : stored.locator.char_end] == quote
        assert snapshot.raw[stored.locator.byte_start : stored.locator.byte_end] == quote.encode()
        assert hashlib.sha256(quote.encode()).hexdigest() == stored.locator.chunk_sha256
    record_testsuite_property("real_snapshot_workflow_citations", len(report["citations"]))


def test_real_snapshot_verify_node_rejects_tampered_quote(
    db, snapshot_dir, store, backend, record_testsuite_property
):
    record_testsuite_property("real_snapshot_workflow", LABELS)
    snapshot, published, references = published_real_snapshot(db, snapshot_dir, store, backend)
    assert published.source_version_id == references[0].source_version_id

    def real_read(reference):
        return read_evidence(db.app, db.a.context, store, reference)

    # Sanity: the untampered graph verifies and produces verified facts.
    clean = build_research_graph(lambda goal: references, real_read).compile()
    result = clean.invoke({"goal": GOAL})
    assert len(result["verified_quotes"]) == len(references)
    assert result["report"]["body"]["claims"]

    # The verify node must reject a reader that returns text other than the reference.
    def tampering_read(reference):
        return real_read(reference) + " (tampered)"

    tampered = build_research_graph(lambda goal: references, tampering_read).compile()
    with pytest.raises(SourceError, match="evidence_quote_mismatch"):
        tampered.invoke({"goal": GOAL})

    # A tampered reference is refused even earlier, by the real source layer.
    bad = references[0].model_copy(update={"text": references[0].text + " (tampered)"})
    reads_before = len(store.client.gets)
    with pytest.raises(SourceError, match="evidence_reference_mismatch"):
        read_evidence(db.app, db.a.context, store, bad)
    assert len(store.client.gets) == reads_before

    original = snapshot.verify()
    first = references[0]
    assert original[first.locator.char_start : first.locator.char_end] == first.text


def test_real_snapshot_empty_retrieval_is_explicit_unknown(
    db, snapshot_dir, store, backend, record_testsuite_property
):
    record_testsuite_property("real_snapshot_workflow", LABELS)
    _, published, references = published_real_snapshot(db, snapshot_dir, store, backend)
    assert references

    # Revoking the source really empties the hybrid result set (authorization filter).
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE sources SET status='disabled' WHERE id=:source"),
            {"source": published.source_id},
        )
    empty = search_hybrid(db.app, db.a.context, GOAL, backend, top_k=5)
    assert empty == ()

    def real_read(reference):
        return read_evidence(db.app, db.a.context, store, reference)

    graph = build_research_graph(lambda goal: empty, real_read).compile()
    result = graph.invoke({"goal": GOAL})
    assert result["references"] == []
    assert result["report"]["body"]["claims"] == []
    assert result["report"]["body"]["unknowns"]

    # The explicit unknown is durable through the real report path.
    task = create_task(db.app, db.a.context, GOAL, task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "real-snapshot-empty-worker")
    from cr_core.research.report import ReportDraft, VerifiedClaim, persist_report

    draft = ReportDraft(
        result["report"]["body"],
        tuple(
            VerifiedClaim(
                uuid4(),
                claim["text"],
                claim["claim_type"],
                claim["review_status"],
                tuple(
                    EvidenceReference.model_validate_json(json.dumps(item))
                    for item in claim["citations"]
                ),
            )
            for claim in result["report"]["claims"]
        ),
    )
    persist_report(db.app, db.a.context, lease, draft, outcome="partial")
    saved = load_report(db.app, db.a.context, task.task_id)
    assert saved["body_json"]["claims"] == []
    assert saved["body_json"]["unknowns"] == result["report"]["body"]["unknowns"]
    assert saved["citations"] == []
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "partial"

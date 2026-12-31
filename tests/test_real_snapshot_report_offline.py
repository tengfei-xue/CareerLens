"""Real public snapshot through the v1 report chain on real PostgreSQL.

Provenance labels for every result in this module:

- REAL public snapshot: ``.local/live-source-02/downloaded-live-snapshot/`` is a
  downloaded copy of ``langchain-ai/langgraph`` ``README.md`` at commit
  ``a24fc97778fca67cfac4cd3fc63e508ee1d29f59``. Bytes are re-hashed against the
  snapshot's own ``verification.json``/``readback.json``; nothing is refetched.
- SYNTHETIC object store + workspace: ``SyntheticS3`` in-memory client and a fresh
  admin-provisioned actor/workspace, so RLS/tenancy still run as ``cr_app``.
- deterministic-copy-v1: the report adapter copies verified source text verbatim.
  It is not a model capability, not a summariser and not a synthesiser.
- NOT quality evaluation: no relevance, recall, ranking or answer-quality claim.

``profile-plan-v2`` stays rejected by ``persist_report``; this module asserts that
guard instead of bypassing it.
"""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.research.report import (
    ReportError,
    build_deterministic_report,
    load_report,
    persist_report,
)
from cr_core.research.tasks import ResearchTaskError, claim_run, create_task
from cr_core.sources.embedding import LocalEmbedding
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.markdown import load_bundle
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_source_publication import SyntheticS3

pytestmark = [pytest.mark.integration, pytest.mark.local_model]

SNAPSHOT = Path(__file__).resolve().parents[1] / ".local/live-source-02/downloaded-live-snapshot"
EXPECTED_COMMIT = "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
GOAL = "汇总 LangGraph 的公开说明"
LABELS = (
    "REAL public snapshot langchain-ai/langgraph README.md @ "
    + EXPECTED_COMMIT
    + " / SYNTHETIC object store + workspace / deterministic-copy-v1 / NOT quality evaluation"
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
            text("INSERT INTO workspaces(id,name) VALUES (:w,'real snapshot report fixture')"),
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
def backend():
    root = os.environ.get("local_embedding_dir")
    if not root:
        pytest.skip("UNVERIFIED real local model: set local_embedding_dir; never download")
    return LocalEmbedding(Path(root))


@pytest.fixture
def store(db):
    return SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")


def assert_recorded_snapshot(snapshot_dir, snapshot):
    verification = json.loads((snapshot_dir / "verification.json").read_text(encoding="utf-8"))
    readback = json.loads((snapshot_dir / "readback.json").read_text(encoding="utf-8"))
    assert verification["success"] is True
    assert verification["snapshot_sha256"] == snapshot.metadata.content_sha256
    assert snapshot.metadata.source.commit_sha == EXPECTED_COMMIT
    assert snapshot.verify()
    for name, recorded in readback["artifact_hashes"].items():
        assert hashlib.sha256((snapshot_dir / name).read_bytes()).hexdigest() == recorded, name


def restore_quote(db, store):
    return lambda reference: read_evidence(db.app, db.a.context, store, reference)


def real_references(db, snapshot_dir, store, backend, top_k=5):
    published = publish_bundle(snapshot_dir, db.app, db.a.context, store, embedding=backend)
    hits = search_hybrid(db.app, db.a.context, "LangGraph Pregel", backend, top_k=top_k)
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
    return published, references


def test_real_snapshot_report_publishes_verifiable_citations(
    db, snapshot_dir, store, backend, record_testsuite_property
):
    record_testsuite_property("real_snapshot_report", LABELS)
    record_testsuite_property("real_snapshot_report_database", db.database)
    snapshot, bundle = load_bundle(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)

    published, references = real_references(db, snapshot_dir, store, backend)
    assert published.chunk_count == len(bundle.chunks) == len(references) == 5

    reads_before = len(store.client.gets)
    draft = build_deterministic_report(GOAL, references, restore_quote(db, store))
    # Every factual claim was gated by one successful read_evidence call.
    assert len(store.client.gets) > reads_before
    assert draft.body["adapter"] == "deterministic-copy-v1"
    assert draft.body["schema_version"] == "research-report-v1"
    assert draft.body["unknowns"] == []
    assert len(draft.claims) == len(references)
    for claim, reference in zip(draft.claims, references, strict=True):
        assert claim.claim_type == "fact" and claim.review_status == "verified"
        assert claim.text == reference.text
        assert claim.citations == (reference,)

    task = create_task(db.app, db.a.context, GOAL, task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "real-snapshot-report-writer")
    report_id = persist_report(db.app, db.a.context, lease, draft, outcome="succeeded")

    saved = load_report(db.app, db.a.context, task.task_id)
    assert saved["id"] == report_id
    assert saved["revision"] == 1
    assert saved["schema_version"] == "research-report-v1"
    assert saved["body_json"] == draft.body
    assert len(saved["citations"]) == len(references)

    # The report run is closed as succeeded and carries the report row.
    with db.owner.connect() as conn:
        run_row = conn.execute(
            text(
                "SELECT r.status,r.lease_owner,r.finished_at,t.status task_status "
                "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id WHERE r.id=:run"
            ),
            {"run": task.run_id},
        ).one()
    assert (run_row.status, run_row.lease_owner, run_row.task_status) == (
        "succeeded",
        None,
        "succeeded",
    )
    assert run_row.finished_at is not None

    original = snapshot.verify()
    by_chunk = {reference.chunk_id: reference for reference in references}
    for citation in saved["citations"]:
        reference = by_chunk[citation["chunk_id"]]
        assert (citation["source_id"], citation["source_version_id"]) == (
            reference.source_id,
            reference.source_version_id,
        )
        assert citation["quote"] == reference.text
        assert citation["locator_json"] == reference.locator.model_dump(mode="json")
        # Read the citation back through the real authorization + object path.
        quote = read_evidence(
            db.app,
            db.a.context,
            store,
            EvidenceReference(
                source_id=citation["source_id"],
                source_version_id=citation["source_version_id"],
                chunk_id=citation["chunk_id"],
                text=citation["quote"],
                locator=citation["locator_json"],
            ),
        )
        assert quote == citation["quote"] == reference.text
        # ... and compare against the real snapshot slices, not a copy of the DB.
        assert original[reference.locator.char_start : reference.locator.char_end] == quote
        assert (
            snapshot.raw[reference.locator.byte_start : reference.locator.byte_end]
            == quote.encode()
        )
        assert hashlib.sha256(quote.encode()).hexdigest() == reference.locator.chunk_sha256
    record_testsuite_property("real_snapshot_report_citations", len(saved["citations"]))


def test_tampered_quote_or_locator_never_becomes_a_citation(
    db, snapshot_dir, store, backend, record_testsuite_property
):
    record_testsuite_property("real_snapshot_report", LABELS)
    published, references = real_references(db, snapshot_dir, store, backend, top_k=1)
    assert published.source_version_id == references[0].source_version_id
    reference = references[0]

    # A quote that is not the stored source text never reaches the adapter: the real
    # authorization/object gate rejects it first, before any object is fetched.
    reads_before = len(store.client.gets)
    with pytest.raises(SourceError, match="evidence_reference_mismatch"):
        build_deterministic_report(
            GOAL,
            (reference.model_copy(update={"text": reference.text + " (tampered)"}),),
            restore_quote(db, store),
        )
    assert len(store.client.gets) == reads_before

    # A locator that does not match the stored chunk is refused the same way.
    shifted = reference.locator.model_copy(
        update={
            "char_start": reference.locator.char_start + 1,
            "char_end": reference.locator.char_end + 1,
        }
    )
    with pytest.raises(SourceError, match="evidence_reference_mismatch"):
        build_deterministic_report(
            GOAL, (reference.model_copy(update={"locator": shifted}),), restore_quote(db, store)
        )
    assert len(store.client.gets) == reads_before

    # The adapter keeps its own second gate: a restore callback that returns other
    # text is refused even if a future caller bypassed the source layer.
    with pytest.raises(ReportError, match="citation_quote_mismatch"):
        build_deterministic_report(
            GOAL, (reference,), lambda item: item.text + " (tampered by callback)"
        )

    # Application role cannot rewrite stored citations at all.
    with pytest.raises(DBAPIError) as denied:
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text("UPDATE research_citations SET quote='tampered' WHERE workspace_id=:w"),
                {"w": db.a.w},
            )
    assert denied.value.orig.sqlstate == "42501"


def test_persisted_citations_are_immutable_and_drift_is_rejected(
    db, snapshot_dir, store, backend, record_testsuite_property
):
    """Stored citations cannot be rewritten; caller-side drift is refused on read-back.

    The database enforces immutability on ``research_citations`` for every role, so a
    persisted citation cannot drift in place. What a caller can still do is hand a
    mutated copy back to ``read_evidence``; that path must fail closed.
    """
    record_testsuite_property("real_snapshot_report", LABELS)
    snapshot, _ = load_bundle(snapshot_dir)
    _, references = real_references(db, snapshot_dir, store, backend)
    draft = build_deterministic_report(GOAL, references, restore_quote(db, store))
    task = create_task(db.app, db.a.context, GOAL, task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "real-snapshot-report-writer")
    report_id = persist_report(db.app, db.a.context, lease, draft, outcome="succeeded")
    saved = load_report(db.app, db.a.context, task.task_id)
    assert len(saved["citations"]) == len(references)

    # Stored citations are immutable even for the migration/admin role.
    with pytest.raises(DBAPIError, match="research history is immutable") as immutable:
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_citations SET quote=quote||'x' "
                    "WHERE workspace_id=:workspace AND report_id=:report"
                ),
                {"workspace": db.a.w, "report": report_id},
            )
    assert immutable.value.orig.sqlstate == "23514"
    with pytest.raises(DBAPIError, match="research history is immutable"):
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_citations SET locator_json='{}'::jsonb "
                    "WHERE workspace_id=:workspace AND report_id=:report"
                ),
                {"workspace": db.a.w, "report": report_id},
            )

    original = snapshot.verify()
    by_chunk = {reference.chunk_id: reference for reference in references}
    reads_before = len(store.client.gets)
    for citation in saved["citations"]:
        stored = EvidenceReference(
            source_id=citation["source_id"],
            source_version_id=citation["source_version_id"],
            chunk_id=citation["chunk_id"],
            text=citation["quote"],
            locator=citation["locator_json"],
        )
        reference = by_chunk[citation["chunk_id"]]
        quote = read_evidence(db.app, db.a.context, store, stored)
        assert quote == citation["quote"] == reference.text
        assert original[reference.locator.char_start : reference.locator.char_end] == quote
        assert (
            snapshot.raw[reference.locator.byte_start : reference.locator.byte_end]
            == quote.encode()
        )
        assert hashlib.sha256(quote.encode()).hexdigest() == reference.locator.chunk_sha256

        # Mutated copies of the same stored citation fail closed, before object reads.
        before = len(store.client.gets)
        with pytest.raises(SourceError, match="evidence_reference_mismatch"):
            read_evidence(
                db.app,
                db.a.context,
                store,
                stored.model_copy(update={"text": stored.text + " (tampered)"}),
            )
        shifted = stored.locator.model_copy(
            update={
                "char_start": stored.locator.char_start + 1,
                "char_end": stored.locator.char_end + 1,
            }
        )
        with pytest.raises(SourceError, match="evidence_reference_mismatch"):
            read_evidence(
                db.app, db.a.context, store, stored.model_copy(update={"locator": shifted})
            )
        assert len(store.client.gets) == before
    assert len(store.client.gets) > reads_before


def test_profile_plan_v2_still_rejected_by_report_layer(db, store, record_testsuite_property):
    """The v2 restriction is asserted, never bypassed."""
    from test_model_graph_adapter import confirmed_run

    record_testsuite_property("real_snapshot_report", LABELS)
    run = confirmed_run(db)
    draft = build_deterministic_report(GOAL, (), lambda reference: None)
    assert draft.body["claims"] == [] and draft.body["unknowns"]

    with pytest.raises(ResearchTaskError, match="model_workflow_not_enabled"):
        persist_report(db.app, db.a.context, run.lease, draft, outcome="succeeded")
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM research_reports WHERE run_id=:run"),
                {"run": run.run_id},
            )
            == 0
        )

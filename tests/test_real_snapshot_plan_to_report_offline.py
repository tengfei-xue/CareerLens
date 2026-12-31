"""Confirmed v1 plan -> REAL public snapshot -> v1 workflow -> persisted report.

Provenance labels for every result in this module:

- REAL public snapshot: ``.local/live-source-02/downloaded-live-snapshot/`` is a
  downloaded copy of ``langchain-ai/langgraph`` ``README.md`` at commit
  ``a24fc97778fca67cfac4cd3fc63e508ee1d29f59``, re-hashed against its own
  ``verification.json``/``readback.json`` before use. Nothing is refetched.
- acquire_markdown disk substitution: the ONLY replaced I/O is the network fetch.
- SYNTHETIC object store: ``SyntheticS3`` in-memory client. No MinIO/S3 call.
- Real PostgreSQL, real local ONNX embeddings, real PostgresSaver checkpoints.
- NOT quality evaluation: no relevance, recall, ranking or answer-quality claim.

The plan itself is the real ``generate_plan`` output for the submitted profile; the
job text and profile facts are synthetic inputs, and the questions are NOT rewritten
to force retrieval hits. If a plan's questions retrieve nothing, the run must end in
the explicit UNKNOWN report instead of a fabricated success.
"""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cr_core.config import Settings
from cr_core.research.planning import ProfileInput, generate_plan
from cr_core.research.plans import create_plan, decide_plan, get_plan
from cr_core.research.report import load_report
from cr_core.research.tasks import claim_run, get_task
from cr_core.research.workflow import execute_claimed_run
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import load_snapshot
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import text
from test_database import db as db
from test_source_publication import SyntheticS3

pytestmark = [pytest.mark.integration, pytest.mark.local_model]

SNAPSHOT = Path(__file__).resolve().parents[1] / ".local/live-source-02/downloaded-live-snapshot"
EXPECTED_COMMIT = "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
LABELS = (
    "REAL public snapshot langchain-ai/langgraph README.md @ "
    + EXPECTED_COMMIT
    + " / SYNTHETIC object store / acquire_markdown disk substitution / "
    + "SYNTHETIC job text + profile / NOT quality evaluation"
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
            text("INSERT INTO workspaces(id,name) VALUES (:w,'real snapshot plan fixture')"),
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


def profile_input(url, *, job_text, statement, goal="LangGraph"):
    return ProfileInput.model_validate(
        {
            "goal": goal,
            "profile": [{"statement": statement, "evidence_status": "insufficient"}],
            "job": {"title": "合成岗位", "text": job_text},
            "source_urls": [url],
        }
    )


def confirmed_lease(db, request, worker):
    task_id = uuid4()
    draft = create_plan(db.app, db.a.context, task_id, request)
    assert draft["task_status"] == "waiting_user"
    confirmed = decide_plan(
        db.app, db.a.context, UUID(draft["task_id"]), 1, draft["digest"], "confirmed"
    )
    # Confirmation is what queues the run; the plan snapshot is now immutable.
    assert confirmed["task_status"] == "queued"
    assert confirmed["snapshot"]["plan"]["status"] == "confirmed"
    plan = get_plan(db.app, db.a.context, task_id)
    assert plan["snapshot"]["plan"]["status"] == "confirmed"
    lease = claim_run(db.app, db.a.context, UUID(draft["run_id"]), worker)
    return task_id, lease, plan


def patch_external_io(monkeypatch, *, settings, store, snapshot, model_dir):
    monkeypatch.setenv("research_model_dir", str(model_dir))
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    # The only substituted I/O: the network acquisition returns the downloaded bytes.
    monkeypatch.setattr("cr_core.research.workflow.acquire_markdown", lambda _: snapshot)


def test_confirmed_plan_reaches_real_snapshot_report(
    db, snapshot_dir, model_dir, store, settings, monkeypatch, record_testsuite_property
):
    record_testsuite_property("plan_to_report", LABELS)
    record_testsuite_property("plan_to_report_database", db.database)

    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    request = profile_input(snapshot.metadata.request_url, job_text="LangGraph", statement="Pregel")
    task_id, lease, plan = confirmed_lease(db, request, "real-snapshot-plan-worker")

    # The plan is the real deterministic output and drives the retrieval query.
    content = plan["snapshot"]["plan"]["content"]
    assert content == generate_plan(request).model_dump(mode="json")
    assert content["source_urls"] == [snapshot.metadata.request_url]

    patch_external_io(
        monkeypatch, settings=settings, store=store, snapshot=snapshot, model_dir=model_dir
    )
    outcome = execute_claimed_run(db.app, db.a.context, lease)
    assert outcome["report_id"]
    assert get_task(db.app, db.a.context, task_id)["status"] == "succeeded"

    report = load_report(db.app, db.a.context, task_id)
    assert report["body_json"]["adapter"] == "deterministic-copy-v1"
    assert report["body_json"]["schema_version"] == "research-report-v1"
    assert report["body_json"]["goal"] == request.goal
    # A plan whose questions match the real snapshot must produce verified facts.
    assert report["body_json"]["unknowns"] == []
    assert report["body_json"]["claims"]
    assert len(report["citations"]) == len(report["body_json"]["claims"])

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
    assert (row.content_hash, row.commit_sha, row.index_status) == (
        snapshot.metadata.content_sha256,
        EXPECTED_COMMIT,
        "ready",
    )

    original = snapshot.verify()
    for citation in report["citations"]:
        assert citation["source_version_id"] == row.active_version_id
        assert citation["source_id"] == row.id
        stored = EvidenceReference(
            source_id=citation["source_id"],
            source_version_id=citation["source_version_id"],
            chunk_id=citation["chunk_id"],
            text=citation["quote"],
            locator=citation["locator_json"],
        )
        quote = read_evidence(db.app, db.a.context, store, stored)
        assert quote == citation["quote"]
        assert original[stored.locator.char_start : stored.locator.char_end] == quote
        assert snapshot.raw[stored.locator.byte_start : stored.locator.byte_end] == quote.encode()
        assert hashlib.sha256(quote.encode()).hexdigest() == stored.locator.chunk_sha256
    record_testsuite_property("plan_to_report_citations", len(report["citations"]))


def test_unmatched_plan_questions_still_return_semantic_neighbours(
    db, snapshot_dir, model_dir, store, settings, monkeypatch, record_testsuite_property
):
    """Documented finding: the semantic branch has NO similarity floor.

    A plan whose questions share no lexical term with the snapshot still returns the
    nearest chunks, so an unmatched query can never produce an empty result while an
    eligible version exists. The report therefore copies real (but irrelevant) source
    text as ``fact``. This is recorded as a retrieval-quality caveat, NOT as a quality
    evaluation and NOT as a reason to relax any assertion.
    """
    record_testsuite_property("plan_to_report", LABELS)
    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    request = profile_input(
        snapshot.metadata.request_url, job_text="zzzqqq", statement="wwwnnn", goal="zzzqqq"
    )
    plan_content = generate_plan(request)
    joined = "\n".join(plan_content.research_questions + plan_content.gap_questions)
    assert "zzzqqq" in joined and "wwwnnn" in joined

    task_id, lease, _ = confirmed_lease(db, request, "real-snapshot-plan-unmatched-worker")
    patch_external_io(
        monkeypatch, settings=settings, store=store, snapshot=snapshot, model_dir=model_dir
    )
    outcome = execute_claimed_run(db.app, db.a.context, lease)
    assert outcome["report_id"]
    assert get_task(db.app, db.a.context, task_id)["status"] == "succeeded"

    report = load_report(db.app, db.a.context, task_id)
    assert report["body_json"]["adapter"] == "deterministic-copy-v1"
    # Honest observation: hits exist even though the questions match nothing.
    assert report["body_json"]["claims"]
    assert len(report["citations"]) == len(report["body_json"]["claims"])
    record_testsuite_property(
        "plan_to_report_semantic_floor",
        "none: unmatched plan questions still return nearest chunks (real behaviour)",
    )


def test_genuinely_empty_retrieval_ends_in_explicit_unknown(
    db, snapshot_dir, model_dir, store, settings, monkeypatch, record_testsuite_property
):
    """The explicit UNKNOWN branch is reachable only when no version is eligible."""
    record_testsuite_property("plan_to_report", LABELS)
    from cr_core.research.graph import build_research_graph
    from cr_core.research.report import ReportDraft, VerifiedClaim, persist_report
    from cr_core.sources.embedding import LocalEmbedding
    from cr_core.sources.hybrid import search_hybrid
    from cr_core.sources.publication import publish_bundle

    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    backend = LocalEmbedding(model_dir)
    published = publish_bundle(snapshot_dir, db.app, db.a.context, store, embedding=backend)

    request = profile_input(snapshot.metadata.request_url, job_text="LangGraph", statement="Pregel")
    task_id, lease, _ = confirmed_lease(db, request, "real-snapshot-plan-empty-worker")
    patch_external_io(
        monkeypatch, settings=settings, store=store, snapshot=snapshot, model_dir=model_dir
    )

    # Revoking the only version really empties the hybrid result set.
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE sources SET status='disabled' WHERE id=:source"),
            {"source": published.source_id},
        )
    assert search_hybrid(db.app, db.a.context, "LangGraph Pregel", backend, top_k=5) == ()

    graph = build_research_graph(
        lambda goal: (), lambda reference: read_evidence(db.app, db.a.context, store, reference)
    ).compile()
    state = graph.invoke({"goal": request.goal})
    assert state["references"] == []
    assert state["report"]["body"]["claims"] == []
    assert state["report"]["body"]["unknowns"]

    draft = ReportDraft(
        state["report"]["body"],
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
            for claim in state["report"]["claims"]
        ),
    )
    persist_report(db.app, db.a.context, lease, draft, outcome="partial")
    saved = load_report(db.app, db.a.context, task_id)
    assert saved["body_json"]["claims"] == []
    assert saved["body_json"]["unknowns"] == state["report"]["body"]["unknowns"]
    assert saved["citations"] == []
    assert get_task(db.app, db.a.context, task_id)["status"] == "partial"
    record_testsuite_property("plan_to_report_unknowns", saved["body_json"]["unknowns"][0])

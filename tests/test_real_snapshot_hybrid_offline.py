"""Real public snapshot through real PostgreSQL: publish -> hybrid -> per-hit evidence.

Provenance labels for every result in this module:

- REAL public snapshot: ``.local/live-source-02/downloaded-live-snapshot/`` is a
  downloaded copy of ``langchain-ai/langgraph`` ``README.md`` at commit
  ``a24fc97778fca67cfac4cd3fc63e508ee1d29f59``. Bytes are re-hashed against the
  snapshot's own ``verification.json``/``readback.json``; nothing is refetched.
- SYNTHETIC object store: ``SyntheticS3`` in-memory client. No MinIO/S3 call.
- SYNTHETIC workspace identity: a fresh actor/workspace provisioned by the admin
  fixture so RLS and tenancy are exercised with ``cr_app``.
- NOT quality evaluation: no relevance, recall, ranking-quality or answer-quality
  claim is made. Retrieval numbers here only prove wiring and provenance.

Offline by construction: no network client is constructed, no model is downloaded,
and the ONNX backend is loaded from explicit local files only.
"""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.models import Chunk, SourceVersion
from cr_core.sources.embedding import LocalEmbedding
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.markdown import MarkdownConfig, chunk_markdown, load_bundle
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import SourceError, save_snapshot
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import select, text
from test_database import db as db
from test_source_publication import SyntheticS3

pytestmark = [pytest.mark.integration, pytest.mark.local_model]

SNAPSHOT = Path(__file__).resolve().parents[1] / ".local/live-source-02/downloaded-live-snapshot"
EXPECTED_COMMIT = "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
LABELS = (
    "REAL public snapshot langchain-ai/langgraph README.md @ "
    + EXPECTED_COMMIT
    + " / SYNTHETIC object store + workspace / NOT quality evaluation"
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
            text("INSERT INTO workspaces(id,name) VALUES (:w,'real snapshot fixture')"),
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


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assert_recorded_snapshot(snapshot_dir, snapshot, bundle):
    """Bind the fixture to its own downloaded provenance without any network read."""
    verification = json.loads((snapshot_dir / "verification.json").read_text(encoding="utf-8"))
    readback = json.loads((snapshot_dir / "readback.json").read_text(encoding="utf-8"))
    assert verification["success"] is True
    assert verification["snapshot_sha256"] == snapshot.metadata.content_sha256
    assert snapshot.metadata.source.commit_sha == EXPECTED_COMMIT
    assert snapshot.metadata.byte_count == len(snapshot.raw)
    assert snapshot.verify()
    assert bundle.snapshot_sha256 == snapshot.metadata.content_sha256
    assert verification["verified_chunks"] == len(bundle.chunks)
    for name, recorded in readback["artifact_hashes"].items():
        assert digest(snapshot_dir / name) == recorded, name


def real_reference(hit):
    return EvidenceReference(
        source_id=hit.source_id,
        source_version_id=hit.source_version_id,
        chunk_id=hit.chunk_id,
        text=hit.text,
        locator=hit.locator,
    )


def test_real_snapshot_publish_hybrid_and_every_hit_reads_back(
    db, snapshot_dir, store, backend, record_testsuite_property
):
    record_testsuite_property("real_snapshot", LABELS)
    record_testsuite_property("real_snapshot_database", db.database)
    snapshot, bundle = load_bundle(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot, bundle)

    published = publish_bundle(snapshot_dir, db.app, db.a.context, store, embedding=backend)
    assert published.reused is False
    assert published.chunk_count == len(bundle.chunks) == 5
    record_testsuite_property("real_snapshot_source_version", str(published.source_version_id))

    # The publication is the only version of this source, and it is the active one.
    with db.owner.connect() as conn:
        row = conn.execute(
            text(
                "SELECT s.active_version_id,v.index_status,v.content_hash,v.commit_sha,"
                "v.embedding_model_id,(SELECT count(*) FROM source_versions x"
                " WHERE x.source_id=s.id) AS versions "
                "FROM sources s JOIN source_versions v ON v.source_id=s.id AND v.id=:version "
                "WHERE s.id=:source"
            ),
            {"version": published.source_version_id, "source": published.source_id},
        ).one()
    assert row.active_version_id == published.source_version_id
    assert row.versions == 1
    assert (row.index_status, row.content_hash, row.commit_sha) == (
        "ready",
        snapshot.metadata.content_sha256,
        EXPECTED_COMMIT,
    )
    assert row.embedding_model_id is not None

    hits = search_hybrid(db.app, db.a.context, "LangGraph Pregel", backend, top_k=5)
    assert len(hits) == 5
    # Every hit is pinned to THIS publication, never to an inferred or newer version.
    assert {hit.source_version_id for hit in hits} == {published.source_version_id}
    assert {hit.source_id for hit in hits} == {published.source_id}
    restricted = search_hybrid(
        db.app,
        db.a.context,
        "LangGraph Pregel",
        backend,
        top_k=5,
        source_version_ids=(published.source_version_id,),
    )
    assert [h.chunk_id for h in restricted] == [h.chunk_id for h in hits]

    original = snapshot.verify()
    reads_before = len(store.client.gets)
    for hit in hits:
        quote = read_evidence(db.app, db.a.context, store, real_reference(hit))
        # The returned quote is the real snapshot text at the locator, unchanged.
        assert quote == hit.text
        assert original[hit.locator.char_start : hit.locator.char_end] == hit.text
        assert snapshot.raw[hit.locator.byte_start : hit.locator.byte_end] == hit.text.encode()
        assert hashlib.sha256(quote.encode()).hexdigest() == hit.locator.chunk_sha256
    fetched = store.client.gets[reads_before:]
    # Each read fetches the sealed manifest and both blobs; no result is served from
    # a cached in-process copy, so the real object-store path is exercised per hit.
    assert len(fetched) >= len(hits)
    assert all(key.endswith(("manifest.json", "snapshot.bin", "chunks.json")) for key in fetched)
    assert all(key.startswith("sources/") for key in store.client.puts)
    record_testsuite_property("real_snapshot_evidence_reads", len(hits))


def test_real_snapshot_wrong_locator_or_text_rejected_before_object_read(
    db, snapshot_dir, store, backend, record_testsuite_property
):
    record_testsuite_property("real_snapshot", LABELS)
    published = publish_bundle(snapshot_dir, db.app, db.a.context, store, embedding=backend)
    hit = search_hybrid(db.app, db.a.context, "LangGraph Pregel", backend, top_k=1)[0]
    assert hit.source_version_id == published.source_version_id

    shifted = hit.locator.model_copy(
        update={"char_start": hit.locator.char_start + 1, "char_end": hit.locator.char_end + 1}
    )
    cases = {
        "shifted_locator": hit.model_copy(update={"locator": shifted}),
        "appended_text": hit.model_copy(update={"text": hit.text + " "}),
    }
    reads_before = len(store.client.gets)
    for name, reference in cases.items():
        with pytest.raises(SourceError, match="evidence_reference_mismatch"):
            read_evidence(db.app, db.a.context, store, reference)
        # Rejection happens on the database comparison, before any object fetch.
        assert len(store.client.gets) == reads_before, name

    # A locator that belongs to another chunk of the same real version is refused too.
    other = search_hybrid(db.app, db.a.context, "LangGraph Pregel", backend, top_k=2)[1]
    mixed = hit.model_copy(update={"locator": other.locator})
    with pytest.raises(SourceError, match="evidence_reference_mismatch"):
        read_evidence(db.app, db.a.context, store, mixed)
    assert len(store.client.gets) == reads_before


def test_real_snapshot_cross_version_reference_rejected(
    db, snapshot_dir, store, backend, tmp_path, record_testsuite_property
):
    record_testsuite_property("real_snapshot", LABELS)
    first = publish_bundle(snapshot_dir, db.app, db.a.context, store, embedding=backend)
    hit = search_hybrid(db.app, db.a.context, "LangGraph Pregel", backend, top_k=1)[0]
    assert hit.source_version_id == first.source_version_id

    # A second version of the SAME real bytes under a different chunking config.
    snapshot, _ = load_bundle(snapshot_dir)
    rebundle = chunk_markdown(snapshot, MarkdownConfig(max_chars=800))
    run = save_snapshot(snapshot, tmp_path)
    (run / "chunks.json").write_text(rebundle.model_dump_json(), encoding="utf-8")
    second = publish_bundle(run, db.app, db.a.context, store, embedding=backend)
    assert second.source_id == first.source_id
    assert second.source_version_id != first.source_version_id
    assert second.reused is False

    with workspace_session(db.app, db.a.context) as session:
        first_version = session.get(SourceVersion, first.source_version_id)
        second_chunk = session.scalars(
            select(Chunk)
            .where(Chunk.source_version_id == second.source_version_id)
            .order_by(Chunk.ordinal)
        ).first()
    assert first_version is not None and first_version.index_status == "ready"

    # The first version stays readable and pinned even though the second is active.
    quote = read_evidence(db.app, db.a.context, store, real_reference(hit))
    assert quote == hit.text

    # A reference that mixes one version's identity with another version's chunk is denied.
    crossed = EvidenceReference(
        source_id=first.source_id,
        source_version_id=first.source_version_id,
        chunk_id=second_chunk.id,
        text=second_chunk.text,
        locator=second_chunk.locator_json,
    )
    reads_before = len(store.client.gets)
    with pytest.raises(SourceError, match="evidence_unavailable"):
        read_evidence(db.app, db.a.context, store, crossed)
    assert len(store.client.gets) == reads_before

    # Searching the pinned version never returns rows from the other version.
    pinned = search_hybrid(
        db.app,
        db.a.context,
        "LangGraph Pregel",
        backend,
        top_k=5,
        source_version_ids=(first.source_version_id,),
    )
    assert pinned and {h.source_version_id for h in pinned} == {first.source_version_id}
    assert all(h.chunk_id != second_chunk.id for h in pinned)
    record_testsuite_property(
        "real_snapshot_versions", f"{first.source_version_id}!={second.source_version_id}"
    )

"""Real PostgreSQL/cr_app with SYNTHETIC Markdown and object fault doubles.

These mechanism tests do not measure production quality or accept live MinIO.
"""

import json
from uuid import uuid4

import pytest
from cr_core.config import Settings
from cr_core.models import Chunk, Source, SourceVersion
from cr_core.sources.keywords import KEYWORD_VERSION, index_text
from cr_core.sources.publication import (
    IMPORT_VERSION,
    PublicationError,
    SnapshotObjects,
    _canonical_uri,
    _config_id,
    _index_config,
    _json_bytes,
    publish_bundle,
)
from cr_core.sources.retrieval import EvidenceReference, read_evidence, search_keywords
from cr_core.sources.search_cli import main as search_main
from cr_core.sources.snapshot import SourceError, sha256
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import event, select, text
from test_database import db as db
from test_source_publication import SyntheticS3
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


@pytest.fixture
def store(db):
    # pool_size=1 plus checkedout==0 on EVERY object call detects network-in-txn.
    return SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")


def reference(db, result):
    with workspace_session(db.app, db.a.context) as session:
        c = session.scalars(
            select(Chunk)
            .where(Chunk.source_version_id == result.source_version_id)
            .order_by(Chunk.ordinal)
        ).first()
        return EvidenceReference(
            source_id=result.source_id,
            source_version_id=result.source_version_id,
            chunk_id=c.id,
            text=c.text,
            locator=c.locator_json,
        )


def legacy(db, store, snapshot, bundle, *, lexical=False):
    """Explicit synthetic fixture for a sealed pre-keyword publication, never live."""
    key = store.stage(db.a.context, snapshot, bundle).object_key
    manifest = json.loads(store.client.data[key])
    manifest["index_config"] = _index_config(snapshot, bundle, lexical=lexical)
    manifest["index_config_version"] = _config_id(snapshot, bundle, lexical=lexical)
    manifest["schema_version"] = IMPORT_VERSION
    del manifest["blobs"]
    store.client.data[key] = json.dumps(manifest).encode()
    sid, vid = uuid4(), uuid4()
    with workspace_session(db.app, db.a.context) as session:
        source = Source(
            id=sid,
            workspace_id=db.a.w,
            canonical_uri=_canonical_uri(snapshot),
            kind="repository",
            access_scope="workspace",
        )
        session.add(source)
        session.flush()
        version = SourceVersion(
            id=vid,
            workspace_id=db.a.w,
            source_id=sid,
            content_hash=snapshot.metadata.content_sha256,
            commit_sha=snapshot.metadata.source.commit_sha,
            fetched_at=snapshot.metadata.fetched_at,
            object_key=key,
            parser_version=bundle.config.parser_version,
            index_config_version=manifest["index_config_version"],
            index_status="indexing",
        )
        session.add(version)
        session.flush()
        for c in bundle.chunks:
            if c.text and not c.text.isspace():
                session.add(
                    Chunk(
                        workspace_id=db.a.w,
                        source_version_id=vid,
                        ordinal=c.ordinal,
                        text=c.text,
                        tokenized_text=index_text(c.text) if lexical else "",
                        content_hash=c.locator.chunk_sha256,
                        locator_json=c.locator.model_dump(mode="json"),
                    )
                )
        session.flush()
        version.index_status = "ready"
        session.flush()
        source.active_version_id, source.status = vid, "active"
    from cr_core.sources.publication import PublicationResult

    return PublicationResult(sid, vid, key, len(bundle.chunks), False)


def test_lexical_roundtrip_real_pg(db, artifact, store, record_testsuite_property):
    record_testsuite_property("retrieval_test_database", db.database)
    record_testsuite_property(
        "retrieval_inputs", "SYNTHETIC Markdown + SyntheticS3; real cr_app LOGIN"
    )
    run, snapshot, _ = artifact(
        "中文检索 LangGraph StateGraph graph.add_node fencing_token 😀\r\n末尾", max_chars=16000
    )
    result = publish_bundle(run, db.app, db.a.context, store)
    for query in ["中文检索", "LangGraph", "StateGraph", "graph.add_node", "fencing_token"]:
        hits = search_keywords(db.app, db.a.context, query, top_k=1)
        assert len(hits) == 1 and hits[0].source_version_id == result.source_version_id
        assert hits[0].keyword_score > 0
        assert read_evidence(db.app, db.a.context, store, hits[0]) == snapshot.verify()
    assert not search_keywords(db.app, db.a.context, "utterlyunmatchedword")
    assert not search_keywords(db.app, db.a.context, "😀 ;| !")
    with workspace_session(db.app, db.a.context) as session:
        assert session.execute(text("SELECT current_user, session_user")).one() == (
            "cr_app",
            "cr_app",
        )
        c = session.scalars(
            select(Chunk).where(Chunk.source_version_id == result.source_version_id)
        ).one()
        assert c.tokenized_text == index_text(c.text) and c.tsvector
        version = session.get(SourceVersion, result.source_version_id)
        assert version.index_config_version.startswith(KEYWORD_VERSION + ":")


def test_stable_ordering(db, artifact, store):
    results = [
        publish_bundle(
            artifact("tieprobe\ntieprobe\n", max_chars=9)[0], db.app, db.a.context, store
        )
        for _ in range(2)
    ]
    hits = search_keywords(db.app, db.a.context, "tieprobe", top_k=4)
    assert len(hits) == 4 and len({h.keyword_score for h in hits}) == 1
    assert hits == search_keywords(db.app, db.a.context, "tieprobe", top_k=4)
    expected_sources = sorted(r.source_id for r in results)
    assert [h.source_id for h in hits] == [s for s in expected_sources for _ in range(2)]
    assert [h.locator.char_start for h in hits] == [0, 9, 0, 9]


def test_search_rejects_complete_unicode_wire_overflow(db, artifact, store):
    # Each chunk is within the formal 16000-code-point limit. UTF-8 fits, escaped
    # JSON does not; this is explicitly synthetic input on real PostgreSQL/cr_app.
    piece = "sizerule " + "中😀" * 7995 + "\n"
    assert len(piece) == 16000
    publish_bundle(artifact(piece * 20, max_chars=16000)[0], db.app, db.a.context, store)
    with pytest.raises(SourceError, match="response_too_large"):
        search_keywords(db.app, db.a.context, "sizerule", top_k=20)


def test_all_filters_before_limit_and_historical_evidence(db, artifact, store):
    path = uuid4().hex + ".md"
    old = publish_bundle(
        artifact("filterneedle extrarelevance", path=path, max_chars=100)[0],
        db.app,
        db.a.context,
        store,
    )
    old_ref = reference(db, old)
    new = publish_bundle(
        artifact("filterneedle", path=path, commit="b" * 40, max_chars=100)[0],
        db.app,
        db.a.context,
        store,
    )
    # Every decoy matches more query terms than the only eligible active version.
    foreign = publish_bundle(
        artifact("filterneedle extrarelevance", max_chars=100)[0], db.app, db.b.context, store
    )
    for status in ["disabled", "deleted", "pending", "inactive", "tombstoned"]:
        result = publish_bundle(
            artifact("filterneedle extrarelevance", max_chars=100)[0], db.app, db.a.context, store
        )
        with workspace_session(db.app, db.a.context) as session:
            source = session.get(Source, result.source_id)
            if status in {"inactive", "tombstoned"}:
                source.active_version_id = None
                session.flush()
                if status == "tombstoned":
                    session.get(SourceVersion, result.source_version_id).index_status = "deleted"
            else:
                source.status = status
    hits = search_keywords(db.app, db.a.context, "filterneedle extrarelevance", top_k=1)
    assert len(hits) == 1 and hits[0].source_version_id == new.source_version_id
    assert foreign.source_id != new.source_id
    assert read_evidence(db.app, db.a.context, store, old_ref) == "filterneedle extrarelevance"
    assert read_evidence(db.app, db.a.context, store, hits[0]) == "filterneedle"


def test_legacy_gets_new_version_without_mutating_seal(db, artifact, store):
    run, snapshot, bundle = artifact("legacyneedle 中文证据😀", max_chars=100)
    old = legacy(db, store, snapshot, bundle)
    ref = reference(db, old)
    assert not search_keywords(db.app, db.a.context, "legacyneedle")
    assert read_evidence(db.app, db.a.context, store, ref) == snapshot.verify()
    new = publish_bundle(run, db.app, db.a.context, store)
    assert (
        not new.reused
        and new.source_id == old.source_id
        and new.source_version_id != old.source_version_id
    )
    assert (
        search_keywords(db.app, db.a.context, "legacyneedle")[0].source_version_id
        == new.source_version_id
    )
    assert read_evidence(db.app, db.a.context, store, ref) == snapshot.verify()
    with workspace_session(db.app, db.a.context) as session:
        old_c = session.get(Chunk, ref.chunk_id)
        assert old_c.tokenized_text == "" and old_c.locator_json == ref.locator.model_dump(
            mode="json"
        )


@pytest.mark.parametrize("part", ["snapshot.bin", "chunks.json", "manifest.json"])
@pytest.mark.parametrize("fault", ["missing", "corrupt"])
def test_missing_or_corrupt_objects(db, artifact, store, part, fault):
    result = publish_bundle(
        artifact("objectneedle😀\r\n", max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, result)
    key = result.object_key.removesuffix("manifest.json") + part
    if fault == "missing":
        del store.client.data[key]
    else:
        store.client.data[key] = b"corrupted"
    with pytest.raises(PublicationError, match="object_verification_failed"):
        read_evidence(db.app, db.a.context, store, ref)


@pytest.mark.parametrize("field", ["source_id", "source_version_id", "chunk_id", "text", "locator"])
def test_tampered_reference(db, artifact, store, field):
    result = publish_bundle(
        artifact("tamperneedle😀", max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, result)
    value = (
        uuid4()
        if field.endswith("id")
        else ("wrong" if field == "text" else ref.locator.model_copy(update={"byte_end": 99999}))
    )
    store.client.gets.clear()
    with pytest.raises(SourceError, match="evidence_(unavailable|reference_mismatch)"):
        read_evidence(db.app, db.a.context, store, ref.model_copy(update={field: value}))
    assert not store.client.gets


@pytest.mark.parametrize("status", ["disabled", "deleted"])
def test_inaccessible_sources_deny_historical_reads(db, artifact, store, status):
    result = publish_bundle(artifact("deniedneedle", max_chars=100)[0], db.app, db.a.context, store)
    ref = reference(db, result)
    with workspace_session(db.app, db.a.context) as session:
        session.get(Source, result.source_id).status = status
    store.client.gets.clear()
    with pytest.raises(SourceError, match="evidence_unavailable"):
        read_evidence(db.app, db.a.context, store, ref)
    assert not store.client.gets
    assert not search_keywords(db.app, db.a.context, "deniedneedle")


def test_authorization_before_object_reads_and_after_revocation(db, artifact, store):
    result = publish_bundle(artifact("authneedle", max_chars=100)[0], db.app, db.a.context, store)
    ref = reference(db, result)
    store.client.gets.clear()
    wrong = WorkspaceContext(db.b.w, db.a.u)
    for identity, error in [(wrong, PermissionError), (db.b.context, SourceError)]:
        with pytest.raises(error):
            read_evidence(db.app, identity, store, ref)
        assert not store.client.gets
    with pytest.raises(PermissionError):
        search_keywords(db.app, wrong, "authneedle")
    with pytest.raises(PermissionError):
        search_keywords(db.app, wrong, "😀")
    with pytest.raises(RuntimeError, match="restricted cr_app"):
        search_keywords(db.owner, db.a.context, "authneedle")

    class RevokingObjects(SnapshotObjects):
        def load(self, *args):
            saved = super().load(*args)
            with workspace_session(db.app, db.a.context) as session:
                session.get(Source, result.source_id).status = "disabled"
            return saved

    with pytest.raises(SourceError, match="evidence_unavailable"):
        read_evidence(db.app, db.a.context, RevokingObjects(store.client, store.bucket), ref)


def test_tombstoned_historical_version_denied(db, artifact, store):
    path = uuid4().hex + ".md"
    old = publish_bundle(artifact("historicneedle", path=path)[0], db.app, db.a.context, store)
    ref = reference(db, old)
    publish_bundle(
        artifact("newhistoricneedle", path=path, commit="b" * 40)[0], db.app, db.a.context, store
    )
    with workspace_session(db.app, db.a.context) as session:
        session.get(SourceVersion, old.source_version_id).index_status = "deleted"
    store.client.gets.clear()
    with pytest.raises(SourceError, match="evidence_unavailable"):
        read_evidence(db.app, db.a.context, store, ref)
    assert not store.client.gets


@pytest.mark.parametrize("fault", ["locator", "config", "redirect_key", "oversize"])
def test_structured_object_tampering(db, artifact, store, fault):
    result = publish_bundle(
        artifact("structuredneedle😀", max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, result)
    manifest = json.loads(store.client.data[result.object_key])
    if fault == "locator":
        key = manifest["bundle_key"]
        bundle = json.loads(store.client.data[key])
        bundle["chunks"][0]["locator"]["line_start"] = 99
        store.client.data[key] = json.dumps(bundle).encode()
    else:
        if fault == "config":
            manifest["index_config"]["retrieval_index"]["tokenizer"] = "untrusted"
        elif fault == "redirect_key":
            manifest["raw_key"] = "infrastructure-checks/forbidden"
        if fault == "oversize":
            store.client.data[result.object_key] = b" " * 1_048_577
        else:
            store.client.data[result.object_key] = json.dumps(manifest).encode()
    store.client.gets.clear()
    with pytest.raises(PublicationError, match="object_verification_failed"):
        read_evidence(db.app, db.a.context, store, ref)
    assert all(k.startswith(f"sources/{db.a.w}/") for k in store.client.gets)


def test_self_consistent_other_snapshot_rejected_by_db_binding(db, artifact, store):
    result = publish_bundle(
        artifact("bindingneedle", max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, result)
    _, different, bundle = artifact("different input", max_chars=100)
    other_key = store.stage(db.a.context, different, bundle).object_key
    other = json.loads(store.client.data[other_key])
    target_prefix = result.object_key.removesuffix("manifest.json")
    other["raw_key"] = target_prefix + "snapshot.bin"
    other["bundle_key"] = target_prefix + "chunks.json"
    replaced_manifest = _json_bytes(other)
    store.client.data[result.object_key] = replaced_manifest
    store.client.data[other["raw_key"]] = different.raw
    store.client.data[other["bundle_key"]] = _json_bytes(bundle.model_dump(mode="json"))
    # The replacement is fully valid under its own manifest digest, including
    # blob hashes, metadata and deterministic chunks. The old DB anchor rejects it.
    from dataclasses import replace

    replacement = replace(result.object_reference, manifest_sha256=sha256(replaced_manifest))
    assert store.load(db.a.context, replacement)[0] == different
    with pytest.raises(SourceError, match="object_verification_failed"):
        read_evidence(db.app, db.a.context, store, ref)


def test_failed_keyword_publication_keeps_old_search_and_quote(db, artifact, store):
    path = uuid4().hex + ".md"
    old = publish_bundle(
        artifact("rollbackneedle", path=path, max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, old)
    run, _, _ = artifact("replacementneedle", path=path, commit="b" * 40, max_chars=100)

    def fail(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE sources SET"):
            raise RuntimeError("synthetic activation failure")

    event.listen(db.app, "before_cursor_execute", fail)
    try:
        with pytest.raises(PublicationError, match="database_publication_failed"):
            publish_bundle(run, db.app, db.a.context, store)
    finally:
        event.remove(db.app, "before_cursor_execute", fail)
    assert (
        search_keywords(db.app, db.a.context, "rollbackneedle")[0].source_version_id
        == old.source_version_id
    )
    assert not search_keywords(db.app, db.a.context, "replacementneedle")
    assert read_evidence(db.app, db.a.context, store, ref) == "rollbackneedle"
    assert len(store.client.data) == 6  # Candidate retained; no half-published index.


@pytest.mark.parametrize("top_k", [0, 21, True, 1.5, "1"])
def test_top_k_limits(db, top_k):
    with pytest.raises(SourceError, match="invalid_top_k"):
        search_keywords(db.app, db.a.context, "anything", top_k=top_k)


def test_controlled_cli(db, artifact, store, tmp_path, monkeypatch, capsys):
    result = publish_bundle(artifact("clineedle", max_chars=100)[0], db.app, db.a.context, store)
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://synthetic",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setenv("import_workspace_id", str(db.a.w))
    monkeypatch.setenv("import_actor_id", str(db.a.u))
    monkeypatch.setattr("cr_core.sources.search_cli.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.sources.search_cli.storage_client", lambda _: store.client)
    assert search_main(["query", "clineedle", "--top-k", "1"]) == 0
    hit = json.loads(capsys.readouterr().out)["hits"][0]
    assert hit["source_version_id"] == str(result.source_version_id)
    path = tmp_path / "reference.json"
    path.write_text(json.dumps(hit), encoding="utf-8")
    assert search_main(["evidence", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["restored_text"] == "clineedle"
    assert store.client.closed
    monkeypatch.setenv("import_actor_id", str(db.b.u))
    assert search_main(["evidence", str(path)]) == 1
    assert json.loads(capsys.readouterr().err)["error"] == "permission_denied"
    monkeypatch.delenv("import_actor_id")
    assert search_main(["query", "clineedle"]) == 1
    assert json.loads(capsys.readouterr().err)["error"] == "retrieval_failed"

"""Real isolated PostgreSQL/cr_app; every source/object is explicitly SYNTHETIC.

These tests inject object replacement and SDK HTTP faults. They do not validate
the existing server MinIO, business credentials, upstream fetch or deployment.
"""

import io
import json
from dataclasses import replace
from uuid import uuid4

import pytest
from cr_core.models import SourceVersion
from cr_core.sources.publication import (
    IMPORT_VERSION,
    INTEGRITY_FORMAT,
    LEGACY_FORMAT,
    MAX_BUNDLE_BYTES,
    MAX_MANIFEST_BYTES,
    ObjectReference,
    PublicationError,
    SnapshotObjects,
    _config_id,
    _index_config,
    _json_bytes,
    publish_bundle,
)
from cr_core.sources.retrieval import read_evidence, search_keywords
from cr_core.sources.snapshot import SourceError, sha256
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import select
from test_database import db as db
from test_source_publication import SyntheticS3
from test_source_publication import artifact as artifact
from test_source_retrieval import legacy, reference
from test_source_retrieval import store as store


@pytest.mark.integration
@pytest.mark.parametrize("part", ["manifest.json", "chunks.json", "snapshot.bin"])
@pytest.mark.parametrize("change", ["bytes", "missing", "oversize"])
def test_exact_bytes_missing_and_size_limits(db, artifact, store, part, change):
    result = publish_bundle(artifact()[0], db.app, db.a.context, store)
    ref = reference(db, result)
    key = result.object_key.removesuffix("manifest.json") + part
    if change == "bytes":
        before = store.client.data[key]
        if part.endswith(".json"):
            # Same JSON value, different serialization must still fail.
            after = json.dumps(json.loads(before), indent=2, ensure_ascii=False).encode()
            assert json.loads(before) == json.loads(after) and before != after
        else:
            after = before + b" "
        store.client.data[key] = after
    elif change == "missing":
        del store.client.data[key]
    else:
        # Bounded synthetic stream avoids allocating a 64 MiB fixture repeatedly.
        limits = {"manifest.json": MAX_MANIFEST_BYTES, "chunks.json": MAX_BUNDLE_BYTES}
        original = store.client.get_object

        class Oversize(io.BytesIO):
            def read(self, size=-1):
                assert size > 0
                assert size <= limits.get(part, 2_097_152) + 1
                return b" " * size

        def get_object(**kwargs):
            return {"Body": Oversize()} if kwargs["Key"] == key else original(**kwargs)

        store.client.get_object = get_object
    with pytest.raises(PublicationError, match="object_verification_failed"):
        read_evidence(db.app, db.a.context, store, ref)


@pytest.mark.integration
def test_manifest_anchor_checked_before_parsing_or_blob_reads(db, artifact, store):
    result = publish_bundle(artifact()[0], db.app, db.a.context, store)
    ref = reference(db, result)
    store.client.data[result.object_key] = b"not even json"
    store.client.gets.clear()
    with pytest.raises(PublicationError, match="object_verification_failed"):
        read_evidence(db.app, db.a.context, store, ref)
    assert store.client.gets == [result.object_key]


@pytest.mark.integration
@pytest.mark.parametrize("part", ["snapshot.bin", "chunks.json", "manifest.json"])
@pytest.mark.parametrize("fault", ["digest", "size", "bool_size"])
def test_blob_digest_and_sizes_are_enforced_before_parse(db, artifact, store, part, fault):
    # A trusted staging reference with pinned intentionally inconsistent manifest
    # isolates each blob check; no production DB anchor is rewritten.
    _, snapshot, bundle = artifact()
    staged = store.stage(db.a.context, snapshot, bundle)
    manifest = json.loads(store.client.data[staged.object_key])
    if part == "manifest.json":
        manifest["raw_key"] = f"sources/{db.b.w}/{uuid4()}/snapshot.bin"
    elif fault == "digest":
        manifest["blobs"][part]["sha256"] = "0" * 64
    else:
        manifest["blobs"][part]["size"] = True if fault == "bool_size" else 0
    data = _json_bytes(manifest)
    store.client.data[staged.object_key] = data
    trusted = replace(staged, manifest_sha256=sha256(data))
    with pytest.raises(PublicationError, match="object_verification_failed"):
        store.load(db.a.context, trusted)
    assert all(key.startswith(f"sources/{db.a.w}/") for key in store.client.gets)


@pytest.mark.integration
@pytest.mark.parametrize("target", ["nonselected", "whitespace"])
def test_nonselected_and_whitespace_chunks_are_bound(db, artifact, store, target):
    result = publish_bundle(artifact()[0], db.app, db.a.context, store)
    ref = reference(db, result)
    key = result.object_key.removesuffix("manifest.json") + "chunks.json"
    chunks = json.loads(store.client.data[key])
    assert len(chunks["chunks"]) > 1
    selected = (
        chunks["chunks"][-1]
        if target == "nonselected"
        else next(c for c in chunks["chunks"] if c["text"].isspace())
    )
    selected["text"] += "replacement"
    store.client.data[key] = _json_bytes(chunks)
    with pytest.raises(PublicationError, match="object_verification_failed"):
        read_evidence(db.app, db.a.context, store, ref)


@pytest.mark.parametrize(
    "format,digest",
    [
        (INTEGRITY_FORMAT, None),
        ("unknown", "a" * 64),
        (LEGACY_FORMAT, "a" * 64),
        (INTEGRITY_FORMAT, "A" * 64),
        (INTEGRITY_FORMAT, "a" * 63),
    ],
)
def test_invalid_reference_does_not_fallback(format, digest):
    with pytest.raises(PublicationError, match="object_reference_invalid"):
        ObjectReference("sources/synthetic/manifest.json", format, digest)


def test_untyped_reference_is_rejected_without_get():
    client = SyntheticS3()
    objects = SnapshotObjects(client, "synthetic")
    with pytest.raises(PublicationError, match="object_reference_invalid"):
        objects.load(WorkspaceContext(uuid4(), uuid4()), "sources/untrusted/manifest.json")
    assert client.gets == []


@pytest.mark.integration
@pytest.mark.parametrize("lexical", [False, True])
def test_legacy_fingerprint_read_and_new_publication_coexist(db, artifact, store, lexical):
    needle = "legacycoexistindexed" if lexical else "legacycoexistunindexed"
    run, snapshot, bundle = artifact(needle + " 中文", max_chars=100)
    old = legacy(db, store, snapshot, bundle, lexical=lexical)
    ref = reference(db, old)
    with workspace_session(db.app, db.a.context) as session:
        row = session.get(SourceVersion, old.source_version_id)
        old_config = row.index_config_version
        assert row.storage_format == LEGACY_FORMAT and row.manifest_sha256 is None
    # Historical fingerprint excludes storage_format and preserves its old prefix.
    assert "storage_format" not in _index_config(snapshot, bundle, lexical=lexical)
    assert old_config == _config_id(snapshot, bundle, lexical=lexical)
    before = dict(store.client.data)
    assert read_evidence(db.app, db.a.context, store, ref) == ref.text
    new = publish_bundle(run, db.app, db.a.context, store)
    assert not new.reused and new.source_version_id != old.source_version_id
    assert (
        search_keywords(db.app, db.a.context, needle)[0].source_version_id == new.source_version_id
    )
    assert all(store.client.data[key] == data for key, data in before.items())
    assert read_evidence(db.app, db.a.context, store, ref) == ref.text
    with workspace_session(db.app, db.a.context) as session:
        row = session.get(SourceVersion, old.source_version_id)
        assert row.index_config_version == old_config and row.manifest_sha256 is None


@pytest.mark.integration
def test_new_format_cannot_be_read_as_legacy(db, artifact, store):
    staged = store.stage(db.a.context, *artifact()[1:])
    with pytest.raises(PublicationError, match="object_verification_failed"):
        store.load(db.a.context, ObjectReference(staged.object_key, LEGACY_FORMAT, None))
    manifest = json.loads(store.client.data[staged.object_key])
    manifest["schema_version"] = IMPORT_VERSION
    data = _json_bytes(manifest)
    store.client.data[staged.object_key] = data
    with pytest.raises(PublicationError, match="object_verification_failed"):
        store.load(db.a.context, replace(staged, manifest_sha256=sha256(data)))


@pytest.mark.integration
def test_reference_change_during_read_is_detected(db, artifact, store, monkeypatch):
    from cr_core.sources import retrieval

    result = publish_bundle(artifact()[0], db.app, db.a.context, store)
    ref = reference(db, result)
    authorize = retrieval._authorized_reference
    calls = 0

    def changed(*args):
        nonlocal calls
        saved = authorize(*args)
        calls += 1
        # Simulated changed authorization snapshot: real DB seal forbids this DML.
        return replace(saved, manifest_sha256="f" * 64) if calls == 2 else saved

    monkeypatch.setattr(retrieval, "_authorized_reference", changed)
    with pytest.raises(SourceError, match="evidence_version_mismatch"):
        read_evidence(db.app, db.a.context, store, ref)
    assert calls == 2


@pytest.mark.integration
def test_overwrite_during_read_never_returns_replacement(db, artifact, store):
    result = publish_bundle(artifact()[0], db.app, db.a.context, store)
    ref = reference(db, result)
    original = store.client.get_object

    def get_object(**kwargs):
        response = original(**kwargs)
        if kwargs["Key"] == result.object_key:
            key = result.object_key.removesuffix("manifest.json") + "snapshot.bin"
            store.client.data[key] = b"coherent replacement is not the sealed snapshot"
        return response

    store.client.get_object = get_object
    with pytest.raises(PublicationError, match="object_verification_failed"):
        read_evidence(db.app, db.a.context, store, ref)
    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.scalar(
                select(SourceVersion.manifest_sha256).where(
                    SourceVersion.id == result.source_version_id
                )
            )
            == result.manifest_sha256
        )


@pytest.mark.parametrize("field", ["index_config", "snapshot", "manifest"])
@pytest.mark.parametrize("value", [[], 12, None])
def test_legacy_malformed_dictionary_fields_have_safe_errors(artifact, field, value):
    identity = WorkspaceContext(uuid4(), uuid4())
    store = SnapshotObjects(SyntheticS3(), "synthetic")
    _, snapshot, bundle = artifact()
    staged = store.stage(identity, snapshot, bundle)
    prefix = staged.object_key.removesuffix("manifest.json")
    manifest = store._manifest(identity, prefix, snapshot, bundle, None, LEGACY_FORMAT)
    if field == "manifest":
        manifest = value
    else:
        manifest[field] = value
    store.client.data[staged.object_key] = _json_bytes(manifest)
    with pytest.raises(PublicationError, match="object_verification_failed"):
        store.load(identity, ObjectReference(staged.object_key, LEGACY_FORMAT, None))


@pytest.mark.integration
def test_old_report_keeps_fixed_reference_after_refresh_and_object_loss(db, artifact, store):
    from cr_core.research.report import build_deterministic_report, load_report, persist_report
    from cr_core.research.tasks import claim_run, create_task

    path = uuid4().hex + ".md"
    old = publish_bundle(
        artifact("reportneedle original", path=path, max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, old)
    goal = "synthetic original report"

    def restore(item):
        return read_evidence(db.app, db.a.context, store, item)

    draft = build_deterministic_report(goal, (ref,), restore)
    task = create_task(db.app, db.a.context, goal, task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-integrity-report")
    persist_report(db.app, db.a.context, lease, draft, outcome="succeeded")
    before = load_report(db.app, db.a.context, task.task_id)
    newer = publish_bundle(
        artifact("reportneedle new", path=path, commit="b" * 40, max_chars=100)[0],
        db.app,
        db.a.context,
        store,
    )
    assert newer.source_id == old.source_id and newer.source_version_id != old.source_version_id
    assert load_report(db.app, db.a.context, task.task_id) == before
    assert before["citations"][0]["source_version_id"] == old.source_version_id
    assert read_evidence(db.app, db.a.context, store, ref) == "reportneedle original"
    del store.client.data[old.object_key]
    # Stored report stays immutable; fresh evidence/report generation must fail.
    assert load_report(db.app, db.a.context, task.task_id) == before
    with pytest.raises(PublicationError, match="object_verification_failed"):
        build_deterministic_report(goal, (ref,), restore)

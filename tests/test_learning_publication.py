import base64
import hashlib
import json
from datetime import UTC, datetime

import pytest
from cr_core import learning_publication
from cr_core.learning_catalog import reviewed_learning_document
from cr_core.preparation_execution import PreparationSourceMissing, _select_sources
from cr_core.sources.acquire import validate_url
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.snapshot import (
    AcquisitionConfig,
    Snapshot,
    SnapshotMetadata,
    SourceError,
    sha256,
)
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from test_database import db as db
from test_source_publication import SyntheticS3


def test_java_preparation_has_a_reviewed_immutable_source():
    document = reviewed_learning_document("Java")
    assert document is not None
    source = validate_url(document.url)
    assert source.repository_uri == "https://github.com/doocs/advanced-java"
    assert source.commit_sha == document.commit
    assert source.path == document.file


def test_reviewed_document_falls_back_to_the_same_commit_on_raw_read_failure(monkeypatch):
    document = reviewed_learning_document("Java")
    raw = b"# Java\n\nA technical reference.\n"

    def raw_unavailable(*_args):
        raise SourceError("read_failure")

    def github_contents(target):
        assert target == (
            f"/repos/{document.repository}/contents/{document.file}?ref={document.commit}"
        )
        blob = b"blob " + str(len(raw)).encode() + b"\0" + raw
        return json.dumps(
            {
                "encoding": "base64",
                "type": "file",
                "path": document.file,
                "sha": hashlib.sha1(blob, usedforsecurity=False).hexdigest(),
                "size": len(raw),
                "content": base64.b64encode(raw).decode(),
            }
        ).encode()

    monkeypatch.setattr(learning_publication, "acquire_markdown", raw_unavailable)
    monkeypatch.setattr(learning_publication, "_read_github_json", github_contents, raising=False)
    snapshot = learning_publication.acquire_reviewed_document(document)
    assert snapshot.raw == raw
    assert snapshot.metadata.request_url == document.url
    assert snapshot.metadata.final_url == "https://api.github.com" + document.contents_target
    snapshot.verify()
    restored = SnapshotMetadata.model_validate_json(snapshot.metadata.model_dump_json())
    assert restored == snapshot.metadata


@pytest.mark.integration
def test_reviewed_document_publication_is_idempotent_and_workspace_bound(db, monkeypatch):
    document = reviewed_learning_document("React")
    raw = b"# React components for interview preparation"
    calls = []

    def acquire(url, config):
        assert url == document.url
        assert config.max_attempts == 1
        calls.append(url)
        return Snapshot(
            raw=raw,
            metadata=SnapshotMetadata(
                source=validate_url(url),
                request_url=url,
                final_url=url,
                fetched_at=datetime.now(UTC),
                content_sha256=sha256(raw),
                byte_count=len(raw),
                acquisition=AcquisitionConfig(),
            ),
        )

    monkeypatch.setattr(learning_publication, "acquire_markdown", acquire)
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic-private-bucket")
    publish = learning_publication.publish_learning_document
    role = {"title": "React", "description": "React"}
    with workspace_session(db.app, db.a.context, read_only=True) as session:
        with pytest.raises(PreparationSourceMissing) as missing:
            _select_sources(session, db.a.context, role)
        assert missing.value.topic == "React"
    first = publish(db.app, db.a.context, objects, "React")
    status = learning_publication.reviewed_snapshot_status
    assert status(db.app, db.a.context, "React")["source_version_id"] == first.source_version_id
    assert status(db.app, db.b.context, "React")["source_version_id"] is None
    with workspace_session(db.app, db.a.context, read_only=True) as session:
        assert _select_sources(session, db.a.context, role) == (
            [document.url],
            [first.source_version_id],
        )
    first_puts = len(client.puts)
    repeated = publish(db.app, db.a.context, objects, "React")
    assert repeated.reused
    assert repeated.source_version_id == first.source_version_id
    assert len(client.puts) == first_puts
    other = publish(db.app, db.b.context, objects, "React")
    assert other.source_version_id != first.source_version_id
    with pytest.raises(SourceError, match="learning_snapshot_not_reviewed"):
        publish(db.app, db.a.context, objects, "Vue")
    assert len(calls) == 3


@pytest.mark.integration
def test_pinned_and_candidate_markdown_urls_pass_the_model_url_contract(db):
    document = reviewed_learning_document("Java")
    assert document is not None
    candidate = (
        "https://raw.githubusercontent.com/other/repo/"
        "0123456789abcdef0123456789abcdef01234567/README.md"
    )
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT public.cr_model_url_json(CAST(:url AS jsonb))"),
                {"url": json.dumps(document.url)},
            ).scalar_one()
            is True
        )
        assert (
            conn.execute(
                text("SELECT public.cr_model_urls_json(CAST(:urls AS jsonb))"),
                {"urls": json.dumps([document.url])},
            ).scalar_one()
            is True
        )
        # Collected candidates share the same URL shape; malformed forms stay rejected.
        assert (
            conn.execute(
                text("SELECT public.cr_model_url_json(CAST(:url AS jsonb))"),
                {"url": json.dumps(candidate)},
            ).scalar_one()
            is True
        )
        for bad in (
            candidate.replace("/0123456789abcdef0123456789abcdef01234567/", "/main/"),
            candidate.replace("README.md", "notes.md"),
            candidate.replace("README.md", "README.md?raw=1"),
            candidate.replace("other/repo", "../repo"),
        ):
            assert (
                conn.execute(
                    text("SELECT public.cr_model_url_json(CAST(:url AS jsonb))"),
                    {"url": json.dumps(bad)},
                ).scalar_one()
                is False
            )

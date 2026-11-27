"""Fetch and publish a single reviewed learning document."""

import base64
import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import Engine, text

from cr_core.learning_catalog import LearningDocument, reviewed_learning_document
from cr_core.learning_discovery import LearningDiscoveryError, _read_github_json
from cr_core.sources.acquire import acquire_markdown, validate_url
from cr_core.sources.markdown import chunk_markdown
from cr_core.sources.publication import PublicationResult, SnapshotObjects, publish_snapshot
from cr_core.sources.snapshot import (
    AcquisitionConfig,
    Snapshot,
    SnapshotMetadata,
    SourceError,
    sha256,
)
from cr_core.tenancy import WorkspaceContext, workspace_session


def reviewed_snapshot_status(engine, identity, topic):
    document = reviewed_learning_document(topic)
    if document is None:
        return None
    with workspace_session(engine, identity, read_only=True) as session:
        version = session.scalar(
            text("""
            SELECT v.id FROM sources s JOIN source_versions v
              ON v.workspace_id=s.workspace_id AND v.source_id=s.id AND v.id=s.active_version_id
            WHERE s.workspace_id=:workspace AND s.canonical_uri=:uri
              AND s.kind='repository' AND s.status='active' AND s.access_scope='workspace'
              AND v.commit_sha=:commit AND v.index_status='ready' AND v.published_at IS NOT NULL
              AND v.storage_format='sha256-v1'
            """),
            {
                "workspace": identity.workspace_id,
                "uri": f"https://github.com/{document.repository}#README.md",
                "commit": document.commit,
            },
        )
    return {
        "url": f"https://github.com/{document.repository}/blob/{document.commit}/README.md",
        "source_version_id": version,
    }


def acquire_reviewed_document(document: LearningDocument) -> Snapshot:
    config = AcquisitionConfig(max_attempts=1, max_bytes=262144, body_timeout=5.0)
    try:
        return acquire_markdown(document.url, config)
    except SourceError as exc:
        if exc.code not in {
            "read_failure",
            "connection_failure",
            "network_timeout",
            "body_timeout",
        }:
            raise

    try:
        data = json.loads(_read_github_json(document.contents_target))
        if (
            not isinstance(data, dict)
            or data.get("type") != "file"
            or data.get("path") != "README.md"
            or data.get("encoding") != "base64"
            or type(data.get("size")) is not int
            or not 0 < data["size"] <= config.max_bytes
            or not isinstance(data.get("content"), str)
        ):
            raise ValueError()
        raw = base64.b64decode(data["content"].replace("\n", ""), validate=True)
        blob_header = f"blob {len(raw)}\0".encode("ascii")
        if len(raw) != data["size"] or hashlib.sha1(
            blob_header + raw, usedforsecurity=False
        ).hexdigest() != data.get("sha"):
            raise ValueError()
    except LearningDiscoveryError as exc:
        raise SourceError(exc.code) from None
    except (ValueError, RecursionError):
        raise SourceError("learning_search_invalid_response") from None
    snapshot = Snapshot(
        raw=raw,
        metadata=SnapshotMetadata(
            source=validate_url(document.url),
            request_url=document.url,
            final_url="https://api.github.com" + document.contents_target,
            fetched_at=datetime.now(UTC),
            content_sha256=sha256(raw),
            byte_count=len(raw),
            acquisition=config.model_copy(update={"version": "github-contents-readme-v1"}),
        ),
    )
    snapshot.verify()
    return snapshot


def publish_learning_document(
    engine: Engine, identity: WorkspaceContext, objects: SnapshotObjects, topic: str
) -> PublicationResult:
    document = reviewed_learning_document(topic)
    if document is None:
        raise SourceError("learning_snapshot_not_reviewed")
    snapshot = acquire_reviewed_document(document)
    if snapshot.metadata.request_url != document.url:
        raise SourceError("snapshot_identity_mismatch")
    return publish_snapshot(snapshot, chunk_markdown(snapshot), engine, identity, objects)

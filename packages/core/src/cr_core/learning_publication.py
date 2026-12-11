"""Fetch and publish a single reviewed learning document."""

import base64
import hashlib
import json
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from sqlalchemy import Engine, text

from cr_core.learning_catalog import LearningDocument, reviewed_learning_document
from cr_core.learning_discovery import LearningDiscoveryError, _read_github_json
from cr_core.sources.acquire import acquire_markdown, parse_github_raw_url, validate_url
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


def candidate_readme_url(repository: str) -> str:
    """Resolve a discovered repository to its README at the current default-branch commit."""
    try:
        data = json.loads(_read_github_json(f"/repos/{repository}/readme"))
        if (
            not isinstance(data, dict)
            or data.get("type") != "file"
            or data.get("name") != "README.md"
        ):
            raise ValueError()
        source_url = data.get("html_url")
        if not isinstance(source_url, str) or len(source_url) > 2048:
            raise ValueError()
        parsed = urlsplit(source_url)
        match = re.fullmatch(
            re.escape(f"/{repository}/blob/") + r"([0-9a-f]{40})/README\.md",
            parsed.path,
            re.IGNORECASE,
        )
        if (
            parsed.scheme != "https"
            or parsed.netloc != "github.com"
            or parsed.query
            or parsed.fragment
            or "\\" in source_url
            or match is None
        ):
            raise ValueError()
    except LearningDiscoveryError as exc:
        raise SourceError(exc.code) from None
    except (ValueError, RecursionError):
        raise SourceError("learning_search_invalid_response") from None
    return f"https://raw.githubusercontent.com/{repository}/{match[1]}/README.md"


def publish_candidate_document(
    engine: Engine, identity: WorkspaceContext, objects: SnapshotObjects, repository: str
) -> PublicationResult:
    url = candidate_readme_url(repository)
    if parse_github_raw_url(url).repository_uri != f"https://github.com/{repository}":
        raise SourceError("snapshot_identity_mismatch")
    config = AcquisitionConfig(max_attempts=1, max_bytes=262144, body_timeout=5.0)
    snapshot = acquire_markdown(url, config)
    if snapshot.metadata.request_url != url:
        raise SourceError("snapshot_identity_mismatch")
    return publish_snapshot(snapshot, chunk_markdown(snapshot), engine, identity, objects)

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
                "uri": f"https://github.com/{document.repository}#{document.file}",
                "commit": document.commit,
            },
        )
    return {
        "url": (
            f"https://github.com/{document.repository}/blob/{document.commit}/{document.file}"
        ),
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
            or data.get("path") != document.file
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
            acquisition=config.model_copy(update={"version": "github-contents-file-v1"}),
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
    """Resolve a discovered repository to its README at the default branch's current commit."""
    try:
        data = json.loads(_read_github_json(f"/repos/{repository}/readme"))
        if (
            not isinstance(data, dict)
            or data.get("type") != "file"
            or data.get("name") != "README.md"
        ):
            raise ValueError()
        path = data.get("path")
        download_url = data.get("download_url")
        if (
            not isinstance(path, str)
            or path != "README.md"
            or not isinstance(download_url, str)
            or len(download_url) > 2048
        ):
            raise ValueError()
        parsed = urlsplit(download_url)
        match = re.fullmatch(
            re.escape(f"/{repository}/") + r"([^/]+)/README\.md",
            parsed.path,
            re.IGNORECASE,
        )
        if (
            parsed.scheme != "https"
            or parsed.netloc != "raw.githubusercontent.com"
            or parsed.query
            or parsed.fragment
            or "\\" in download_url
            or match is None
        ):
            raise ValueError()
    except LearningDiscoveryError as exc:
        raise SourceError(exc.code) from None
    except (ValueError, RecursionError):
        raise SourceError("learning_search_invalid_response") from None
    # The README endpoint returns a branch name; resolve it to an immutable commit.
    try:
        commit = json.loads(_read_github_json(f"/repos/{repository}/commits/{match[1]}"))
        if (
            not isinstance(commit, dict)
            or not isinstance(commit.get("sha"), str)
            or not re.fullmatch(r"[0-9a-f]{40}", commit["sha"])
        ):
            raise ValueError()
    except LearningDiscoveryError as exc:
        raise SourceError(exc.code) from None
    except (ValueError, RecursionError):
        raise SourceError("learning_search_invalid_response") from None
    return f"https://raw.githubusercontent.com/{repository}/{commit['sha']}/README.md"


def publish_candidate_document(
    engine: Engine, identity: WorkspaceContext, objects: SnapshotObjects, repository: str
) -> PublicationResult:
    url = candidate_readme_url(repository)
    if parse_github_raw_url(url).repository_uri != f"https://github.com/{repository}":
        raise SourceError("snapshot_identity_mismatch")
    config = AcquisitionConfig(max_attempts=1, max_bytes=262144, body_timeout=5.0)
    try:
        snapshot = acquire_markdown(url, config)
    except SourceError as exc:
        if exc.code not in {
            "read_failure",
            "connection_failure",
            "network_timeout",
            "body_timeout",
        }:
            raise
        snapshot = acquire_candidate_contents(repository, url, config)
    if snapshot.metadata.request_url != url:
        raise SourceError("snapshot_identity_mismatch")
    return publish_snapshot(snapshot, chunk_markdown(snapshot), engine, identity, objects)


def acquire_candidate_contents(repository: str, url: str, config: AcquisitionConfig) -> Snapshot:
    """Same-commit contents API fallback when raw.githubusercontent.com is unreachable."""
    commit = parse_github_raw_url(url).commit_sha
    try:
        data = json.loads(_read_github_json(f"/repos/{repository}/contents/README.md?ref={commit}"))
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
            source=parse_github_raw_url(url),
            request_url=url,
            final_url="https://api.github.com"
            + f"/repos/{repository}/contents/README.md?ref={commit}",
            fetched_at=datetime.now(UTC),
            content_sha256=sha256(raw),
            byte_count=len(raw),
            acquisition=config.model_copy(update={"version": "github-contents-readme-v1"}),
        ),
    )
    snapshot.verify()
    return snapshot

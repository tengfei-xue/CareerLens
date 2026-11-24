"""Fetch and publish a single reviewed learning document."""

from sqlalchemy import Engine

from cr_core.learning_catalog import reviewed_learning_document
from cr_core.sources.acquire import acquire_markdown
from cr_core.sources.markdown import chunk_markdown
from cr_core.sources.publication import PublicationResult, SnapshotObjects, publish_snapshot
from cr_core.sources.snapshot import AcquisitionConfig, SourceError
from cr_core.tenancy import WorkspaceContext


def publish_learning_document(
    engine: Engine, identity: WorkspaceContext, objects: SnapshotObjects, topic: str
) -> PublicationResult:
    document = reviewed_learning_document(topic)
    if document is None:
        raise SourceError("learning_snapshot_not_reviewed")
    snapshot = acquire_markdown(
        document.url, AcquisitionConfig(max_attempts=1, max_bytes=262144, body_timeout=5.0)
    )
    if snapshot.metadata.request_url != document.url:
        raise SourceError("snapshot_identity_mismatch")
    return publish_snapshot(snapshot, chunk_markdown(snapshot), engine, identity, objects)

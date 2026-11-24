"""Fetch and publish a single reviewed learning document."""

from sqlalchemy import Engine, text

from cr_core.learning_catalog import reviewed_learning_document
from cr_core.sources.acquire import acquire_markdown
from cr_core.sources.markdown import chunk_markdown
from cr_core.sources.publication import PublicationResult, SnapshotObjects, publish_snapshot
from cr_core.sources.snapshot import AcquisitionConfig, SourceError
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

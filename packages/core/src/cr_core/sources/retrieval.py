"""Workspace lexical search and authorized, immutable evidence restoration."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine, func, or_, select

from cr_core.models import Chunk, Source, SourceVersion
from cr_core.sources.keywords import KEYWORD_VERSION, query_expression
from cr_core.sources.markdown import MarkdownLocator, restore_quote
from cr_core.sources.publication import ObjectReference, SnapshotObjects, _canonical_uri
from cr_core.sources.response import MAX_RESULT_BYTES, serialize_response
from cr_core.sources.snapshot import Contract, Snapshot, SourceError
from cr_core.sources.vector_index import HYBRID_VERSION
from cr_core.tenancy import WorkspaceContext, workspace_session


class EvidenceReference(Contract):
    source_id: UUID
    source_version_id: UUID
    chunk_id: UUID
    text: str
    locator: MarkdownLocator


class KeywordHit(EvidenceReference):
    keyword_score: float


@dataclass(frozen=True)
class SavedSourceText:
    text: str
    sha256: str
    byte_count: int


@dataclass(frozen=True)
class _SavedEvidence:
    object_key: str
    storage_format: str
    manifest_sha256: str | None
    content_hash: str
    commit_sha: str | None
    parser_version: str
    index_config_version: str
    fetched_at: datetime
    canonical_uri: str | None
    ordinal: int


def _accessible(identity: WorkspaceContext):
    return (
        Source.workspace_id == identity.workspace_id,
        SourceVersion.workspace_id == identity.workspace_id,
        Chunk.workspace_id == identity.workspace_id,
        Source.status == "active",
        SourceVersion.index_status == "ready",
        SourceVersion.published_at.is_not(None),
    )


def _joined():
    return (
        select(Chunk, SourceVersion, Source)
        .join(
            SourceVersion,
            (Chunk.workspace_id == SourceVersion.workspace_id)
            & (Chunk.source_version_id == SourceVersion.id),
        )
        .join(
            Source,
            (SourceVersion.workspace_id == Source.workspace_id)
            & (SourceVersion.source_id == Source.id),
        )
    )


def search_keywords(
    engine: Engine,
    identity: WorkspaceContext,
    query: str,
    *,
    top_k: int = 10,
    source_version_ids: tuple[UUID, ...] | None = None,
) -> tuple[KeywordHit, ...]:
    if type(top_k) is not int or not 1 <= top_k <= 20:
        raise SourceError("invalid_top_k")
    if source_version_ids is not None and (
        not source_version_ids or len(set(source_version_ids)) != len(source_version_ids)
    ):
        raise SourceError("invalid_source_filter")
    expression = query_expression(query)
    # Authorization is checked even for punctuation/emoji-only queries.
    with workspace_session(engine, identity) as session:
        if not expression:
            return ()
        tsquery = func.to_tsquery("simple", expression)
        score = func.ts_rank_cd(Chunk.tsvector, tsquery, 0).label("keyword_score")
        statement = (
            _joined()
            .add_columns(score)
            .where(
                *_accessible(identity),
                SourceVersion.id.in_(source_version_ids)
                if source_version_ids is not None
                else Source.active_version_id == SourceVersion.id,
                or_(
                    SourceVersion.index_config_version.startswith(KEYWORD_VERSION + ":"),
                    SourceVersion.index_config_version.startswith(HYBRID_VERSION + ":"),
                ),
                Chunk.tsvector.op("@@")(tsquery),
                func.char_length(Chunk.text) <= 16_000,
            )
            .order_by(score.desc(), Source.id, SourceVersion.id, Chunk.ordinal, Chunk.id)
            .limit(top_k)
        )
        hits = tuple(
            KeywordHit(
                source_id=source.id,
                source_version_id=version.id,
                chunk_id=chunk.id,
                text=chunk.text,
                locator=MarkdownLocator.model_validate(chunk.locator_json),
                keyword_score=float(rank),
            )
            for chunk, version, source, rank in session.execute(statement)
        )
    serialize_response({"success": True, "hits": [hit.model_dump(mode="json") for hit in hits]})
    return hits


def _authorized_reference(
    engine: Engine, identity: WorkspaceContext, ref: EvidenceReference
) -> _SavedEvidence:
    with workspace_session(engine, identity) as session:
        row = session.execute(
            _joined().where(
                *_accessible(identity),
                Source.id == ref.source_id,
                SourceVersion.id == ref.source_version_id,
                Chunk.id == ref.chunk_id,
            )
        ).one_or_none()
        if row is None:
            raise SourceError("evidence_unavailable")
        chunk, version, source = row
        if (
            chunk.text != ref.text
            or chunk.locator_json != ref.locator.model_dump(mode="json")
            or chunk.content_hash != ref.locator.chunk_sha256
        ):
            raise SourceError("evidence_reference_mismatch")
        # Copy only scalar data; no ORM instances escape the tenancy boundary.
        return _SavedEvidence(
            version.object_key,
            version.storage_format,
            version.manifest_sha256,
            version.content_hash,
            version.commit_sha,
            version.parser_version,
            version.index_config_version,
            version.fetched_at,
            source.canonical_uri,
            chunk.ordinal,
        )


def _load_authorized_snapshot(
    engine: Engine,
    identity: WorkspaceContext,
    objects: SnapshotObjects,
    reference: EvidenceReference,
) -> tuple[Snapshot, _SavedEvidence]:
    if not isinstance(reference, EvidenceReference):
        raise SourceError("invalid_evidence_reference")
    if len(reference.model_dump_json().encode()) > MAX_RESULT_BYTES:
        raise SourceError("evidence_reference_too_large")
    saved = _authorized_reference(engine, identity, reference)
    # This network read begins only after the authorization transaction has closed.
    snapshot, bundle, stored_config = objects.load(
        identity, ObjectReference(saved.object_key, saved.storage_format, saved.manifest_sha256)
    )
    if (
        snapshot.metadata.content_sha256 != saved.content_hash
        or snapshot.metadata.source.commit_sha != saved.commit_sha
        or bundle.config.parser_version != saved.parser_version
        or stored_config != saved.index_config_version
        or snapshot.metadata.fetched_at != saved.fetched_at
        or _canonical_uri(snapshot) != saved.canonical_uri
        or not 0 <= saved.ordinal < len(bundle.chunks)
    ):
        raise SourceError("evidence_version_mismatch")
    chunk = bundle.chunks[saved.ordinal]
    if chunk.text != reference.text or chunk.locator != reference.locator:
        raise SourceError("evidence_bundle_mismatch")
    # Do not release evidence if access was revoked while waiting for storage.
    if _authorized_reference(engine, identity, reference) != saved:
        raise SourceError("evidence_version_mismatch")
    return snapshot, saved


def read_evidence(
    engine: Engine,
    identity: WorkspaceContext,
    objects: SnapshotObjects,
    reference: EvidenceReference,
) -> str:
    snapshot, _ = _load_authorized_snapshot(engine, identity, objects, reference)
    return restore_quote(snapshot, reference.locator, reference.text)


def read_snapshot_markdown(
    engine: Engine,
    identity: WorkspaceContext,
    objects: SnapshotObjects,
    reference: EvidenceReference,
) -> SavedSourceText:
    """Return immutable source text only after authorizing the cited chunk."""
    snapshot, _ = _load_authorized_snapshot(engine, identity, objects, reference)
    text = snapshot.verify()
    return SavedSourceText(
        text=text, sha256=snapshot.metadata.content_sha256, byte_count=len(snapshot.raw)
    )

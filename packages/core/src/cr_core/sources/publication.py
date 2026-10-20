"""Controlled local publication: validated bundle -> private S3 -> atomic DB seal.

There are no object operations inside a database transaction. Failed/ambiguous DB
commits deliberately retain candidate objects: deleting them could break a commit
that succeeded remotely. Object keys are unique per attempt and never overwritten.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from cr_core.database import BASELINE_REVISION
from cr_core.models import Chunk, Source, SourceVersion
from cr_core.sources.embedding import EmbeddingBackend, embed_bundle, model_config_id
from cr_core.sources.keywords import KEYWORD_VERSION, RETRIEVAL_CONFIG, index_text
from cr_core.sources.markdown import ChunkBundle, MarkdownChunk, load_bundle, verify_bundle
from cr_core.sources.snapshot import Snapshot, SnapshotMetadata, SourceError, sha256
from cr_core.sources.vector_index import (
    FUSION_CONFIG,
    HYBRID_VERSION,
    check_model,
    check_vectors,
    register_model,
    write_vectors,
)
from cr_core.tenancy import WorkspaceContext, workspace_session

IMPORT_VERSION = "markdown-publication-v1"
MAX_MANIFEST_BYTES = 1_048_576


class PublicationError(SourceError):
    def __init__(self, code: str, retained_prefix: str | None = None):
        super().__init__(code)
        self.retained_prefix = retained_prefix


@dataclass(frozen=True)
class PublicationResult:
    source_id: UUID
    source_version_id: UUID
    object_key: str
    chunk_count: int
    reused: bool
    # Only populated when another publisher won after this attempt uploaded objects.
    retained_prefix: str | None = None


def _json_bytes(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _index_config(
    snapshot: Snapshot,
    bundle: ChunkBundle,
    *,
    lexical: bool = True,
    embedding_config: dict | None = None,
) -> dict:
    # The existing unique constraint lacks commit_sha: include it in the config ID
    # so equal bytes at two real commits never silently reuse the wrong provenance.
    config = {
        "import_version": IMPORT_VERSION,
        "chunking": bundle.config.model_dump(mode="json"),
        "acquisition": snapshot.metadata.acquisition.model_dump(mode="json"),
        "commit_sha": snapshot.metadata.source.commit_sha,
        "whitespace_policy": "omit-whitespace-only-rows-preserve-bundle-v1",
        "retrieval_index": RETRIEVAL_CONFIG if lexical else "none",
    }
    if embedding_config is not None:
        config.update(embedding=embedding_config, fusion=FUSION_CONFIG)
    return config


def _config_id(
    snapshot: Snapshot,
    bundle: ChunkBundle,
    *,
    lexical: bool = True,
    embedding_config: dict | None = None,
) -> str:
    prefix = (
        HYBRID_VERSION
        if embedding_config is not None
        else (KEYWORD_VERSION if lexical else IMPORT_VERSION)
    )
    return (
        prefix
        + ":"
        + sha256(
            _json_bytes(
                _index_config(snapshot, bundle, lexical=lexical, embedding_config=embedding_config)
            )
        )
    )


def _canonical_uri(snapshot: Snapshot) -> str:
    # Logical file identity across commits; not a branch URL and never fetched.
    source = snapshot.metadata.source
    return source.repository_uri + "#" + quote(source.path, safe="/-._~")


def _stored_chunks(bundle: ChunkBundle) -> tuple[MarkdownChunk, ...]:
    return tuple(chunk for chunk in bundle.chunks if chunk.text and not chunk.text.isspace())


def _validate_import(snapshot: Snapshot, bundle: ChunkBundle) -> None:
    if not _stored_chunks(bundle):
        raise PublicationError("empty_or_whitespace_document")
    # PostgreSQL text/JSONB cannot represent NUL; reject, never strip/replace it.
    if b"\x00" in snapshot.raw:
        raise PublicationError("postgres_text_nul_not_supported")


class SnapshotObjects:
    """Uses the existing configured boto3 S3 client, never creates buckets/policies.

    Requires GetObject/PutObject for sources/<workspace>/* only. The historical
    infrastructure-checks/* credentials are insufficient and fail closed.
    """

    def __init__(self, client, bucket: str):
        self.client = client
        self.bucket = bucket

    @staticmethod
    def _prefix(identity: WorkspaceContext, key: str) -> str:
        prefix = key.removesuffix("manifest.json")
        parts = prefix.split("/")
        try:
            valid = (
                len(parts) == 4
                and parts[0] == "sources"
                and parts[1] == str(identity.workspace_id)
                and str(UUID(parts[2])) == parts[2]
                and parts[3] == ""
                and key == prefix + "manifest.json"
            )
        except ValueError:
            valid = False
        if not valid:
            raise PublicationError("object_key_mismatch")
        return prefix

    def _read(self, key: str, limit: int) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        with response["Body"] as body:
            data = body.read(limit + 1)
        if len(data) > limit:
            raise PublicationError("object_too_large")
        return data

    def load(self, identity: WorkspaceContext, key: str) -> tuple[Snapshot, ChunkBundle, str]:
        """Caller must authorize the DB reference first. No DB/network overlap here.

        Supports historical unindexed manifests for fixed-version evidence only.
        All keys are derived locally; an object cannot redirect reads elsewhere.
        """
        prefix = self._prefix(identity, key)
        try:
            manifest = json.loads(self._read(key, MAX_MANIFEST_BYTES))
            metadata = SnapshotMetadata.model_validate_json(json.dumps(manifest["snapshot"]))
            snapshot = Snapshot(
                metadata=metadata,
                raw=self._read(prefix + "snapshot.bin", metadata.acquisition.max_bytes),
            )
            bundle = ChunkBundle.model_validate_json(self._read(prefix + "chunks.json", 67_108_864))
            verify_bundle(snapshot, bundle)
            config = manifest["index_config"]
            lexical = config["retrieval_index"] != "none"
            embedding_config = config.get("embedding")
            expected = {
                "schema_version": IMPORT_VERSION,
                "workspace_id": str(identity.workspace_id),
                "snapshot": metadata.model_dump(mode="json"),
                "index_config": _index_config(
                    snapshot, bundle, lexical=lexical, embedding_config=embedding_config
                ),
                "index_config_version": _config_id(
                    snapshot, bundle, lexical=lexical, embedding_config=embedding_config
                ),
                "raw_key": prefix + "snapshot.bin",
                "bundle_key": prefix + "chunks.json",
                "omitted_whitespace_ordinals": [
                    c.ordinal for c in bundle.chunks if not c.text or c.text.isspace()
                ],
            }
            if manifest != expected:
                raise PublicationError("object_manifest_mismatch")
            return snapshot, bundle, expected["index_config_version"]
        except (BotoCoreError, ClientError, OSError, ValueError, KeyError, TypeError, SourceError):
            raise PublicationError("object_verification_failed") from None

    def _read_equal(self, key: str, expected: bytes) -> None:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        with response["Body"] as body:
            actual = body.read(len(expected) + 1)
        if actual != expected:
            raise PublicationError("object_verification_mismatch")

    def stage(
        self,
        identity: WorkspaceContext,
        snapshot: Snapshot,
        bundle: ChunkBundle,
        embedding_config: dict | None = None,
    ) -> str:
        prefix = f"sources/{identity.workspace_id}/{uuid4()}/"
        config = _index_config(snapshot, bundle, embedding_config=embedding_config)
        manifest = {
            "schema_version": IMPORT_VERSION,
            "workspace_id": str(identity.workspace_id),
            "snapshot": snapshot.metadata.model_dump(mode="json"),
            "index_config": config,
            "index_config_version": _config_id(snapshot, bundle, embedding_config=embedding_config),
            "raw_key": prefix + "snapshot.bin",
            "bundle_key": prefix + "chunks.json",
            "omitted_whitespace_ordinals": [
                c.ordinal for c in bundle.chunks if not c.text or c.text.isspace()
            ],
        }
        objects = {
            prefix + "snapshot.bin": snapshot.raw,
            prefix + "chunks.json": _json_bytes(bundle.model_dump(mode="json")),
            prefix + "manifest.json": _json_bytes(manifest),
        }
        if len(objects[prefix + "manifest.json"]) > MAX_MANIFEST_BYTES:
            raise PublicationError("object_manifest_too_large")
        try:
            for key, data in objects.items():
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=data,
                    ContentType="application/octet-stream"
                    if key.endswith(".bin")
                    else "application/json",
                    IfNoneMatch="*",
                )
            for key, data in objects.items():
                self._read_equal(key, data)
        except (BotoCoreError, ClientError, OSError, SourceError):
            # Includes ambiguous PUT results. Do not overwrite or auto-delete on retry.
            raise PublicationError("object_stage_failed", prefix) from None
        return prefix + "manifest.json"

    def verify(
        self,
        identity: WorkspaceContext,
        key: str,
        snapshot: Snapshot,
        bundle: ChunkBundle,
        embedding_config: dict | None = None,
    ) -> None:
        # Keys originate from the DB; still bind to workspace and a strict generated shape.
        prefix = self._prefix(identity, key)
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            with response["Body"] as body:
                document = body.read(MAX_MANIFEST_BYTES + 1)
            if len(document) > MAX_MANIFEST_BYTES:
                raise PublicationError("object_manifest_invalid")
            manifest = json.loads(document)
            if not isinstance(manifest, dict):
                raise PublicationError("object_manifest_invalid")
            expected = {
                "schema_version": IMPORT_VERSION,
                "workspace_id": str(identity.workspace_id),
                "index_config": _index_config(snapshot, bundle, embedding_config=embedding_config),
                "index_config_version": _config_id(
                    snapshot, bundle, embedding_config=embedding_config
                ),
                "raw_key": prefix + "snapshot.bin",
                "bundle_key": prefix + "chunks.json",
                "omitted_whitespace_ordinals": [
                    c.ordinal for c in bundle.chunks if not c.text or c.text.isspace()
                ],
            }
            # fetched_at may differ on a repeated capture; retain the first metadata.
            metadata = SnapshotMetadata.model_validate_json(json.dumps(manifest.pop("snapshot")))
            saved = Snapshot(metadata=metadata, raw=snapshot.raw)
            saved.verify()
            if (
                metadata.model_dump(exclude={"fetched_at"})
                != snapshot.metadata.model_dump(exclude={"fetched_at"})
                or manifest != expected
            ):
                raise PublicationError("object_manifest_mismatch")
            self._read_equal(prefix + "snapshot.bin", snapshot.raw)
            self._read_equal(prefix + "chunks.json", _json_bytes(bundle.model_dump(mode="json")))
        except (BotoCoreError, ClientError, OSError, ValueError, KeyError, TypeError, SourceError):
            raise PublicationError("object_verification_failed") from None


def _existing(
    session: Session,
    workspace_id: UUID,
    source_id: UUID,
    snapshot: Snapshot,
    bundle: ChunkBundle,
    config_id: str,
) -> SourceVersion | None:
    return session.scalars(
        select(SourceVersion).where(
            SourceVersion.source_id == source_id,
            SourceVersion.workspace_id == workspace_id,
            SourceVersion.content_hash == snapshot.metadata.content_sha256,
            SourceVersion.parser_version == bundle.config.parser_version,
            SourceVersion.index_config_version == config_id,
        )
    ).one_or_none()


def _check_rows(session: Session, version: SourceVersion, bundle: ChunkBundle) -> int:
    rows = session.scalars(
        select(Chunk)
        .where(
            Chunk.workspace_id == version.workspace_id,
            Chunk.source_version_id == version.id,
        )
        .order_by(Chunk.ordinal)
    ).all()
    wanted = _stored_chunks(bundle)
    if len(rows) != len(wanted) or any(
        (row.ordinal, row.text, row.content_hash, row.locator_json, row.tokenized_text)
        != (
            chunk.ordinal,
            chunk.text,
            chunk.locator.chunk_sha256,
            chunk.locator.model_dump(mode="json"),
            index_text(chunk.text),
        )
        for row, chunk in zip(rows, wanted, strict=True)
    ):
        raise PublicationError("stored_chunks_mismatch")
    return len(rows)


def _check_published(
    session: Session, version: SourceVersion, snapshot: Snapshot, bundle: ChunkBundle
) -> PublicationResult:
    if version.index_status != "ready" or version.published_at is None:
        raise PublicationError("existing_version_not_ready")
    if version.commit_sha != snapshot.metadata.source.commit_sha:
        raise PublicationError("stored_commit_mismatch")
    count = _check_rows(session, version, bundle)
    if version.embedding_model_id is not None:
        check_vectors(session, version)
    return PublicationResult(version.source_id, version.id, version.object_key, count, True)


def _source(
    session: Session, identity: WorkspaceContext, uri: str, *, lock: bool = False
) -> Source | None:
    query = select(Source).where(
        Source.workspace_id == identity.workspace_id, Source.canonical_uri == uri
    )
    source = session.scalars(query.with_for_update() if lock else query).one_or_none()
    if source is not None and (
        source.status not in {"pending", "active"} or source.kind != "repository"
    ):
        raise PublicationError("source_not_importable")
    return source


def publish_bundle(
    run: Path,
    engine: Engine,
    identity: WorkspaceContext,
    objects: SnapshotObjects,
    *,
    embedding: EmbeddingBackend | None = None,
) -> PublicationResult:
    snapshot, bundle = load_bundle(run)
    _validate_import(snapshot, bundle)
    # Tokenization can initialize a dictionary; do that before any DB transaction.
    tokenized = {chunk.ordinal: index_text(chunk.text) for chunk in _stored_chunks(bundle)}
    uri = _canonical_uri(snapshot)
    embedding_config = embedding.config if embedding is not None else None
    if embedding_config is not None and embedding_config.get("dimension") != 384:
        raise PublicationError("embedding_configuration_mismatch")
    config_id = _config_id(snapshot, bundle, embedding_config=embedding_config)
    # First check role, membership and duplicates in a short read transaction. No S3
    # call occurs before authorization, even if metadata claimed another workspace.
    with workspace_session(engine, identity) as session:
        if session.scalar(text("SELECT version_num FROM alembic_version")) != BASELINE_REVISION:
            raise PublicationError("database_revision_mismatch")
        source = _source(session, identity, uri)
        version = (
            _existing(session, identity.workspace_id, source.id, snapshot, bundle, config_id)
            if source
            else None
        )
        if version is not None and version.embedding_model_id != (
            model_config_id(embedding_config) if embedding_config is not None else None
        ):
            raise PublicationError("embedding_configuration_mismatch")
        existing = _check_published(session, version, snapshot, bundle) if version else None
        if existing is not None and embedding_config is not None:
            check_model(session, identity.workspace_id, embedding_config)
    if existing is not None:
        objects.verify(identity, existing.object_key, snapshot, bundle, embedding_config)
        return existing

    embedded = embed_bundle(snapshot, bundle, embedding) if embedding is not None else None
    key = objects.stage(identity, snapshot, bundle, embedding_config)
    try:
        with workspace_session(engine, identity) as session:
            # Bound lock waits separately from per-statement runtime limits.
            session.execute(text("SET LOCAL lock_timeout = '3s'"))
            session.execute(
                insert(Source)
                .values(
                    id=uuid4(),
                    workspace_id=identity.workspace_id,
                    kind="repository",
                    canonical_uri=uri,
                    access_scope="workspace",
                )
                .on_conflict_do_nothing(index_elements=[Source.workspace_id, Source.canonical_uri])
            )
            # Same source lock order as activation; concurrent imports serialize here.
            source = _source(session, identity, uri, lock=True)
            if source is None:
                raise PublicationError("source_not_importable")
            version = _existing(
                session, identity.workspace_id, source.id, snapshot, bundle, config_id
            )
            if version is not None:
                if version.embedding_model_id != (
                    model_config_id(embedding_config) if embedding_config is not None else None
                ):
                    raise PublicationError("embedding_configuration_mismatch")
                if embedding_config is not None:
                    check_model(session, identity.workspace_id, embedding_config)
                result = _check_published(session, version, snapshot, bundle)
            else:
                model_id = (
                    register_model(session, identity.workspace_id, embedding_config)
                    if embedding_config is not None
                    else None
                )
                version = SourceVersion(
                    id=uuid4(),
                    workspace_id=identity.workspace_id,
                    source_id=source.id,
                    content_hash=snapshot.metadata.content_sha256,
                    fetched_at=snapshot.metadata.fetched_at,
                    commit_sha=snapshot.metadata.source.commit_sha,
                    object_key=key,
                    parser_version=bundle.config.parser_version,
                    index_config_version=config_id,
                    embedding_model_id=model_id,
                    index_status="indexing",
                )
                session.add(version)
                session.flush()
                chunks = _stored_chunks(bundle)
                session.execute(
                    insert(Chunk),
                    [
                        dict(
                            id=uuid4(),
                            workspace_id=identity.workspace_id,
                            source_version_id=version.id,
                            ordinal=chunk.ordinal,
                            text=chunk.text,
                            tokenized_text=tokenized[chunk.ordinal],
                            content_hash=chunk.locator.chunk_sha256,
                            locator_json=chunk.locator.model_dump(mode="json"),
                        )
                        for chunk in chunks
                    ],
                )
                # Validate database roundtrip before the irreversible seal.
                _check_rows(session, version, bundle)
                if embedded is not None:
                    write_vectors(session, version, embedded)
                version.index_status = "ready"
                session.flush()
                session.refresh(version)
                result = _check_published(session, version, snapshot, bundle)
                source.active_version_id = version.id
                source.status = "active"
                session.flush()
                result = PublicationResult(source.id, version.id, key, len(chunks), False)
    except (SQLAlchemyError, PermissionError, RuntimeError, SourceError) as exc:
        # Entire DB transaction rolls back (or commit outcome is unknown). No delete.
        raise PublicationError(
            exc.code if isinstance(exc, SourceError) else "database_publication_failed",
            key.removesuffix("manifest.json"),
        ) from None
    if result.reused:
        try:
            objects.verify(identity, result.object_key, snapshot, bundle, embedding_config)
        except PublicationError as exc:
            raise PublicationError(exc.code, key.removesuffix("manifest.json")) from None
        return PublicationResult(
            result.source_id,
            result.source_version_id,
            result.object_key,
            result.chunk_count,
            True,
            key.removesuffix("manifest.json"),
        )
    return result

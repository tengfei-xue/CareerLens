"""Controlled local publication: validated bundle -> private S3 -> atomic DB seal.

There are no object operations inside a database transaction. Failed/ambiguous DB
commits deliberately retain candidate objects: deleting them could break a commit
that succeeded remotely. New UUID keys isolate attempts; sealed hashes detect
replacement but do not prevent storage-side overwrites or recover lost objects.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

from botocore.client import BaseClient
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    IncompleteReadError,
    ReadTimeoutError,
    ResponseStreamingError,
)
from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from cr_core.database import BASELINE_REVISION
from cr_core.models import Chunk, Source, SourceVersion
from cr_core.sources.embedding import (
    EmbeddingBackend,
    embed_bundle,
    model_config_id,
    validate_dimension,
)
from cr_core.sources.keywords import KEYWORD_VERSION, RETRIEVAL_CONFIG, index_text
from cr_core.sources.markdown import ChunkBundle, MarkdownChunk, load_bundle, verify_bundle
from cr_core.sources.snapshot import Snapshot, SnapshotMetadata, SourceError, sha256
from cr_core.sources.vector_index import (
    FUSION_CONFIG,
    HYBRID_VERSION,
    check_model,
    check_vectors,
    register_model,
    resolve_index_config,
    write_vectors,
)
from cr_core.tenancy import WorkspaceContext, workspace_session

IMPORT_VERSION = "markdown-publication-v1"
LEGACY_FORMAT = "legacy-v1"
INTEGRITY_FORMAT = "sha256-v1"
INTEGRITY_SCHEMA = "markdown-publication-sha256-v1"
MAX_MANIFEST_BYTES = 1_048_576
MAX_BUNDLE_BYTES = 67_108_864


class PublicationError(SourceError):
    def __init__(self, code: str, retained_prefix: str | None = None):
        super().__init__(code)
        self.retained_prefix = retained_prefix


@dataclass(frozen=True)
class ObjectReference:
    """Internal trusted DB/staging reference, never selected by a public client."""

    object_key: str
    storage_format: str
    manifest_sha256: str | None

    def __post_init__(self):
        valid = (self.storage_format == LEGACY_FORMAT and self.manifest_sha256 is None) or (
            self.storage_format == INTEGRITY_FORMAT
            and isinstance(self.manifest_sha256, str)
            and re.fullmatch(r"[0-9a-f]{64}", self.manifest_sha256) is not None
        )
        if not valid or not isinstance(self.object_key, str) or not self.object_key:
            raise PublicationError("object_reference_invalid")


@dataclass(frozen=True)
class PublicationResult:
    source_id: UUID
    source_version_id: UUID
    object_key: str
    chunk_count: int
    reused: bool
    # Only populated when another publisher won after this attempt uploaded objects.
    retained_prefix: str | None = None
    storage_format: str = LEGACY_FORMAT
    manifest_sha256: str | None = None

    @property
    def object_reference(self) -> ObjectReference:
        return ObjectReference(self.object_key, self.storage_format, self.manifest_sha256)


def _json_bytes(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _index_config(
    snapshot: Snapshot,
    bundle: ChunkBundle,
    *,
    lexical: bool = True,
    embedding_config: dict | None = None,
    storage_format: str = LEGACY_FORMAT,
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
    if storage_format == INTEGRITY_FORMAT:
        config["storage_format"] = storage_format
    elif storage_format != LEGACY_FORMAT:
        raise PublicationError("object_reference_invalid")
    return config


def _config_id(
    snapshot: Snapshot,
    bundle: ChunkBundle,
    *,
    lexical: bool = True,
    embedding_config: dict | None = None,
    storage_format: str = LEGACY_FORMAT,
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
                _index_config(
                    snapshot,
                    bundle,
                    lexical=lexical,
                    embedding_config=embedding_config,
                    storage_format=storage_format,
                )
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

    @staticmethod
    def _manifest(
        identity: WorkspaceContext,
        prefix: str,
        snapshot: Snapshot,
        bundle: ChunkBundle,
        embedding_config: dict | None,
        storage_format: str,
        *,
        lexical: bool = True,
    ) -> dict:
        config = _index_config(
            snapshot,
            bundle,
            lexical=lexical,
            embedding_config=embedding_config,
            storage_format=storage_format,
        )
        result = {
            "schema_version": INTEGRITY_SCHEMA
            if storage_format == INTEGRITY_FORMAT
            else IMPORT_VERSION,
            "workspace_id": str(identity.workspace_id),
            "snapshot": snapshot.metadata.model_dump(mode="json"),
            "index_config": config,
            "index_config_version": _config_id(
                snapshot,
                bundle,
                lexical=lexical,
                embedding_config=embedding_config,
                storage_format=storage_format,
            ),
            "raw_key": prefix + "snapshot.bin",
            "bundle_key": prefix + "chunks.json",
            "omitted_whitespace_ordinals": [
                c.ordinal for c in bundle.chunks if not c.text or c.text.isspace()
            ],
        }
        if storage_format == INTEGRITY_FORMAT:
            result["blobs"] = {
                "snapshot.bin": {"sha256": sha256(snapshot.raw), "size": len(snapshot.raw)},
                "chunks.json": {
                    "sha256": sha256(_json_bytes(bundle.model_dump(mode="json"))),
                    "size": len(_json_bytes(bundle.model_dump(mode="json"))),
                },
            }
        return result

    def load(
        self, identity: WorkspaceContext, reference: ObjectReference
    ) -> tuple[Snapshot, ChunkBundle, str]:
        """Authorize the DB reference first; hash exact bytes before parsing them."""
        if not isinstance(reference, ObjectReference):
            raise PublicationError("object_reference_invalid")
        prefix = self._prefix(identity, reference.object_key)
        try:
            document = self._read(reference.object_key, MAX_MANIFEST_BYTES)
            if (
                reference.storage_format == INTEGRITY_FORMAT
                and sha256(document) != reference.manifest_sha256
            ):
                raise PublicationError("object_manifest_mismatch")
            manifest = json.loads(document)
            if not isinstance(manifest, dict):
                raise PublicationError("object_manifest_invalid")
            schema = (
                INTEGRITY_SCHEMA if reference.storage_format == INTEGRITY_FORMAT else IMPORT_VERSION
            )
            if manifest.get("schema_version") != schema:
                raise PublicationError("object_manifest_mismatch")
            metadata = SnapshotMetadata.model_validate_json(json.dumps(manifest["snapshot"]))
            raw = self._read(prefix + "snapshot.bin", metadata.acquisition.max_bytes)
            bundle_bytes = self._read(prefix + "chunks.json", MAX_BUNDLE_BYTES)
            if reference.storage_format == INTEGRITY_FORMAT:
                for name, data in (("snapshot.bin", raw), ("chunks.json", bundle_bytes)):
                    blob = manifest["blobs"][name]
                    if type(blob["size"]) is not int or blob != {
                        "sha256": sha256(data),
                        "size": len(data),
                    }:
                        raise PublicationError("object_blob_mismatch")
                if manifest["blobs"]["snapshot.bin"]["sha256"] != metadata.content_sha256:
                    raise PublicationError("object_blob_mismatch")
            snapshot = Snapshot(metadata=metadata, raw=raw)
            bundle = ChunkBundle.model_validate_json(bundle_bytes)
            verify_bundle(snapshot, bundle)
            config = manifest["index_config"]
            if not isinstance(config, dict):
                raise PublicationError("object_manifest_invalid")
            expected = self._manifest(
                identity,
                prefix,
                snapshot,
                bundle,
                config.get("embedding"),
                reference.storage_format,
                lexical=config["retrieval_index"] != "none",
            )
            if manifest != expected:
                raise PublicationError("object_manifest_mismatch")
            return snapshot, bundle, expected["index_config_version"]
        except (
            TimeoutError,
            ConnectionError,
            ConnectionClosedError,
            ConnectTimeoutError,
            EndpointConnectionError,
            IncompleteReadError,
            ReadTimeoutError,
            ResponseStreamingError,
        ):
            raise PublicationError("object_read_unavailable") from None
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status in {408, 429, 500, 502, 503, 504} or code in {
                "SlowDown",
                "RequestTimeout",
                "ServiceUnavailable",
            }:
                raise PublicationError("object_read_unavailable") from None
            raise PublicationError("object_verification_failed") from None
        except (BotoCoreError, OSError, ValueError, KeyError, TypeError, SourceError):
            raise PublicationError("object_verification_failed") from None

    def _read_equal(self, key: str, expected: bytes) -> None:
        if self._read(key, len(expected)) != expected:
            raise PublicationError("object_verification_mismatch")

    def _put_once(self, key: str, data: bytes) -> None:
        # S3 region redirect handlers can request another send despite a retry
        # budget of one. Guard every wire send for this call/thread on this client.
        # Other threads and clients are unaffected; registration is always removed.
        thread_id = threading.get_ident()
        sends = 0
        handler_id = f"cr-source-put-{uuid4()}"

        def before_send(**kwargs):
            nonlocal sends
            if threading.get_ident() == thread_id:
                sends += 1
                if sends > 1:
                    raise PublicationError("object_write_replay_forbidden")

        events = self.client.meta.events if isinstance(self.client, BaseClient) else None
        if events is not None:
            events.register_first("before-send.s3.PutObject", before_send, unique_id=handler_id)
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType="application/octet-stream"
                if key.endswith(".bin")
                else "application/json",
            )
        finally:
            if events is not None:
                events.unregister("before-send.s3.PutObject", unique_id=handler_id)

    def stage(
        self,
        identity: WorkspaceContext,
        snapshot: Snapshot,
        bundle: ChunkBundle,
        embedding_config: dict | None = None,
    ) -> ObjectReference:
        # Enforce the effective, constructed SDK config, not a post-hoc dictionary edit.
        # Explicit test doubles are not botocore clients. Real injected clients must
        # use the same single-attempt policy as storage_client().
        if (
            isinstance(self.client, BaseClient)
            and self.client.meta.config.retries.get("total_max_attempts") != 1
        ):
            raise PublicationError("object_write_retries_forbidden")
        verify_bundle(snapshot, bundle)
        prefix = f"sources/{identity.workspace_id}/{uuid4()}/"
        manifest = self._manifest(
            identity, prefix, snapshot, bundle, embedding_config, INTEGRITY_FORMAT
        )
        objects = {
            prefix + "snapshot.bin": snapshot.raw,
            prefix + "chunks.json": _json_bytes(bundle.model_dump(mode="json")),
            prefix + "manifest.json": _json_bytes(manifest),
        }
        if len(objects[prefix + "manifest.json"]) > MAX_MANIFEST_BYTES:
            raise PublicationError("object_manifest_too_large")
        if len(objects[prefix + "chunks.json"]) > MAX_BUNDLE_BYTES:
            raise PublicationError("object_too_large")
        reference = ObjectReference(
            prefix + "manifest.json", INTEGRITY_FORMAT, sha256(objects[prefix + "manifest.json"])
        )
        try:
            for key, data in objects.items():
                self._put_once(key, data)
            for key, data in objects.items():
                self._read_equal(key, data)
        except (BotoCoreError, ClientError, OSError, SourceError):
            # Unknown PUT outcomes retain candidates; never replay or auto-delete.
            raise PublicationError("object_stage_failed", prefix) from None
        return reference

    def verify(
        self,
        identity: WorkspaceContext,
        reference: ObjectReference,
        snapshot: Snapshot,
        bundle: ChunkBundle,
        embedding_config: dict | None = None,
    ) -> None:
        saved, stored_bundle, config_id = self.load(identity, reference)
        if (
            saved.raw != snapshot.raw
            or saved.metadata.model_dump(exclude={"fetched_at"})
            != snapshot.metadata.model_dump(exclude={"fetched_at"})
            or stored_bundle != bundle
            or config_id
            != _config_id(
                snapshot,
                bundle,
                embedding_config=embedding_config,
                storage_format=reference.storage_format,
            )
        ):
            raise PublicationError("object_verification_failed")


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
    # Publishers only look up the new storage fingerprint. Never reinterpret a
    # malformed new publication as a historical record without an anchor.
    if version.storage_format != INTEGRITY_FORMAT or version.manifest_sha256 is None:
        raise PublicationError("object_reference_invalid")
    if version.commit_sha != snapshot.metadata.source.commit_sha:
        raise PublicationError("stored_commit_mismatch")
    count = _check_rows(session, version, bundle)
    if version.embedding_model_id is not None:
        check_vectors(session, version)
    return PublicationResult(
        version.source_id,
        version.id,
        version.object_key,
        count,
        True,
        storage_format=version.storage_format,
        manifest_sha256=version.manifest_sha256,
    )


def _source(
    session: Session, identity: WorkspaceContext, uri: str, *, lock: bool = False
) -> Source | None:
    query = select(Source).where(
        Source.workspace_id == identity.workspace_id,
        Source.canonical_uri == uri,
        Source.access_scope == "workspace",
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
    return publish_snapshot(snapshot, bundle, engine, identity, objects, embedding=embedding)


def publish_snapshot(
    snapshot: Snapshot,
    bundle: ChunkBundle,
    engine: Engine,
    identity: WorkspaceContext,
    objects: SnapshotObjects,
    *,
    embedding: EmbeddingBackend | None = None,
) -> PublicationResult:
    verify_bundle(snapshot, bundle)
    _validate_import(snapshot, bundle)
    # Tokenization can initialize a dictionary; do that before any DB transaction.
    tokenized = {chunk.ordinal: index_text(chunk.text) for chunk in _stored_chunks(bundle)}
    uri = _canonical_uri(snapshot)
    # First check role, membership and duplicates in a short read transaction. No S3
    # call occurs before authorization, even if metadata claimed another workspace.
    with workspace_session(engine, identity) as session:
        if session.scalar(text("SELECT version_num FROM alembic_version")) != BASELINE_REVISION:
            raise PublicationError("database_revision_mismatch")
        embedding_config = (
            resolve_index_config(session, identity.workspace_id, embedding)
            if embedding is not None
            else None
        )
        if embedding_config is not None:
            try:
                validate_dimension(embedding_config.get("dimension"))
            except SourceError:
                raise PublicationError("embedding_configuration_mismatch") from None
        config_id = _config_id(
            snapshot,
            bundle,
            embedding_config=embedding_config,
            storage_format=INTEGRITY_FORMAT,
        )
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
        objects.verify(identity, existing.object_reference, snapshot, bundle, embedding_config)
        return existing

    embedded = embed_bundle(snapshot, bundle, embedding) if embedding is not None else None
    if embedding is not None and embedding.config != embedding_config:
        # First use of a compatible endpoint can reveal a non-preset dimension.
        # Bind both the object manifest and database row to the validated response.
        embedding_config = embedding.config
        config_id = _config_id(
            snapshot, bundle, embedding_config=embedding_config, storage_format=INTEGRITY_FORMAT
        )
    staged = objects.stage(identity, snapshot, bundle, embedding_config)
    key = staged.object_key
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
                    owner_id=None,
                    access_scope="workspace",
                )
                .on_conflict_do_nothing(
                    index_elements=[Source.workspace_id, Source.canonical_uri],
                    index_where=text("access_scope = 'workspace' AND canonical_uri IS NOT NULL"),
                )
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
                    storage_format=staged.storage_format,
                    manifest_sha256=staged.manifest_sha256,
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
                result = PublicationResult(
                    source.id,
                    version.id,
                    key,
                    len(chunks),
                    False,
                    storage_format=version.storage_format,
                    manifest_sha256=version.manifest_sha256,
                )
    except (SQLAlchemyError, PermissionError, RuntimeError, SourceError) as exc:
        # Entire DB transaction rolls back (or commit outcome is unknown). No delete.
        raise PublicationError(
            exc.code if isinstance(exc, SourceError) else "database_publication_failed",
            key.removesuffix("manifest.json"),
        ) from None
    if result.reused:
        try:
            objects.verify(identity, result.object_reference, snapshot, bundle, embedding_config)
        except PublicationError as exc:
            raise PublicationError(exc.code, key.removesuffix("manifest.json")) from None
        return PublicationResult(
            result.source_id,
            result.source_version_id,
            result.object_key,
            result.chunk_count,
            True,
            key.removesuffix("manifest.json"),
            result.storage_format,
            result.manifest_sha256,
        )
    return result

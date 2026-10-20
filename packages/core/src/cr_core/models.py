"""S1 identity and immutable source-location records; no authentication or ingestion."""

from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Record:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Record, Base):
    __tablename__ = "users"
    issuer: Mapped[str] = mapped_column(Text)
    external_subject: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("issuer", "external_subject", name="uq_users_identity"),
        CheckConstraint(
            "btrim(issuer) <> '' AND btrim(external_subject) <> ''", name="ck_users_identity"
        ),
        CheckConstraint("status IN ('active', 'disabled', 'deleted')", name="ck_users_status"),
        CheckConstraint("version > 0", name="ck_users_version"),
    )


class Workspace(Record, Base):
    __tablename__ = "workspaces"
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="ck_workspaces_name"),
        CheckConstraint("status IN ('active', 'disabled', 'deleted')", name="ck_workspaces_status"),
        CheckConstraint("version > 0", name="ck_workspaces_version"),
    )


class Membership(Record, Base):
    __tablename__ = "memberships"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_memberships_member"),
        CheckConstraint("role IN ('owner', 'admin', 'member')", name="ck_memberships_role"),
        CheckConstraint("status IN ('active', 'revoked')", name="ck_memberships_status"),
        CheckConstraint("version > 0", name="ck_memberships_version"),
        Index("ix_memberships_user", "user_id"),
    )


class Source(Record, Base):
    __tablename__ = "sources"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    kind: Mapped[str] = mapped_column(String(24))
    canonical_uri: Mapped[str | None] = mapped_column(Text)
    credential_ref: Mapped[str | None] = mapped_column(Text)
    access_scope: Mapped[str] = mapped_column(String(16), server_default="private")
    active_version_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_sources_workspace_id"),
        UniqueConstraint("workspace_id", "canonical_uri", name="uq_sources_uri"),
        ForeignKeyConstraint(
            ["workspace_id", "id", "active_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_sources_active_version",
            use_alter=True,
            deferrable=True,
        ),
        CheckConstraint(
            "kind IN ('jd', 'personal_file', 'web', 'paper', 'repository')", name="ck_sources_kind"
        ),
        CheckConstraint("access_scope IN ('private', 'workspace')", name="ck_sources_scope"),
        CheckConstraint(
            "canonical_uri IS NULL OR btrim(canonical_uri) <> ''", name="ck_sources_uri"
        ),
        CheckConstraint(
            "status IN ('pending', 'active', 'disabled', 'deleted')", name="ck_sources_status"
        ),
        CheckConstraint("version > 0", name="ck_sources_version"),
        Index("ix_sources_workspace_status", "workspace_id", "status"),
    )


class SourceVersion(Record, Base):
    """Publication is sealed; tombstoning locks the owning source via DB triggers."""

    __tablename__ = "source_versions"
    workspace_id: Mapped[UUID]
    source_id: Mapped[UUID]
    content_hash: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    etag: Mapped[str | None] = mapped_column(Text)
    commit_sha: Mapped[str | None] = mapped_column(Text)
    object_key: Mapped[str] = mapped_column(Text)
    parser_version: Mapped[str] = mapped_column(Text)
    index_config_version: Mapped[str] = mapped_column(Text)
    embedding_model_id: Mapped[str | None] = mapped_column(Text)
    index_status: Mapped[str] = mapped_column(String(16), server_default="pending")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", "embedding_model_id", name="uq_versions_embedding"),
        ForeignKeyConstraint(
            ["workspace_id", "embedding_model_id"],
            ["embedding_models.workspace_id", "embedding_models.id"],
            name="fk_versions_embedding",
        ),
        CheckConstraint(
            "(embedding_model_id IS NULL AND index_config_version NOT LIKE 'markdown-hybrid-v1:%') OR "
            "(embedding_model_id IS NOT NULL AND index_config_version LIKE 'markdown-hybrid-v1:%')",
            name="ck_versions_embedding_config",
        ),
        UniqueConstraint("workspace_id", "id", name="uq_source_versions_workspace_id"),
        UniqueConstraint("workspace_id", "source_id", "id", name="uq_source_versions_source_id"),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "content_hash",
            "parser_version",
            "index_config_version",
            name="uq_source_versions_content",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.id"],
            name="fk_source_versions_source",
        ),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_source_versions_hash"),
        CheckConstraint(
            "btrim(object_key) <> '' AND btrim(parser_version) <> '' AND btrim(index_config_version) <> ''",
            name="ck_source_versions_config",
        ),
        CheckConstraint(
            "index_status IN ('pending', 'indexing', 'ready', 'failed', 'deleted')",
            name="ck_source_versions_status",
        ),
        CheckConstraint("version > 0", name="ck_source_versions_version"),
        CheckConstraint(
            "(published_at IS NULL AND index_status <> 'ready') OR "
            "(published_at IS NOT NULL AND index_status IN ('ready','deleted'))",
            name="ck_source_versions_publication",
        ),
    )


class Chunk(Record, Base):
    __tablename__ = "chunks"
    workspace_id: Mapped[UUID]
    source_version_id: Mapped[UUID]
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    tokenized_text: Mapped[str] = mapped_column(Text, server_default="")
    tsvector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple'::regconfig, tokenized_text)", persisted=True)
    )
    locator_json: Mapped[dict] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("workspace_id", "source_version_id", "id", name="uq_chunks_version_id"),
        UniqueConstraint("workspace_id", "id", name="uq_chunks_workspace_id"),
        UniqueConstraint("workspace_id", "source_version_id", "ordinal", name="uq_chunks_ordinal"),
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.id"],
            name="fk_chunks_source_version",
        ),
        CheckConstraint("ordinal >= 0", name="ck_chunks_ordinal"),
        CheckConstraint("btrim(text) <> ''", name="ck_chunks_text"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_chunks_hash"),
        CheckConstraint(
            "jsonb_typeof(locator_json) = 'object' AND locator_json <> '{}'::jsonb",
            name="ck_chunks_locator",
        ),
        Index("ix_chunks_tsvector", "tsvector", postgresql_using="gin"),
    )


class EmbeddingModel(Base):
    __tablename__ = "embedding_models"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    dimension: Mapped[int] = mapped_column(Integer)
    config_json: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        CheckConstraint("id ~ '^embedding-v1:[0-9a-f]{64}$'", name="ck_embedding_model_id"),
        CheckConstraint(
            "dimension=384 AND config_json->>'dimension' IS NOT NULL AND config_json->>'dimension'='384'",
            name="ck_embedding_model_dimension",
        ),
        CheckConstraint("jsonb_typeof(config_json)='object'", name="ck_embedding_model_config"),
    )


class ChunkEmbedding(Base):
    __tablename__ = "chunk_embeddings"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(primary_key=True)
    model_id: Mapped[str] = mapped_column(Text, primary_key=True)
    source_version_id: Mapped[UUID]
    vector: Mapped[list[float]] = mapped_column(VECTOR(384))
    windows_json: Mapped[list] = mapped_column(JSONB)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "chunk_id"],
            ["chunks.workspace_id", "chunks.source_version_id", "chunks.id"],
            name="fk_embedding_chunk",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "model_id"],
            [
                "source_versions.workspace_id",
                "source_versions.id",
                "source_versions.embedding_model_id",
            ],
            name="fk_embedding_version_model",
        ),
        CheckConstraint("vector_norm(vector)>0", name="ck_embedding_nonzero"),
        CheckConstraint(
            "jsonb_typeof(windows_json)='array' AND jsonb_array_length(windows_json)>0",
            name="ck_embedding_windows",
        ),
    )


# Diagnostic table is deliberately global and contains synthetic infrastructure outcomes only.
# It is in metadata so Alembic drift checks cover the complete formal schema.
class InfrastructureCheck(Base):
    __tablename__ = "infrastructure_checks"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint("status IN ('retry','failed','succeeded')", name="ck_check_status"),
        CheckConstraint("attempts > 0", name="ck_check_attempts"),
    )

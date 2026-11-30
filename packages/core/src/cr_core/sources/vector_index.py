"""Database-only vector publication helpers; inference and objects stay outside."""

import numpy as np
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from cr_core.models import Chunk, ChunkEmbedding, EmbeddingModel
from cr_core.sources.embedding import EmbeddedChunk, model_config_id, validate_vector
from cr_core.sources.snapshot import SourceError

HYBRID_VERSION = "markdown-hybrid-v1"
FUSION_CONFIG = {"version": "exact-cosine-rrf-v1", "candidate_k": 10, "rrf_k": 60}
EMBEDDING_DIMENSION = 4096


def register_model(session, workspace_id, config: dict) -> str:
    if config.get("dimension") != EMBEDDING_DIMENSION:
        raise SourceError("embedding_configuration_mismatch")
    model_id = model_config_id(config)
    session.execute(
        insert(EmbeddingModel)
        .values(
            workspace_id=workspace_id,
            id=model_id,
            dimension=EMBEDDING_DIMENSION,
            config_json=config,
        )
        .on_conflict_do_nothing()
    )
    check_model(session, workspace_id, config)
    return model_id


def check_model(session, workspace_id, config: dict):
    model = session.get(EmbeddingModel, (workspace_id, model_config_id(config)))
    if model is None or model.dimension != EMBEDDING_DIMENSION or model.config_json != config:
        raise SourceError("embedding_configuration_unavailable")


def write_vectors(session, version, embedded: tuple[EmbeddedChunk, ...]):
    chunks = session.scalars(
        select(Chunk)
        .where(Chunk.source_version_id == version.id, Chunk.workspace_id == version.workspace_id)
        .order_by(Chunk.ordinal)
    ).all()
    if [c.ordinal for c in chunks] != [e.ordinal for e in embedded]:
        raise SourceError("embedding_chunk_set_mismatch")
    session.execute(
        insert(ChunkEmbedding),
        [
            dict(
                workspace_id=version.workspace_id,
                chunk_id=c.id,
                source_version_id=version.id,
                model_id=version.embedding_model_id,
                vector=list(validate_vector(e.vector, EMBEDDING_DIMENSION)),
                windows_json=[
                    {"locator": w.locator.model_dump(mode="json"), "token_count": w.token_count}
                    for w in e.windows
                ],
            )
            for c, e in zip(chunks, embedded, strict=True)
        ],
    )
    check_vectors(session, version, embedded)


def check_vectors(session, version, embedded=None):
    rows = session.execute(
        select(Chunk, ChunkEmbedding)
        .outerjoin(
            ChunkEmbedding,
            (ChunkEmbedding.workspace_id == Chunk.workspace_id)
            & (ChunkEmbedding.chunk_id == Chunk.id)
            & (ChunkEmbedding.model_id == version.embedding_model_id),
        )
        .where(Chunk.workspace_id == version.workspace_id, Chunk.source_version_id == version.id)
        .order_by(Chunk.ordinal)
    ).all()
    if not rows or any(e is None for _, e in rows):
        raise SourceError("embedding_index_incomplete")
    if embedded is not None and len(embedded) != len(rows):
        raise SourceError("embedding_index_incomplete")
    for i, (chunk, row) in enumerate(rows):
        validate_vector(row.vector, EMBEDDING_DIMENSION)
        if embedded is not None:
            expected = embedded[i]
            windows = [
                {"locator": w.locator.model_dump(mode="json"), "token_count": w.token_count}
                for w in expected.windows
            ]
            if (
                row.windows_json != windows
                or chunk.ordinal != expected.ordinal
                or not np.allclose(row.vector, expected.vector, atol=1e-7, rtol=0)
            ):
                raise SourceError("stored_embedding_mismatch")

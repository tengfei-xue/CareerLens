"""Database-only vector publication helpers; inference and objects stay outside."""

import json

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from cr_core.models import Chunk, ChunkEmbedding, EmbeddingModel
from cr_core.sources.embedding import (
    EmbeddedChunk,
    EmbeddingBackend,
    RemoteEmbedding,
    model_config_id,
    validate_dimension,
    validate_vector,
)
from cr_core.sources.snapshot import SourceError

HYBRID_VERSION = "markdown-hybrid-v1"
FUSION_CONFIG = {"version": "exact-cosine-rrf-v1", "candidate_k": 10, "rrf_k": 60}


def config_dimension(config: dict) -> int:
    try:
        return validate_dimension(config.get("dimension"))
    except (AttributeError, SourceError):
        raise SourceError("embedding_configuration_mismatch") from None


def resolve_index_config(session, workspace_id, backend: EmbeddingBackend) -> dict:
    """Reuse a previously measured remote dimension before duplicate checks or queries."""
    if not isinstance(backend, RemoteEmbedding) or not backend.needs_dimension:
        return backend.config
    # Match the complete model identity except for the three dimension fields.
    # Ambiguous registries require an explicit dimension, never an arbitrary match.
    candidates = session.scalars(
        select(EmbeddingModel.dimension)
        .where(
            EmbeddingModel.workspace_id == workspace_id,
            text("""config_json - 'dimension' #- '{passage_params,dimensions}' #- '{query_params,dimensions}'
                 = CAST(:config AS jsonb) - 'dimension' #- '{passage_params,dimensions}' #- '{query_params,dimensions}'"""),
        )
        .distinct()
        .limit(2),
        {"config": json.dumps(backend.config)},
    ).all()
    if len(candidates) > 1:
        raise SourceError("embedding_configuration_mismatch")
    if candidates:
        backend.bind_dimension(candidates[0])
    return backend.config


def register_model(session, workspace_id, config: dict) -> str:
    dimension = config_dimension(config)
    model_id = model_config_id(config)
    session.execute(
        insert(EmbeddingModel)
        .values(
            workspace_id=workspace_id,
            id=model_id,
            dimension=dimension,
            config_json=config,
        )
        .on_conflict_do_nothing()
    )
    check_model(session, workspace_id, config)
    return model_id


def check_model(session, workspace_id, config: dict) -> int:
    dimension = config_dimension(config)
    model = session.get(EmbeddingModel, (workspace_id, model_config_id(config)))
    if model is None or model.dimension != dimension or model.config_json != config:
        raise SourceError("embedding_configuration_unavailable")
    return dimension


def _version_dimension(session, version) -> int:
    model = session.get(EmbeddingModel, (version.workspace_id, version.embedding_model_id))
    if model is None:
        raise SourceError("embedding_configuration_unavailable")
    return check_model(session, version.workspace_id, model.config_json)


def write_vectors(session, version, embedded: tuple[EmbeddedChunk, ...]):
    dimension = _version_dimension(session, version)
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
                vector=list(validate_vector(e.vector, dimension)),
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
    dimension = _version_dimension(session, version)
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
        validate_vector(row.vector, dimension)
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

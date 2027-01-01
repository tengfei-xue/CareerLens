"""Exact cosine + lexical candidates, one SQL snapshot, stable RRF(k=60)."""

import json

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from cr_core.sources.embedding import EmbeddingBackend, embed_query, model_config_id
from cr_core.sources.keywords import query_expression
from cr_core.sources.response import serialize_response
from cr_core.sources.retrieval import EvidenceReference
from cr_core.sources.snapshot import SourceError
from cr_core.sources.vector_index import HYBRID_VERSION, check_model, resolve_index_config
from cr_core.tenancy import WorkspaceContext, workspace_session


class HybridHit(EvidenceReference):
    keyword_score: float | None
    cosine_distance: float | None
    keyword_rank: int | None
    vector_rank: int | None
    rrf_score: float


_SQL = text("""
WITH eligible AS MATERIALIZED (
    SELECT c.id, c.source_version_id, v.source_id, c.ordinal, c.text, c.locator_json,
           c.tsvector, e.vector
    FROM chunks c
    JOIN source_versions v ON v.workspace_id=c.workspace_id AND v.id=c.source_version_id
    JOIN sources s ON s.workspace_id=v.workspace_id AND s.id=v.source_id
    JOIN chunk_embeddings e ON e.workspace_id=c.workspace_id AND e.chunk_id=c.id
         AND e.source_version_id=v.id AND e.model_id=v.embedding_model_id
    WHERE c.workspace_id=:workspace AND v.workspace_id=:workspace AND s.workspace_id=:workspace
      AND e.workspace_id=:workspace AND s.status='active'
      AND (CAST(:source_version_ids AS uuid[]) IS NOT NULL OR s.active_version_id=v.id)
      AND (CAST(:source_version_ids AS uuid[]) IS NULL
           OR v.id = ANY(CAST(:source_version_ids AS uuid[])))
      AND v.index_status='ready' AND v.published_at IS NOT NULL
      AND v.embedding_model_id=:model_id AND v.index_config_version LIKE :config_prefix
      AND char_length(c.text)<=16000
), lexical AS (
    SELECT id, ts_rank_cd(tsvector,to_tsquery('simple',:query),0) AS score,
           row_number() OVER (ORDER BY ts_rank_cd(tsvector,to_tsquery('simple',:query),0) DESC,
                              source_id,source_version_id,ordinal,id) AS rank
    FROM eligible WHERE tsvector @@ to_tsquery('simple',:query)
    ORDER BY score DESC,source_id,source_version_id,ordinal,id LIMIT 10
), semantic AS (
SELECT id, vector <=> CAST(:vector AS vector) AS distance,
           row_number() OVER (ORDER BY vector <=> CAST(:vector AS vector),
                              source_id,source_version_id,ordinal,id) AS rank
    FROM eligible
    ORDER BY distance,source_id,source_version_id,ordinal,id LIMIT 10
), contributions AS (
    SELECT id,1.0/(60+rank) AS contribution FROM lexical
    UNION ALL SELECT id,1.0/(60+rank) FROM semantic
), fused AS (
    SELECT id,sum(contribution) AS score FROM contributions GROUP BY id
)
SELECT e.source_id,e.source_version_id,e.id AS chunk_id,e.text,e.locator_json,
       l.score AS keyword_score,s.distance AS cosine_distance,l.rank AS keyword_rank,
       s.rank AS vector_rank,f.score AS rrf_score
FROM fused f JOIN eligible e ON e.id=f.id
LEFT JOIN lexical l ON l.id=e.id LEFT JOIN semantic s ON s.id=e.id
ORDER BY f.score DESC,e.source_id,e.source_version_id,e.ordinal,e.id LIMIT :top_k
""")


def search_hybrid(
    engine: Engine,
    identity: WorkspaceContext,
    query: str,
    backend: EmbeddingBackend,
    *,
    top_k: int = 10,
    source_version_ids: tuple | None = None,
) -> tuple[HybridHit, ...]:
    if type(top_k) is not int or not 1 <= top_k <= 20:
        raise SourceError("invalid_top_k")
    if source_version_ids is not None and (
        not source_version_ids or len(set(source_version_ids)) != len(source_version_ids)
    ):
        raise SourceError("invalid_source_filter")
    expression = query_expression(query)
    # Check actor and exact registered model config before any model inference.
    with workspace_session(engine, identity) as session:
        config = resolve_index_config(session, identity.workspace_id, backend)
        check_model(session, identity.workspace_id, config)
    vector = embed_query(query, backend)  # No DB connection checked out here.
    try:
        with workspace_session(engine, identity) as session:
            check_model(session, identity.workspace_id, config)
            rows = (
                session.execute(
                    _SQL,
                    {
                        "workspace": identity.workspace_id,
                        "query": expression,
                        "vector": json.dumps(vector),
                        "model_id": model_config_id(config),
                        "config_prefix": HYBRID_VERSION + ":%",
                        "top_k": top_k,
                        "source_version_ids": (
                            list(source_version_ids) if source_version_ids is not None else None
                        ),
                    },
                )
                .mappings()
                .all()
            )
            hits = tuple(
                HybridHit(
                    source_id=r["source_id"],
                    source_version_id=r["source_version_id"],
                    chunk_id=r["chunk_id"],
                    text=r["text"],
                    locator=r["locator_json"],
                    keyword_score=float(r["keyword_score"])
                    if r["keyword_score"] is not None
                    else None,
                    cosine_distance=float(r["cosine_distance"])
                    if r["cosine_distance"] is not None
                    else None,
                    keyword_rank=r["keyword_rank"],
                    vector_rank=r["vector_rank"],
                    rrf_score=float(r["rrf_score"]),
                )
                for r in rows
            )
    except SQLAlchemyError:
        # Never fall back to lexical results disguised as full hybrid success.
        raise SourceError("hybrid_vector_query_failed") from None
    serialize_response({"success": True, "hits": [h.model_dump(mode="json") for h in hits]})
    return hits

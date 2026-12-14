"""Replace the 384-dimensional local vectors with the 4096-dimensional remote model.

The user explicitly authorized deleting old embedding rows. This migration is
self-contained and must run before any application build that expects revision 0071.
"""

import json

from alembic import op
from cr_core.sources.embedding import model_config_id
from sqlalchemy import text

revision = "0071_siliconflow_embeddings"
down_revision = "0070_pinned_java_learning_source"
branch_labels = None
depends_on = None

# Frozen historical identity: runtime presets may change without altering this revision.
SILICONFLOW_CONFIG = {
    "name": "Qwen/Qwen3-Embedding-8B",
    "provider": "siliconflow",
    "endpoint": "https://api.siliconflow.cn/v1/embeddings",
    "dimension": 4096,
    "max_tokens": 2048,
    "batch_size": 16,
    "input_max_chars": 32_000,
    "adapter_version": "siliconflow-openai-embeddings-v1",
    "normalization": "provider-l2",
    "truncation": "reject",
    "windows": "contiguous-codepoint-bisection-v1",
    "max_windows": 100_000,
    "pooling": "char-weighted-window-l2-v1",
    "prefix": "none",
}


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("SiliconFlow embeddings require the intact previous contract")

    connection.execute(text("ALTER TABLE chunk_embeddings DISABLE TRIGGER embeddings_guard_write"))
    connection.execute(text("DELETE FROM chunk_embeddings WHERE vector_dims(vector) <> 4096"))
    connection.execute(text("ALTER TABLE chunk_embeddings ENABLE TRIGGER embeddings_guard_write"))
    connection.execute(text("ALTER TABLE chunk_embeddings ALTER COLUMN vector TYPE vector(4096)"))
    connection.execute(
        text("ALTER TABLE embedding_models DROP CONSTRAINT ck_embedding_model_dimension")
    )
    connection.execute(
        text(
            "ALTER TABLE embedding_models ADD CONSTRAINT ck_embedding_model_dimension "
            "CHECK ((dimension=384 AND config_json->>'dimension'='384') OR "
            "(dimension=4096 AND config_json->>'dimension'='4096'))"
        )
    )
    config = SILICONFLOW_CONFIG
    connection.execute(
        text(
            "INSERT INTO embedding_models(workspace_id,id,dimension,config_json) "
            "SELECT DISTINCT workspace_id,:id,4096,CAST(:config AS jsonb) "
            "FROM embedding_models ON CONFLICT DO NOTHING"
        ),
        {
            "id": model_config_id(config),
            "config": json.dumps(config, sort_keys=True, separators=(",", ":")),
        },
    )
    connection.execute(
        text(
            """
            CREATE OR REPLACE FUNCTION public.cr_validate_embedding_publication()
            RETURNS trigger
            LANGUAGE plpgsql
            SET search_path=pg_catalog,public
            AS $$
            BEGIN
                IF NEW.embedding_model_id IS NOT NULL AND NEW.index_status='ready' THEN
                    IF NOT EXISTS (
                        SELECT 1 FROM public.chunks c
                        WHERE c.workspace_id=NEW.workspace_id AND c.source_version_id=NEW.id
                    ) OR EXISTS (
                        SELECT 1 FROM public.chunks c
                        WHERE c.workspace_id=NEW.workspace_id
                          AND c.source_version_id=NEW.id
                          AND NOT EXISTS (
                              SELECT 1 FROM public.chunk_embeddings e
                              WHERE e.workspace_id=c.workspace_id
                                AND e.chunk_id=c.id
                                AND e.source_version_id=NEW.id
                                AND e.model_id=NEW.embedding_model_id
                          )
                    ) THEN
                        RAISE EXCEPTION 'embedding index incomplete' USING ERRCODE='23514';
                    END IF;
                END IF;
                RETURN NEW;
            END
            $$;
            """
        )
    )


def downgrade():
    raise RuntimeError(
        "Deleting 4096-dimensional vectors is destructive; use an explicit recovery plan"
    )

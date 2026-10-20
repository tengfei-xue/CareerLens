"""Workspace-bound, immutable exact-search vectors sealed with their source version."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0006_chunk_embeddings"
down_revision = "0005_source_activation"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "embedding_models",
        sa.Column("workspace_id", UUID, sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("dimension", sa.Integer, nullable=False),
        sa.Column("config_json", JSONB, nullable=False),
        sa.CheckConstraint("id ~ '^embedding-v1:[0-9a-f]{64}$'", name="ck_embedding_model_id"),
        sa.CheckConstraint(
            "dimension=384 AND config_json->>'dimension' IS NOT NULL AND config_json->>'dimension'='384'",
            name="ck_embedding_model_dimension",
        ),
        sa.CheckConstraint("jsonb_typeof(config_json)='object'", name="ck_embedding_model_config"),
    )
    op.add_column("source_versions", sa.Column("embedding_model_id", sa.Text, nullable=True))
    op.create_unique_constraint(
        "uq_versions_embedding", "source_versions", ["workspace_id", "id", "embedding_model_id"]
    )
    op.create_foreign_key(
        "fk_versions_embedding",
        "source_versions",
        "embedding_models",
        ["workspace_id", "embedding_model_id"],
        ["workspace_id", "id"],
    )
    op.create_check_constraint(
        "ck_versions_embedding_config",
        "source_versions",
        "(embedding_model_id IS NULL AND index_config_version NOT LIKE 'markdown-hybrid-v1:%') OR "
        "(embedding_model_id IS NOT NULL AND index_config_version LIKE 'markdown-hybrid-v1:%')",
    )
    op.create_unique_constraint(
        "uq_chunks_version_id", "chunks", ["workspace_id", "source_version_id", "id"]
    )
    op.create_table(
        "chunk_embeddings",
        sa.Column("workspace_id", UUID, primary_key=True),
        sa.Column("chunk_id", UUID, primary_key=True),
        sa.Column("model_id", sa.Text, primary_key=True),
        sa.Column("source_version_id", UUID, nullable=False),
        sa.Column("vector", VECTOR(384), nullable=False),
        sa.Column("windows_json", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "chunk_id"],
            ["chunks.workspace_id", "chunks.source_version_id", "chunks.id"],
            name="fk_embedding_chunk",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "model_id"],
            [
                "source_versions.workspace_id",
                "source_versions.id",
                "source_versions.embedding_model_id",
            ],
            name="fk_embedding_version_model",
        ),
        sa.CheckConstraint("vector_norm(vector)>0", name="ck_embedding_nonzero"),
        sa.CheckConstraint(
            "jsonb_typeof(windows_json)='array' AND jsonb_array_length(windows_json)>0",
            name="ck_embedding_windows",
        ),
    )
    for table in ("embedding_models", "chunk_embeddings"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        predicate = "workspace_id=cr_workspace_id() AND EXISTS (SELECT 1 FROM workspaces w WHERE w.id=cr_workspace_id())"
        op.execute(
            f"CREATE POLICY {table}_workspace ON {table} TO cr_app USING ({predicate}) WITH CHECK ({predicate})"
        )
    op.execute("""
    GRANT SELECT, INSERT ON embedding_models TO cr_app;
    GRANT SELECT, INSERT, DELETE ON chunk_embeddings TO cr_app;
    CREATE TRIGGER embedding_models_immutable BEFORE UPDATE OR DELETE ON embedding_models
        FOR EACH ROW EXECUTE FUNCTION cr_immutable_source_content();
    CREATE TRIGGER embeddings_immutable BEFORE UPDATE ON chunk_embeddings
        FOR EACH ROW EXECUTE FUNCTION cr_immutable_source_content();
    CREATE TRIGGER embeddings_guard_write BEFORE INSERT OR DELETE ON chunk_embeddings
        FOR EACH ROW EXECUTE FUNCTION cr_guard_chunk_write();
    CREATE FUNCTION cr_validate_embedding_publication() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
    BEGIN
        IF NEW.embedding_model_id IS NOT NULL AND NEW.index_status='ready' THEN
            IF NOT EXISTS (SELECT 1 FROM public.chunks c WHERE c.workspace_id=NEW.workspace_id
                    AND c.source_version_id=NEW.id) OR EXISTS (
                SELECT 1 FROM public.chunks c WHERE c.workspace_id=NEW.workspace_id
                    AND c.source_version_id=NEW.id AND NOT EXISTS (
                        SELECT 1 FROM public.chunk_embeddings e WHERE e.workspace_id=c.workspace_id
                            AND e.chunk_id=c.id AND e.source_version_id=NEW.id
                            AND e.model_id=NEW.embedding_model_id)) THEN
                RAISE EXCEPTION 'embedding index incomplete' USING ERRCODE='23514';
            END IF;
        END IF;
        RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION cr_validate_embedding_publication() FROM PUBLIC;
    CREATE TRIGGER source_versions_embedding_ready BEFORE INSERT OR UPDATE ON source_versions
        FOR EACH ROW EXECUTE FUNCTION cr_validate_embedding_publication();
    """)


def downgrade():
    raise RuntimeError(
        "Removing vector publication seals requires an explicit reviewed recovery plan"
    )

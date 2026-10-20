"""Workspace identity and immutable source locations (S1 batch 2)."""

from alembic import op

revision = "0002_workspace_sources"
down_revision = "0001_runtime_baseline"
branch_labels = None
depends_on = None


def upgrade():
    # Frozen DDL: never import live ORM metadata into a historical migration.
    op.execute("""
    CREATE TABLE users (
        id uuid PRIMARY KEY, issuer text NOT NULL, external_subject text NOT NULL,
        status varchar(16) NOT NULL DEFAULT 'active',
        version integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_users_identity UNIQUE (issuer, external_subject),
        CONSTRAINT ck_users_identity CHECK (btrim(issuer) <> '' AND btrim(external_subject) <> ''),
        CONSTRAINT ck_users_status CHECK (status IN ('active','disabled','deleted')),
        CONSTRAINT ck_users_version CHECK (version > 0)
    );
    CREATE TABLE workspaces (
        id uuid PRIMARY KEY, name text NOT NULL, status varchar(16) NOT NULL DEFAULT 'active',
        version integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ck_workspaces_name CHECK (btrim(name) <> ''),
        CONSTRAINT ck_workspaces_status CHECK (status IN ('active','disabled','deleted')),
        CONSTRAINT ck_workspaces_version CHECK (version > 0)
    );
    CREATE TABLE memberships (
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES workspaces(id),
        user_id uuid NOT NULL REFERENCES users(id), role varchar(16) NOT NULL,
        status varchar(16) NOT NULL DEFAULT 'active', version integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_memberships_member UNIQUE (workspace_id, user_id),
        CONSTRAINT ck_memberships_role CHECK (role IN ('owner','admin','member')),
        CONSTRAINT ck_memberships_status CHECK (status IN ('active','revoked')),
        CONSTRAINT ck_memberships_version CHECK (version > 0)
    );
    CREATE INDEX ix_memberships_user ON memberships(user_id);
    CREATE TABLE sources (
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES workspaces(id),
        kind varchar(24) NOT NULL, canonical_uri text, credential_ref text,
        access_scope varchar(16) NOT NULL DEFAULT 'private', active_version_id uuid,
        status varchar(16) NOT NULL DEFAULT 'pending', version integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_sources_workspace_id UNIQUE (workspace_id, id),
        CONSTRAINT uq_sources_uri UNIQUE (workspace_id, canonical_uri),
        CONSTRAINT ck_sources_kind CHECK (kind IN ('jd','personal_file','web','paper','repository')),
        CONSTRAINT ck_sources_scope CHECK (access_scope IN ('private','workspace')),
        CONSTRAINT ck_sources_uri CHECK (canonical_uri IS NULL OR btrim(canonical_uri) <> ''),
        CONSTRAINT ck_sources_status CHECK (status IN ('pending','active','disabled','deleted')),
        CONSTRAINT ck_sources_version CHECK (version > 0)
    );
    CREATE INDEX ix_sources_workspace_status ON sources(workspace_id, status);
    CREATE TABLE source_versions (
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL, source_id uuid NOT NULL,
        content_hash varchar(64) NOT NULL, fetched_at timestamptz NOT NULL DEFAULT now(),
        etag text, commit_sha text, object_key text NOT NULL, parser_version text NOT NULL,
        index_config_version text NOT NULL, index_status varchar(16) NOT NULL DEFAULT 'pending',
        version integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_source_versions_workspace_id UNIQUE (workspace_id, id),
        CONSTRAINT uq_source_versions_source_id UNIQUE (workspace_id, source_id, id),
        CONSTRAINT uq_source_versions_content UNIQUE
            (workspace_id, source_id, content_hash, parser_version, index_config_version),
        CONSTRAINT fk_source_versions_source FOREIGN KEY (workspace_id, source_id)
            REFERENCES sources(workspace_id, id),
        CONSTRAINT ck_source_versions_hash CHECK (content_hash ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_source_versions_config CHECK
            (btrim(object_key) <> '' AND btrim(parser_version) <> '' AND btrim(index_config_version) <> ''),
        CONSTRAINT ck_source_versions_status CHECK
            (index_status IN ('pending','indexing','ready','failed','deleted')),
        CONSTRAINT ck_source_versions_version CHECK (version > 0)
    );
    ALTER TABLE sources ADD CONSTRAINT fk_sources_active_version
        FOREIGN KEY (workspace_id, id, active_version_id)
        REFERENCES source_versions(workspace_id, source_id, id) DEFERRABLE;
    CREATE TABLE chunks (
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL, source_version_id uuid NOT NULL,
        ordinal integer NOT NULL, text text NOT NULL, tokenized_text text NOT NULL DEFAULT '',
        tsvector tsvector GENERATED ALWAYS AS
            (to_tsvector('simple'::regconfig, tokenized_text)) STORED NOT NULL,
        locator_json jsonb NOT NULL, content_hash varchar(64) NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_chunks_workspace_id UNIQUE (workspace_id, id),
        CONSTRAINT uq_chunks_ordinal UNIQUE (workspace_id, source_version_id, ordinal),
        CONSTRAINT fk_chunks_source_version FOREIGN KEY (workspace_id, source_version_id)
            REFERENCES source_versions(workspace_id, id),
        CONSTRAINT ck_chunks_ordinal CHECK (ordinal >= 0),
        CONSTRAINT ck_chunks_text CHECK (btrim(text) <> ''),
        CONSTRAINT ck_chunks_hash CHECK (content_hash ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_chunks_locator CHECK
            (jsonb_typeof(locator_json) = 'object' AND locator_json <> '{}'::jsonb)
    );
    CREATE INDEX ix_chunks_tsvector ON chunks USING gin(tsvector);

    CREATE FUNCTION cr_touch_version() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        NEW.version := OLD.version + 1;
        NEW.updated_at := clock_timestamp();
        RETURN NEW;
    END $$;
    CREATE TRIGGER workspaces_touch BEFORE UPDATE ON workspaces
        FOR EACH ROW EXECUTE FUNCTION cr_touch_version();
    CREATE TRIGGER sources_touch BEFORE UPDATE ON sources
        FOR EACH ROW EXECUTE FUNCTION cr_touch_version();
    CREATE TRIGGER users_touch BEFORE UPDATE ON users
        FOR EACH ROW EXECUTE FUNCTION cr_touch_version();
    CREATE TRIGGER memberships_touch BEFORE UPDATE ON memberships
        FOR EACH ROW EXECUTE FUNCTION cr_touch_version();
    CREATE TRIGGER source_versions_touch BEFORE UPDATE ON source_versions
        FOR EACH ROW EXECUTE FUNCTION cr_touch_version();

    CREATE FUNCTION cr_immutable_source_content() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_TABLE_NAME = 'chunks' OR
            (to_jsonb(NEW) - ARRAY['index_status','version','updated_at']) IS DISTINCT FROM
            (to_jsonb(OLD) - ARRAY['index_status','version','updated_at']) THEN
            RAISE EXCEPTION 'source content is immutable; create a new version' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER source_versions_immutable BEFORE UPDATE ON source_versions
        FOR EACH ROW EXECUTE FUNCTION cr_immutable_source_content();
    CREATE TRIGGER chunks_immutable BEFORE UPDATE ON chunks
        FOR EACH ROW EXECUTE FUNCTION cr_immutable_source_content();
    """)


def downgrade():
    raise RuntimeError("Destructive downgrade requires an explicit reviewed recovery plan")

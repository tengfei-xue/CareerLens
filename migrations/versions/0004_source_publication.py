"""Seal source content at publication and serialize writers with publishers."""

from alembic import op

revision = "0004_source_publication"
down_revision = "0003_workspace_rls"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    LOCK TABLE sources, source_versions, chunks IN ACCESS EXCLUSIVE MODE;
    DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM sources s JOIN source_versions v
            ON v.id=s.active_version_id WHERE v.index_status <> 'ready') THEN
            RAISE EXCEPTION 'active legacy versions must be ready before publication migration';
        END IF;
    END $$;
    ALTER TABLE source_versions ADD COLUMN published_at timestamptz;
    DROP TRIGGER source_versions_immutable ON source_versions;
    UPDATE source_versions SET published_at=clock_timestamp() WHERE index_status='ready';
    ALTER TABLE source_versions ADD CONSTRAINT ck_source_versions_publication CHECK (
        (published_at IS NULL AND index_status <> 'ready') OR
        (published_at IS NOT NULL AND index_status IN ('ready','deleted')));

    CREATE FUNCTION cr_seal_source_version() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
    BEGIN
        IF TG_OP='DELETE' THEN
            IF OLD.published_at IS NOT NULL THEN
                RAISE EXCEPTION 'published version cannot be physically deleted'
                    USING ERRCODE='23514';
            END IF;
            RETURN OLD;
        END IF;
        IF TG_OP='INSERT' THEN
            IF NEW.published_at IS NOT NULL THEN
                RAISE EXCEPTION 'publication timestamp is database managed' USING ERRCODE='23514';
            END IF;
        ELSE
            IF (to_jsonb(NEW)-ARRAY['index_status','version','updated_at']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['index_status','version','updated_at']) THEN
                RAISE EXCEPTION 'source content is immutable; create a new version'
                    USING ERRCODE='23514';
            END IF;
            IF (OLD.published_at IS NOT NULL AND NEW.index_status NOT IN ('ready','deleted')) OR
               (OLD.index_status='deleted' AND NEW.index_status <> 'deleted') THEN
                RAISE EXCEPTION 'publication and deletion are irreversible' USING ERRCODE='23514';
            END IF;
        END IF;
        IF NEW.index_status='ready' AND NEW.published_at IS NULL THEN
            NEW.published_at := clock_timestamp();
        END IF;
        IF NEW.index_status='deleted' AND EXISTS (
            SELECT 1 FROM public.sources WHERE workspace_id=NEW.workspace_id
                AND active_version_id=NEW.id) THEN
            RAISE EXCEPTION 'deactivate version before tombstoning' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER source_versions_seal BEFORE INSERT OR UPDATE OR DELETE ON source_versions
        FOR EACH ROW EXECUTE FUNCTION cr_seal_source_version();

    CREATE FUNCTION cr_guard_chunk_write() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
    DECLARE parent public.source_versions%ROWTYPE;
    BEGIN
        IF TG_OP='DELETE' THEN
            SELECT * INTO parent FROM public.source_versions
                WHERE workspace_id=OLD.workspace_id AND id=OLD.source_version_id FOR UPDATE;
        ELSE
            SELECT * INTO parent FROM public.source_versions
                WHERE workspace_id=NEW.workspace_id AND id=NEW.source_version_id FOR UPDATE;
        END IF;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'source version is missing or inaccessible' USING ERRCODE='23503';
        END IF;
        IF parent.published_at IS NOT NULL OR parent.index_status='deleted' THEN
            RAISE EXCEPTION 'source version is sealed; create a new version' USING ERRCODE='23514';
        END IF;
        IF TG_OP='DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER chunks_guard_write BEFORE INSERT OR DELETE ON chunks
        FOR EACH ROW EXECUTE FUNCTION cr_guard_chunk_write();

    CREATE FUNCTION cr_validate_active_version() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
    DECLARE parent public.source_versions%ROWTYPE;
    BEGIN
        IF NEW.active_version_id IS NULL THEN RETURN NEW; END IF;
        SELECT * INTO parent FROM public.source_versions
            WHERE workspace_id=NEW.workspace_id AND source_id=NEW.id
                AND id=NEW.active_version_id FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'active version must belong to this source' USING ERRCODE='23503';
        END IF;
        IF parent.published_at IS NULL OR parent.index_status <> 'ready' THEN
            RAISE EXCEPTION 'only published ready versions can be activated' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER sources_validate_active BEFORE INSERT OR UPDATE OF active_version_id,
        workspace_id,id ON sources FOR EACH ROW EXECUTE FUNCTION cr_validate_active_version();
    REVOKE ALL ON FUNCTION cr_seal_source_version(), cr_guard_chunk_write(),
        cr_validate_active_version() FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Removing publication seals requires an explicit reviewed recovery plan")

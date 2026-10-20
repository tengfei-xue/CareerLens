"""Reject stale-snapshot tombstones and serialize with source activation."""

from alembic import op

revision = "0005_source_activation"
down_revision = "0004_source_publication"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    LOCK TABLE sources, source_versions IN ACCESS EXCLUSIVE MODE;
    DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM sources s JOIN source_versions v
            ON v.id=s.active_version_id
            WHERE v.index_status <> 'ready' OR v.published_at IS NULL) THEN
            RAISE EXCEPTION 'review invalid active versions before activation migration';
        END IF;
    END $$;

    CREATE FUNCTION cr_guard_source_tombstone() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
    DECLARE active_id uuid;
    BEGIN
        -- Lock the owning source even if the snapshot says the version is inactive.
        -- At REPEATABLE READ a concurrent source UPDATE must raise 40001, rather
        -- than letting the old snapshot authorize a tombstone. Locking only rows
        -- matching active_version_id would miss the newly activated version.
        SELECT active_version_id INTO active_id FROM public.sources
            WHERE workspace_id=NEW.workspace_id AND id=NEW.source_id FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'source is missing or inaccessible' USING ERRCODE='23503';
        END IF;
        IF active_id=NEW.id THEN
            RAISE EXCEPTION 'deactivate version before tombstoning' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER source_versions_guard_tombstone
        BEFORE INSERT OR UPDATE OF index_status ON source_versions
        FOR EACH ROW WHEN (NEW.index_status='deleted')
        EXECUTE FUNCTION cr_guard_source_tombstone();
    REVOKE ALL ON FUNCTION cr_guard_source_tombstone() FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Removing activation safety requires an explicit reviewed recovery plan")

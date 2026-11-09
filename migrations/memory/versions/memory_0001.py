"""Owner-bound, explicitly confirmed local background facts."""

from alembic import op

revision = "memory_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Frozen DDL; no live metadata imports and no public function replacement.
    op.execute("""
    REVOKE ALL ON SCHEMA cr_memory FROM PUBLIC;
    GRANT USAGE ON SCHEMA cr_memory TO cr_app;
    CREATE TABLE cr_memory.facts (
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL, owner_id uuid NOT NULL,
        kind text NOT NULL DEFAULT 'background_fact',
        statement text, excerpt text, provenance_kind text,
        evidence_status text, confirmed_by uuid, confirmed_at timestamptz,
        revision integer NOT NULL DEFAULT 1, status text NOT NULL DEFAULT 'active',
        expires_at timestamptz, deleted_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT fk_memory_owner FOREIGN KEY (workspace_id,owner_id)
            REFERENCES public.memberships(workspace_id,user_id),
        CONSTRAINT ck_memory_kind CHECK (kind='background_fact'),
        CONSTRAINT ck_memory_revision CHECK (revision>0),
        CONSTRAINT ck_memory_status CHECK (status IN ('active','invalidated','deleted')),
        CONSTRAINT ck_memory_content CHECK (
            (status='deleted' AND statement IS NULL AND excerpt IS NULL
                AND provenance_kind IS NULL AND evidence_status IS NULL
                AND confirmed_by IS NULL AND confirmed_at IS NULL
                AND expires_at IS NULL AND deleted_at IS NOT NULL) OR
            (status<>'deleted' AND statement IS NOT NULL
                AND char_length(statement) BETWEEN 1 AND 500
                AND statement=btrim(statement)
                AND (excerpt IS NULL OR (char_length(excerpt) BETWEEN 1 AND 1000
                    AND position(statement IN excerpt)>0))
                AND provenance_kind IS NOT NULL AND provenance_kind='user_entered'
                AND evidence_status IS NOT NULL
                AND evidence_status IN ('self_reported','insufficient')
                AND confirmed_by IS NOT NULL AND confirmed_by=owner_id
                AND confirmed_at IS NOT NULL AND deleted_at IS NULL))
    );
    CREATE INDEX ix_memory_owner_status ON cr_memory.facts
        (workspace_id,owner_id,status,updated_at DESC,id);
    CREATE UNIQUE INDEX uq_memory_active_statement ON cr_memory.facts
        (workspace_id,owner_id,statement) WHERE status='active';
    ALTER TABLE cr_memory.facts ENABLE ROW LEVEL SECURITY;
    ALTER TABLE cr_memory.facts FORCE ROW LEVEL SECURITY;
    CREATE POLICY memory_owner ON cr_memory.facts TO cr_app
        USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
            AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=workspace_id))
        WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
            AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=workspace_id));
    GRANT SELECT,INSERT,UPDATE ON cr_memory.facts TO cr_app;
    GRANT SELECT ON cr_memory.alembic_version TO cr_app;
    CREATE FUNCTION cr_memory.guard_fact_update() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$
    BEGIN
        IF OLD.status='deleted' OR
            (NEW.id,NEW.workspace_id,NEW.owner_id,NEW.kind,NEW.created_at)
                IS DISTINCT FROM
            (OLD.id,OLD.workspace_id,OLD.owner_id,OLD.kind,OLD.created_at) OR
            NEW.revision<>OLD.revision+1 THEN
            RAISE EXCEPTION 'memory immutable identity, revision or deletion violation'
                USING ERRCODE='23514';
        END IF;
        NEW.updated_at=clock_timestamp();
        RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION cr_memory.guard_fact_update() FROM PUBLIC;
    CREATE TRIGGER memory_fact_update BEFORE UPDATE ON cr_memory.facts
        FOR EACH ROW EXECUTE FUNCTION cr_memory.guard_fact_update();
    """)


def downgrade():
    raise RuntimeError("Disable Memory; data removal requires an explicit reviewed recovery plan")

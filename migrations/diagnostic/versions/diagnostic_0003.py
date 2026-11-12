"""Enforce diagnostic history and confirmed-review binding in PostgreSQL."""

from alembic import op

revision = "diagnostic_0003"
down_revision = "diagnostic_0002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE cr_diagnostic.sessions ADD UNIQUE (workspace_id,owner_id,id);
    ALTER TABLE cr_diagnostic.reviews ADD UNIQUE (workspace_id,owner_id,session_id,snapshot_digest,revision);
    ALTER TABLE cr_diagnostic.results ADD UNIQUE (workspace_id,owner_id,session_id,snapshot_digest,review_revision,id);
    ALTER TABLE cr_diagnostic.reviews ADD FOREIGN KEY (workspace_id,owner_id,session_id)
      REFERENCES cr_diagnostic.sessions(workspace_id,owner_id,id);
    ALTER TABLE cr_diagnostic.events ADD FOREIGN KEY (workspace_id,owner_id,session_id)
      REFERENCES cr_diagnostic.sessions(workspace_id,owner_id,id);
    ALTER TABLE cr_diagnostic.results ADD FOREIGN KEY (workspace_id,owner_id,session_id,snapshot_digest,review_revision)
      REFERENCES cr_diagnostic.reviews(workspace_id,owner_id,session_id,snapshot_digest,revision);
    ALTER TABLE cr_diagnostic.sessions ADD CONSTRAINT diagnostic_current_review_fk
      FOREIGN KEY (workspace_id,owner_id,id,current_snapshot_digest,current_review_revision)
      REFERENCES cr_diagnostic.reviews(workspace_id,owner_id,session_id,snapshot_digest,revision)
      DEFERRABLE INITIALLY DEFERRED;
    ALTER TABLE cr_diagnostic.sessions ADD CONSTRAINT diagnostic_current_result_fk
      FOREIGN KEY (workspace_id,owner_id,id,current_snapshot_digest,current_review_revision,current_result_id)
      REFERENCES cr_diagnostic.results(workspace_id,owner_id,session_id,snapshot_digest,review_revision,id);

    CREATE TRIGGER diagnostic_snapshot_immutable BEFORE UPDATE OR DELETE ON cr_diagnostic.input_snapshots
      FOR EACH ROW EXECUTE FUNCTION cr_diagnostic.immutable_result_guard();
    CREATE TRIGGER diagnostic_event_immutable BEFORE UPDATE OR DELETE ON cr_diagnostic.events
      FOR EACH ROW EXECUTE FUNCTION cr_diagnostic.immutable_result_guard();

    CREATE FUNCTION cr_diagnostic.review_transition_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog,cr_diagnostic AS $$
    BEGIN
      IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'review history is immutable' USING ERRCODE='23514';
      END IF;
      IF TG_OP='INSERT' THEN
        IF NEW.state <> 'draft' OR NEW.confirmed_digest IS NOT NULL
          OR NEW.body_json->>'confirmed_digest' IS NOT NULL THEN
          RAISE EXCEPTION 'review must start draft' USING ERRCODE='23514';
        END IF;
      ELSE
        IF NOT ((OLD.state='draft' AND NEW.state='reviewed') OR
                (OLD.state='reviewed' AND NEW.state='confirmed'))
          OR (to_jsonb(NEW)-ARRAY['state','confirmed_digest','body_json','updated_at']) IS DISTINCT FROM
             (to_jsonb(OLD)-ARRAY['state','confirmed_digest','body_json','updated_at'])
          OR (NEW.body_json-'confirmed_digest') IS DISTINCT FROM (OLD.body_json-'confirmed_digest') THEN
          RAISE EXCEPTION 'invalid review transition or content mutation' USING ERRCODE='23514';
        END IF;
      END IF;
      IF NEW.body_json->>'snapshot_digest' IS DISTINCT FROM NEW.snapshot_digest
        OR (NEW.body_json->>'revision')::integer IS DISTINCT FROM NEW.revision
        OR (NEW.state='confirmed' AND (NEW.confirmed_digest IS DISTINCT FROM NEW.review_digest
          OR NEW.body_json->>'confirmed_digest' IS DISTINCT FROM NEW.confirmed_digest))
        OR (NEW.state<>'confirmed' AND (NEW.confirmed_digest IS NOT NULL
          OR NEW.body_json->>'confirmed_digest' IS NOT NULL)) THEN
        RAISE EXCEPTION 'review binding invalid' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION cr_diagnostic.review_transition_guard() FROM PUBLIC;
    CREATE TRIGGER diagnostic_review_transition BEFORE INSERT OR UPDATE OR DELETE ON cr_diagnostic.reviews
      FOR EACH ROW EXECUTE FUNCTION cr_diagnostic.review_transition_guard();

    CREATE FUNCTION cr_diagnostic.result_confirmation_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog,cr_diagnostic AS $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM cr_diagnostic.reviews r
        JOIN cr_diagnostic.sessions s ON s.workspace_id=r.workspace_id AND s.id=r.session_id
        JOIN cr_diagnostic.input_snapshots i ON i.workspace_id=r.workspace_id
          AND i.owner_id=r.owner_id AND i.snapshot_digest=r.snapshot_digest
        WHERE r.workspace_id=NEW.workspace_id AND r.owner_id=NEW.owner_id
          AND r.session_id=NEW.session_id AND r.snapshot_digest=NEW.snapshot_digest
          AND r.revision=NEW.review_revision AND r.state='confirmed'
          AND r.confirmed_digest=r.review_digest AND s.review_state='confirmed'
          AND s.current_snapshot_digest=r.snapshot_digest AND s.current_review_revision=r.revision
          AND s.current_result_id IS NULL
          AND NEW.body_json->'review'=r.body_json AND NEW.body_json->'snapshot'=i.body_json
          AND NEW.body_json->>'schema_version'='single-job-diagnostic-v1'
      ) THEN
        RAISE EXCEPTION 'result requires current confirmed review and frozen input' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION cr_diagnostic.result_confirmation_guard() FROM PUBLIC;
    CREATE TRIGGER diagnostic_result_confirmation BEFORE INSERT ON cr_diagnostic.results
      FOR EACH ROW EXECUTE FUNCTION cr_diagnostic.result_confirmation_guard();
    """)
    for table, policy in [
        ("input_snapshots", "diagnostic_snapshot_owner"),
        ("sessions", "diagnostic_session_owner"),
        ("reviews", "diagnostic_review_owner"),
        ("results", "diagnostic_result_owner"),
        ("events", "diagnostic_event_owner"),
    ]:
        op.execute(f"""
        ALTER POLICY {policy} ON cr_diagnostic.{table} TO cr_app
          USING (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
            AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=workspace_id))
          WITH CHECK (workspace_id=public.cr_workspace_id() AND owner_id=public.cr_actor_id()
            AND EXISTS (SELECT 1 FROM public.workspaces w WHERE w.id=workspace_id));
        """)


def downgrade():
    raise RuntimeError("Immutable diagnostic history requires an explicit recovery plan")

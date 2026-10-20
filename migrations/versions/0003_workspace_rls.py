"""Fail-closed tenant isolation and least-privilege application grants."""

from alembic import op

revision = "0003_workspace_rls"
down_revision = "0002_workspace_sources"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    -- Cluster-level login creation is deliberately separate (bootstrap_database.py).
    -- Refuse to grant a preexisting privileged role access to application data.
    DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cr_app'
            AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
            AND NOT rolcreatedb AND NOT rolreplication) THEN
            RAISE EXCEPTION 'provision a restricted cr_app role before migration';
        END IF;
        IF EXISTS (SELECT 1 FROM pg_auth_members m
            JOIN pg_roles r ON r.oid=m.member WHERE r.rolname='cr_app') THEN
            RAISE EXCEPTION 'cr_app must not inherit other roles';
        END IF;
        IF EXISTS (SELECT 1 FROM pg_database d JOIN pg_roles r ON d.datdba=r.oid
            WHERE d.datname=current_database() AND r.rolname='cr_app') OR
            EXISTS (SELECT 1 FROM pg_class c JOIN pg_roles r ON c.relowner=r.oid
                WHERE c.relnamespace='public'::regnamespace AND r.rolname='cr_app') THEN
            RAISE EXCEPTION 'cr_app must not own database or application tables';
        END IF;
    END $$;
    REVOKE ALL ON SCHEMA public FROM PUBLIC;
    GRANT USAGE ON SCHEMA public TO cr_app;
    CREATE FUNCTION cr_workspace_id() RETURNS uuid LANGUAGE sql STABLE
        AS $$ SELECT nullif(current_setting('cr.workspace_id', true), '')::uuid $$;
    CREATE FUNCTION cr_actor_id() RETURNS uuid LANGUAGE sql STABLE
        AS $$ SELECT nullif(current_setting('cr.actor_id', true), '')::uuid $$;
    REVOKE ALL ON FUNCTION cr_workspace_id(), cr_actor_id(),
        cr_touch_version(), cr_immutable_source_content() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION cr_workspace_id(), cr_actor_id() TO cr_app;

    ALTER TABLE users ENABLE ROW LEVEL SECURITY;
    ALTER TABLE users FORCE ROW LEVEL SECURITY;
    CREATE POLICY users_self ON users FOR SELECT TO cr_app USING (
        id=cr_actor_id() AND status='active' AND cr_workspace_id() IS NOT NULL
        AND EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id=cr_workspace_id()
            AND m.user_id=users.id AND m.status='active'));

    ALTER TABLE memberships ENABLE ROW LEVEL SECURITY;
    ALTER TABLE memberships FORCE ROW LEVEL SECURITY;
    CREATE POLICY memberships_self ON memberships FOR SELECT TO cr_app USING (
        workspace_id=cr_workspace_id() AND user_id=cr_actor_id() AND status='active');

    ALTER TABLE workspaces ENABLE ROW LEVEL SECURITY;
    ALTER TABLE workspaces FORCE ROW LEVEL SECURITY;
    CREATE POLICY workspaces_member ON workspaces FOR SELECT TO cr_app USING (
        id=cr_workspace_id() AND status='active' AND EXISTS (
            SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id
            WHERE m.workspace_id=workspaces.id AND m.user_id=cr_actor_id()
                AND m.status='active' AND u.status='active'));

    GRANT SELECT ON users, memberships, workspaces TO cr_app;
    GRANT SELECT ON alembic_version TO cr_app;
    GRANT SELECT, INSERT, UPDATE ON infrastructure_checks TO cr_app;
    """)
    for table in ("sources", "source_versions", "chunks"):
        # Identifiers are static migration literals, never request input.
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        predicate = (
            "workspace_id=cr_workspace_id() AND EXISTS "
            "(SELECT 1 FROM workspaces w WHERE w.id=cr_workspace_id())"
        )
        op.execute(
            f"CREATE POLICY {table}_workspace ON {table} TO cr_app "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO cr_app")


def downgrade():
    raise RuntimeError("Removing tenant security requires an explicit reviewed recovery plan")

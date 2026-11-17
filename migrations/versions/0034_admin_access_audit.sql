CREATE TABLE admin_access_events (
    id uuid NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    workspace_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    action varchar(24) NOT NULL,
    decision varchar(16) NOT NULL,
    role_at_access varchar(16) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT fk_admin_access_events_member FOREIGN KEY (workspace_id, actor_id)
        REFERENCES memberships(workspace_id, user_id),
    CONSTRAINT ck_admin_access_events_action CHECK (action IN ('operations_view','audit_view')),
    CONSTRAINT ck_admin_access_events_decision CHECK (decision IN ('allowed','denied')),
    CONSTRAINT ck_admin_access_events_role CHECK (role_at_access IN ('owner','admin','member')),
    CONSTRAINT ck_admin_access_events_binding CHECK (
        (decision='allowed' AND role_at_access IN ('owner','admin'))
        OR (decision='denied' AND role_at_access='member'))
);
CREATE INDEX ix_admin_access_events_workspace ON admin_access_events(workspace_id,created_at,id);
CREATE INDEX ix_admin_access_events_actor ON admin_access_events(workspace_id,actor_id,created_at);
ALTER TABLE admin_access_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE admin_access_events FORCE ROW LEVEL SECURITY;
CREATE POLICY admin_access_events_read ON admin_access_events FOR SELECT TO cr_app
    USING (workspace_id=cr_workspace_id() AND EXISTS (
        SELECT 1 FROM workspaces WHERE id=cr_workspace_id()) AND (actor_id=cr_actor_id() OR EXISTS (
        SELECT 1 FROM memberships WHERE workspace_id=cr_workspace_id() AND user_id=cr_actor_id()
            AND status='active' AND role IN ('owner','admin'))));
CREATE POLICY admin_access_events_append ON admin_access_events FOR INSERT TO cr_app
    WITH CHECK (workspace_id=cr_workspace_id() AND actor_id=cr_actor_id() AND EXISTS (
        SELECT 1 FROM workspaces WHERE id=cr_workspace_id()) AND EXISTS (
        SELECT 1 FROM memberships WHERE workspace_id=cr_workspace_id() AND user_id=cr_actor_id()
            AND status='active' AND role=role_at_access));
-- The application may not supply IDs/timestamps or update/delete history.
GRANT SELECT ON admin_access_events TO cr_app;
GRANT INSERT(workspace_id,actor_id,action,decision,role_at_access) ON admin_access_events TO cr_app;

-- Freeze the complete initial policy projection. Later extra/permissive policies
-- must fail readiness, rather than silently broadening audit visibility.
DO $audit_ready$
DECLARE policies jsonb; definition text;
BEGIN
    SELECT jsonb_agg(jsonb_build_array(polname,polcmd,polroles,polpermissive,
        pg_get_expr(polqual,polrelid),pg_get_expr(polwithcheck,polrelid)) ORDER BY polname)
    INTO policies FROM pg_policy WHERE polrelid='public.admin_access_events'::regclass;
    EXECUTE format($function$
        CREATE FUNCTION admin_access_audit_ready() RETURNS boolean LANGUAGE sql STABLE AS $body$
        SELECT (SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
            WHERE oid='public.admin_access_events'::regclass)
            AND has_table_privilege('cr_app','admin_access_events','SELECT')
            AND NOT has_table_privilege('cr_app','admin_access_events','INSERT')
            AND NOT has_any_column_privilege('cr_app','admin_access_events','UPDATE')
            AND NOT has_table_privilege('cr_app','admin_access_events','DELETE,TRUNCATE')
            AND has_column_privilege('cr_app','admin_access_events','action','INSERT')
            AND has_column_privilege('cr_app','admin_access_events','workspace_id','INSERT')
            AND has_column_privilege('cr_app','admin_access_events','actor_id','INSERT')
            AND has_column_privilege('cr_app','admin_access_events','decision','INSERT')
            AND has_column_privilege('cr_app','admin_access_events','role_at_access','INSERT')
            AND NOT has_column_privilege('cr_app','admin_access_events','id','INSERT')
            AND NOT has_column_privilege('cr_app','admin_access_events','created_at','INSERT')
            AND (SELECT jsonb_agg(jsonb_build_array(polname,polcmd,polroles,polpermissive,
                pg_get_expr(polqual,polrelid),pg_get_expr(polwithcheck,polrelid)) ORDER BY polname)
                FROM pg_policy WHERE polrelid='public.admin_access_events'::regclass)=%L::jsonb
        $body$
    $function$,policies::text);
    REVOKE ALL ON FUNCTION admin_access_audit_ready() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION admin_access_audit_ready() TO cr_app;
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0033_preparation_schedules' IN definition)=0
        OR position('RETURN public.cr_model_resume_ready();' IN definition)=0 THEN
        RAISE EXCEPTION 'unexpected consent readiness migration contract';
    END IF;
    definition := replace(definition,'0033_preparation_schedules','0034_admin_access_audit');
    definition := replace(definition,'RETURN public.cr_model_resume_ready();',
        'IF public.admin_access_audit_ready() IS NOT TRUE THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();');
    EXECUTE definition;
END $audit_ready$;

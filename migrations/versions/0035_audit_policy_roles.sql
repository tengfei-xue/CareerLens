-- Compare canonical policy definitions with stable role names, never cluster-local OIDs.
-- Build expected policies independently: upgrading must not bless policy drift.
CREATE TEMP TABLE audit_policy_template (LIKE public.admin_access_events) ON COMMIT DROP;
CREATE POLICY admin_access_events_read ON audit_policy_template FOR SELECT TO cr_app
    USING (workspace_id=cr_workspace_id() AND EXISTS (
        SELECT 1 FROM workspaces WHERE id=cr_workspace_id()) AND (actor_id=cr_actor_id() OR EXISTS (
        SELECT 1 FROM memberships WHERE workspace_id=cr_workspace_id() AND user_id=cr_actor_id()
            AND status='active' AND role IN ('owner','admin'))));
CREATE POLICY admin_access_events_append ON audit_policy_template FOR INSERT TO cr_app
    WITH CHECK (workspace_id=cr_workspace_id() AND actor_id=cr_actor_id() AND EXISTS (
        SELECT 1 FROM workspaces WHERE id=cr_workspace_id()) AND EXISTS (
        SELECT 1 FROM memberships WHERE workspace_id=cr_workspace_id() AND user_id=cr_actor_id()
            AND status='active' AND role=role_at_access));

DO $audit_ready$
DECLARE policies jsonb; definition text;
BEGIN
    SELECT jsonb_agg(jsonb_build_array(polname,polcmd,(SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_roles r WHERE r.oid=ANY(p.polroles)),polpermissive,
        replace(pg_get_expr(polqual,polrelid),'audit_policy_template.','admin_access_events.'),
        replace(pg_get_expr(polwithcheck,polrelid),'audit_policy_template.','admin_access_events.')) ORDER BY polname)
    INTO policies FROM pg_policy p WHERE polrelid='pg_temp.audit_policy_template'::regclass;
    EXECUTE format($function$
        CREATE OR REPLACE FUNCTION public.admin_access_audit_ready() RETURNS boolean LANGUAGE sql STABLE AS $body$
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
            AND (SELECT jsonb_agg(jsonb_build_array(polname,polcmd,(SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_roles r WHERE r.oid=ANY(p.polroles)),polpermissive,
                pg_get_expr(polqual,polrelid),pg_get_expr(polwithcheck,polrelid)) ORDER BY polname)
                FROM pg_policy p WHERE polrelid='public.admin_access_events'::regclass)=%L::jsonb
        $body$
    $function$,policies::text);
    REVOKE ALL ON FUNCTION admin_access_audit_ready() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION admin_access_audit_ready() TO cr_app;
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0034_admin_access_audit' IN definition)=0
        OR position('public.admin_access_audit_ready()' IN definition)=0 THEN
        RAISE EXCEPTION 'unexpected consent readiness migration contract';
    END IF;
    definition := replace(definition,'0034_admin_access_audit','0035_audit_policy_roles');
    EXECUTE definition;
END $audit_ready$;

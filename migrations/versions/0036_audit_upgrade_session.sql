-- PostgreSQL treats the current backend's temporary namespace as creatable for
-- every tested role, independent of durable schema grants. 0035 legitimately
-- creates that namespace for its policy template. Do not mistake it for an
-- executor's durable CREATE grant; all other namespace checks remain strict.
DO $session_ready$
DECLARE definition text; original text;
BEGIN
    original := 'NOT EXISTS (SELECT 1 FROM pg_namespace WHERE has_schema_privilege(r.oid,oid,''CREATE''))';
    definition := pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure);
    IF position(original IN definition)=0 THEN
        RAISE EXCEPTION 'unexpected resume namespace readiness contract';
    END IF;
    definition := replace(definition,original,
        'NOT EXISTS (SELECT 1 FROM pg_namespace WHERE oid<>pg_my_temp_schema() AND has_schema_privilege(r.oid,oid,''CREATE''))');
    EXECUTE definition;
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0035_audit_policy_roles' IN definition)=0 THEN
        RAISE EXCEPTION 'unexpected consent readiness migration contract';
    END IF;
    EXECUTE replace(definition,'0035_audit_policy_roles','0036_audit_upgrade_session');
END $session_ready$;

CREATE TABLE user_preferences (
    workspace_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    revision integer NOT NULL,
    time_budget_seconds integer NOT NULL,
    timezone varchar(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, owner_id),
    CONSTRAINT fk_user_preferences_owner FOREIGN KEY (workspace_id, owner_id)
        REFERENCES memberships(workspace_id, user_id),
    CONSTRAINT ck_user_preferences_revision CHECK (revision BETWEEN 1 AND 100001),
    CONSTRAINT ck_user_preferences_budget CHECK (time_budget_seconds IN (600,1200)),
    CONSTRAINT ck_user_preferences_timezone CHECK (timezone IN ('Asia/Shanghai','Asia/Hong_Kong',
        'Asia/Tokyo','UTC','America/Los_Angeles','America/New_York','Europe/London'))
);
ALTER TABLE user_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_preferences FORCE ROW LEVEL SECURITY;
CREATE POLICY user_preferences_owner ON user_preferences TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT, INSERT, UPDATE ON user_preferences TO cr_app;

CREATE FUNCTION user_preferences_guard_row() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (TG_OP='INSERT' AND NEW.revision<>1) OR (TG_OP='UPDATE' AND (
        (NEW.workspace_id,NEW.owner_id,NEW.created_at)
            IS DISTINCT FROM (OLD.workspace_id,OLD.owner_id,OLD.created_at)
        OR NEW.revision<>OLD.revision+1)) THEN
        RAISE EXCEPTION 'invalid preferences revision or identity' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER user_preferences_guard BEFORE INSERT OR UPDATE ON user_preferences
    FOR EACH ROW EXECUTE FUNCTION user_preferences_guard_row();

DO $readiness$
DECLARE definition text;
BEGIN
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0031_saved_resources' IN definition) = 0
        OR position('RETURN public.cr_model_resume_ready();' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected consent readiness migration contract';
    END IF;
    definition := replace(definition, '0031_saved_resources', '0032_user_preferences');
    definition := replace(definition, 'RETURN public.cr_model_resume_ready();',
        $patch$IF NOT (SELECT c.relrowsecurity AND c.relforcerowsecurity
            FROM pg_class c WHERE c.oid='public.user_preferences'::regclass)
           OR has_table_privilege('cr_app','user_preferences','SELECT') IS NOT TRUE
           OR has_table_privilege('cr_app','user_preferences','INSERT') IS NOT TRUE
           OR has_table_privilege('cr_app','user_preferences','UPDATE') IS NOT TRUE
           OR has_table_privilege('cr_app','user_preferences','DELETE') IS TRUE
           OR NOT EXISTS (SELECT 1 FROM pg_policy p
               WHERE p.polrelid='public.user_preferences'::regclass AND p.polname='user_preferences_owner'
                 AND p.polcmd='*' AND p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='cr_app')]
                 AND pg_get_expr(p.polqual,p.polrelid)='((workspace_id = cr_workspace_id()) AND (owner_id = cr_actor_id()))'
                 AND pg_get_expr(p.polwithcheck,p.polrelid)='((workspace_id = cr_workspace_id()) AND (owner_id = cr_actor_id()))')
           OR NOT EXISTS (SELECT 1 FROM pg_trigger t WHERE t.tgrelid='public.user_preferences'::regclass
               AND t.tgname='user_preferences_guard' AND t.tgenabled='O'
               AND t.tgfoid='public.user_preferences_guard_row()'::regprocedure)
        THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();$patch$);
    EXECUTE definition;
END $readiness$;

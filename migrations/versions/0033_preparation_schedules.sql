CREATE TABLE preparation_schedules (
    workspace_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    revision integer NOT NULL,
    availability_json jsonb,
    items_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, owner_id),
    CONSTRAINT fk_preparation_schedules_owner FOREIGN KEY (workspace_id, owner_id)
        REFERENCES memberships(workspace_id, user_id),
    CONSTRAINT ck_preparation_schedules_revision CHECK (revision BETWEEN 1 AND 1000000000),
    CONSTRAINT ck_preparation_schedules_availability CHECK (
        availability_json IS NULL OR jsonb_typeof(availability_json)='object'),
    CONSTRAINT ck_preparation_schedules_items CHECK (
        jsonb_typeof(items_json)='array' AND jsonb_array_length(items_json)<=500)
);
ALTER TABLE preparation_schedules ENABLE ROW LEVEL SECURITY;
ALTER TABLE preparation_schedules FORCE ROW LEVEL SECURITY;
CREATE POLICY preparation_schedules_owner ON preparation_schedules TO cr_app
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id())
    WITH CHECK (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id());
GRANT SELECT, INSERT, UPDATE ON preparation_schedules TO cr_app;

CREATE FUNCTION preparation_schedules_guard_row() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (TG_OP='INSERT' AND NEW.revision<>1) OR (TG_OP='UPDATE' AND (
        (NEW.workspace_id,NEW.owner_id,NEW.created_at)
            IS DISTINCT FROM (OLD.workspace_id,OLD.owner_id,OLD.created_at)
        OR NEW.revision<>OLD.revision+1)) THEN
        RAISE EXCEPTION 'invalid schedule revision or identity' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER preparation_schedules_guard BEFORE INSERT OR UPDATE ON preparation_schedules
    FOR EACH ROW EXECUTE FUNCTION preparation_schedules_guard_row();

DO $readiness$
DECLARE definition text;
BEGIN
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0032_user_preferences' IN definition) = 0
        OR position('RETURN public.cr_model_resume_ready();' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected consent readiness migration contract';
    END IF;
    definition := replace(definition, '0032_user_preferences', '0033_preparation_schedules');
    definition := replace(definition, 'RETURN public.cr_model_resume_ready();',
        $patch$IF NOT (SELECT c.relrowsecurity AND c.relforcerowsecurity
            FROM pg_class c WHERE c.oid='public.preparation_schedules'::regclass)
           OR has_table_privilege('cr_app','preparation_schedules','SELECT') IS NOT TRUE
           OR has_table_privilege('cr_app','preparation_schedules','INSERT') IS NOT TRUE
           OR has_table_privilege('cr_app','preparation_schedules','UPDATE') IS NOT TRUE
           OR has_table_privilege('cr_app','preparation_schedules','DELETE') IS TRUE
           OR NOT EXISTS (SELECT 1 FROM pg_policy p
               WHERE p.polrelid='public.preparation_schedules'::regclass AND p.polname='preparation_schedules_owner'
                 AND p.polcmd='*' AND p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='cr_app')]
                 AND pg_get_expr(p.polqual,p.polrelid)='((workspace_id = cr_workspace_id()) AND (owner_id = cr_actor_id()))'
                 AND pg_get_expr(p.polwithcheck,p.polrelid)='((workspace_id = cr_workspace_id()) AND (owner_id = cr_actor_id()))')
           OR NOT EXISTS (SELECT 1 FROM pg_trigger t WHERE t.tgrelid='public.preparation_schedules'::regclass
               AND t.tgname='preparation_schedules_guard' AND t.tgenabled='O'
               AND t.tgfoid='public.preparation_schedules_guard_row()'::regprocedure)
        THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();$patch$);
    EXECUTE definition;
END $readiness$;

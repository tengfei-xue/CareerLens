ALTER TABLE role_versions ADD COLUMN archived boolean NOT NULL DEFAULT false;

DO $readiness$
DECLARE definition text;
BEGIN
    definition := pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure);
    IF position('0028_role_versions' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready migration contract';
    END IF;
    definition := replace(definition, '0028_role_versions', '0029_role_archive');
    IF position('RETURN public.cr_model_resume_ready();' IN definition) = 0 THEN
        RAISE EXCEPTION 'unexpected cr_model_consent_ready readiness contract';
    END IF;
    definition := replace(definition,
        'RETURN public.cr_model_resume_ready();',
        $patch$IF NOT EXISTS (SELECT 1 FROM pg_attribute
            WHERE attrelid='public.role_versions'::regclass AND attname='archived'
                AND atttypid='boolean'::regtype AND attnotnull AND NOT attisdropped)
        THEN RETURN false; END IF; RETURN public.cr_model_resume_ready();$patch$);
    EXECUTE definition;
END $readiness$;

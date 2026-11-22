CREATE OR REPLACE FUNCTION public.cr_preparation_item_answer_valid(
    snapshot jsonb, focus jsonb, item jsonb
) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,public AS $$
DECLARE a jsonb; q jsonb; n integer:=0; expected jsonb; batch jsonb;
BEGIN
    IF snapshot->'plan'->'model_consent'->'processing'->>'adapter_version'
        IS DISTINCT FROM 'deepseek-strict-preparation-report-v4'
       AND snapshot->'plan'->'model_consent'->'processing'->>'adapter_version'
        IS DISTINCT FROM 'deepseek-strict-preparation-report-v5' THEN
        RETURN NOT item ? 'answer_status';
    END IF;
    IF snapshot->'plan'->'model_consent'->'processing'->>'adapter_version'
        IS DISTINCT FROM 'deepseek-strict-preparation-report-v5' THEN
        IF snapshot ? 'answer_round' THEN
            FOR q IN SELECT value FROM jsonb_array_elements(snapshot->'answer_round'->'questions') LOOP
                IF q->'requirement_line'=focus->'line' THEN
                    expected:=snapshot->'answer_round'->'answers'->n->'status'; EXIT;
                END IF;
                n:=n+1;
            END LOOP;
        END IF;
    ELSE
        IF snapshot ? 'answer_round' THEN RETURN false; END IF;
        IF NOT (snapshot ? 'answer_batches') THEN
            RETURN focus->>'status'<>'not_mentioned' AND NOT item ? 'answer_status';
        END IF;
        IF public.cr_preparation_answer_batches_valid(snapshot->'answer_batches') IS NOT TRUE THEN
            RETURN false;
        END IF;
        batch:=snapshot->'answer_batches'->0;
        FOR q IN SELECT value FROM jsonb_array_elements(batch->'questions') LOOP
            IF q->'requirement_line'=focus->'line' THEN
                expected:=batch->'answers'->n->'status'; EXIT;
            END IF;
            n:=n+1;
        END LOOP;
    END IF;
    RETURN item->'answer_status' IS NOT DISTINCT FROM expected;
END $$;

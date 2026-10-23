-- Preserve the signature and grants; reject SQL NULL as well as malformed JSON.
CREATE OR REPLACE FUNCTION public.cr_model_reuse_operation(
 operation_key uuid,binding_value jsonb,payload_hash text,config_value jsonb,lease_owner text,lease_fence integer
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET row_security=on SET lock_timeout='2s' AS $$
DECLARE o public.tool_operations;
BEGIN
 IF operation_key IS NULL OR binding_value IS NULL OR jsonb_typeof(binding_value) IS DISTINCT FROM 'object'
   OR payload_hash IS NULL OR payload_hash !~ '^[0-9a-f]{64}$'
   OR config_value IS NULL OR jsonb_typeof(config_value) IS DISTINCT FROM 'object'
   OR lease_owner IS NULL OR btrim(lease_owner)='' OR lease_fence IS NULL OR lease_fence<1 THEN
   RAISE EXCEPTION 'model reuse binding invalid' USING ERRCODE='23514';
 END IF;
 -- Keep shape checks separate: config validation removes object keys and rejects scalars.
 IF NOT coalesce(public.cr_model_binding_valid(binding_value),false)
   OR NOT coalesce(public.cr_model_config_valid(config_value),false) THEN
   RAISE EXCEPTION 'model reuse binding invalid' USING ERRCODE='23514';
 END IF;
 o:=public.cr_model_lock_operation(operation_key);
 IF o.id IS NULL OR o.status IS DISTINCT FROM 'SUCCEEDED'
   OR o.binding_json IS DISTINCT FROM binding_value
   OR o.binding_sha256 IS DISTINCT FROM public.cr_model_json_sha(binding_value)
   OR o.payload_sha256 IS DISTINCT FROM payload_hash
   OR o.operation_config_json IS DISTINCT FROM config_value THEN RETURN NULL; END IF;
 PERFORM public.cr_model_assert_active(o.id,lease_owner,lease_fence,false,true);
 IF o.result_sha256 IS DISTINCT FROM public.cr_model_json_sha(o.result_json) THEN
   RAISE EXCEPTION 'model result digest invalid' USING ERRCODE='23514';
 END IF;
 RETURN o.result_json;
END $$;
ALTER FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb,text,integer) OWNER TO cr_model_ledger_executor;
REVOKE ALL ON FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.cr_model_reuse_operation(uuid,jsonb,text,jsonb,text,integer) TO cr_app;

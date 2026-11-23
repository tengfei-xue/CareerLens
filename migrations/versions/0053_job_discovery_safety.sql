GRANT SELECT,DELETE ON job_postings,job_discovery_runs TO cr_personal_data_executor;
CREATE POLICY personal_erasure_read ON job_postings FOR SELECT TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id());
CREATE POLICY personal_erasure_delete ON job_postings FOR DELETE TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id()
        AND public.cr_personal_deletion_authorized());
CREATE POLICY personal_erasure_read ON job_discovery_runs FOR SELECT TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id());
CREATE POLICY personal_erasure_delete ON job_discovery_runs FOR DELETE TO cr_personal_data_executor
    USING (workspace_id=cr_workspace_id() AND owner_id=cr_actor_id()
        AND public.cr_personal_deletion_authorized());

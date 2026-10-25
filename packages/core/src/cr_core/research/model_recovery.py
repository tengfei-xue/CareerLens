"""Explicit, recoverable stop for a successful model result awaiting evidence.

The workflow uses this only for exact evidence or publish authorization denials.
"""

from sqlalchemy import Engine, text

from cr_core.research.tasks import FencedRunError, ResearchTaskError, RunLease
from cr_core.tenancy import WorkspaceContext, workspace_session


def stop_model_publish_for_evidence(
    engine: Engine, identity: WorkspaceContext, lease: RunLease
) -> None:
    with workspace_session(engine, identity) as session:
        params = {
            "workspace": identity.workspace_id,
            "task": lease.task_id,
            "run": lease.run_id,
            "owner": lease.owner,
            "token": lease.fencing_token,
        }
        task = session.execute(
            text("""SELECT owner_id,current_run_id,status,model_ledger_required,
                cancel_requested,pause_requested FROM research_tasks
                WHERE workspace_id=:workspace AND id=:task FOR UPDATE"""),
            params,
        ).one_or_none()
        if task is None or task.current_run_id != lease.run_id:
            raise FencedRunError()
        if task.owner_id != identity.actor_id:
            raise ResearchTaskError("task_not_found")
        if task.cancel_requested:
            raise ResearchTaskError("task_cancelled")
        if task.pause_requested:
            raise ResearchTaskError("task_paused")
        run = session.execute(
            text("""SELECT status,graph_version,input_snapshot,model_ledger_required
                FROM research_runs WHERE workspace_id=:workspace AND id=:run AND task_id=:task
                FOR UPDATE"""),
            params,
        ).one_or_none()
        if run is None or run.status != "running":
            raise FencedRunError()
        if not session.scalar(
            text("""SELECT EXISTS (SELECT 1 FROM research_runs
                WHERE workspace_id=:workspace AND id=:run AND lease_owner=:owner
                  AND fencing_token=:token AND lease_until>clock_timestamp())"""),
            params,
        ):
            raise FencedRunError()
        if (
            task.status != "running"
            or not task.model_ledger_required
            or not run.model_ledger_required
            or run.graph_version != "research-model-v2"
            or run.input_snapshot.get("schema_version") != "profile-plan-v2"
        ):
            raise ResearchTaskError("model_publish_not_eligible")
        operation = session.scalar(
            text("""SELECT id FROM tool_operations
                WHERE workspace_id=:workspace AND task_id=:task AND run_id=:run
                  AND operation_slot='report.generate.v1' AND status='SUCCEEDED'
                  AND result_json IS NOT NULL AND result_json<>'null'::jsonb
                  AND result_json<>'{}'::jsonb AND result_sha256 IS NOT NULL AND result_sha256<>''
                  AND NOT EXISTS (SELECT 1 FROM model_report_publications
                      WHERE workspace_id=:workspace AND run_id=:run)"""),
            params,
        )
        if operation is None:
            raise ResearchTaskError("model_publish_not_eligible")
        count = session.execute(
            text("""UPDATE research_runs SET status='retry_wait',lease_owner=NULL,lease_until=NULL,
                error_code='model_publish_evidence_unavailable',finished_at=now()
                WHERE workspace_id=:workspace AND id=:run AND status='running'
                  AND lease_owner=:owner AND fencing_token=:token AND lease_until>clock_timestamp()
                """),
            params,
        ).rowcount
        if count != 1:
            raise FencedRunError()
        session.execute(
            text("""UPDATE research_tasks SET status='retry_wait',updated_at=now(),version=version+1
                WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run"""),
            params,
        )
        session.execute(
            text("""INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
                SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'model_publish_blocked',
                    jsonb_build_object('error_code','model_publish_evidence_unavailable',
                                       'operation_id',CAST(:operation AS uuid))
                FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task"""),
            {**params, "operation": operation},
        )

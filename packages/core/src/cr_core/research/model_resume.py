"""Explicit recovery dispatch; the caller retains the key across response loss."""

from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import WorkspaceContext, workspace_session


def resume_model_publish(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    run_id: UUID,
    resume_key: str,
    *,
    expected_resume_no: int | None = None,
) -> dict:
    if not isinstance(resume_key, str) or not resume_key.strip() or len(resume_key) > 128:
        raise ResearchTaskError("invalid_resume_key")
    if expected_resume_no is not None and (
        type(expected_resume_no) is not int or not 0 <= expected_resume_no < 2147483647
    ):
        raise ResearchTaskError("invalid_resume_generation")
    try:
        with workspace_session(engine, identity) as session:
            if expected_resume_no is not None:
                # Match the executor's key-before-task lock order. A prior
                # receipt may be replayed after the worker has already advanced.
                session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                    {"scope": f"{identity.workspace_id}:{identity.actor_id}:{resume_key}"},
                )
                row = session.execute(
                    text("""SELECT t.owner_id FROM research_tasks t
                        JOIN research_runs r ON r.workspace_id=t.workspace_id
                          AND r.task_id=t.id AND r.id=:run
                        WHERE t.workspace_id=:workspace AND t.id=:task FOR UPDATE OF t"""),
                    {"workspace": identity.workspace_id, "task": task_id, "run": run_id},
                ).one_or_none()
                if row is None or row.owner_id != identity.actor_id:
                    raise ResearchTaskError("task_not_found")
                # A fresh statement after acquiring the task lock observes a
                # concurrently completed dispatch, rather than its old join row.
                resume_no = session.scalar(
                    text("SELECT resume_no FROM research_runs WHERE workspace_id=:w AND id=:r"),
                    {"w": identity.workspace_id, "r": run_id},
                )
                previous = session.execute(
                    text("""SELECT task_id,run_id,resume_no FROM research_outbox_events
                        WHERE workspace_id=:workspace AND resume_actor_id=:actor
                          AND resume_key=:key"""),
                    {
                        "workspace": identity.workspace_id,
                        "actor": identity.actor_id,
                        "key": resume_key,
                    },
                ).one_or_none()
                if previous is not None:
                    if previous.task_id != task_id or previous.run_id != run_id:
                        raise ResearchTaskError("resume_key_conflict")
                    if previous.resume_no != expected_resume_no + 1:
                        raise ResearchTaskError("resume_generation_conflict")
                elif resume_no != expected_resume_no:
                    raise ResearchTaskError("resume_generation_conflict")
            return session.scalar(
                text("SELECT public.cr_model_resume_publish_run(:task,:run,:key)"),
                {"task": task_id, "run": run_id, "key": resume_key},
            )
    except DBAPIError as exc:
        codes = {
            "P0404": "task_not_found",
            "P0409": "resume_key_conflict",
            "P0422": "model_publish_not_eligible",
            "P0423": "task_cancelled",
            "P0424": "task_paused",
            "P0425": "invalid_resume_key",
        }
        code = codes.get(getattr(exc.orig, "sqlstate", None))
        if code is not None:
            raise ResearchTaskError(code) from None
        raise


def get_model_publish_recovery(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> dict:
    """Read-only affordance; the resume transaction rechecks all eligibility."""
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.execute(
            text("""SELECT t.owner_id,t.status,t.current_run_id,t.cancel_requested,
                t.pause_requested,t.model_ledger_required AS task_model,r.status AS run_status,
                r.resume_no,r.graph_version,r.model_ledger_required AS run_model,
                r.input_snapshot->>'schema_version' AS input_schema,
                r.input_snapshot->'plan'->>'status' AS plan_status,
                r.lease_owner,r.lease_until,
                EXISTS (SELECT 1 FROM tool_operations o WHERE o.workspace_id=t.workspace_id
                    AND o.task_id=t.id AND o.run_id=r.id AND o.status IN ('STARTED','UNKNOWN'))
                    AS result_unknown,
                EXISTS (SELECT 1 FROM tool_operations o WHERE o.workspace_id=t.workspace_id
                    AND o.task_id=t.id AND o.run_id=r.id AND o.operation_slot='report.generate.v1'
                    AND o.status='SUCCEEDED' AND o.result_json IS NOT NULL
                    AND o.result_sha256 IS NOT NULL) AS result_available,
                EXISTS (SELECT 1 FROM model_report_publications p
                    WHERE p.workspace_id=t.workspace_id AND p.run_id=r.id) AS published
                FROM research_tasks t LEFT JOIN research_runs r
                    ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.id=:task"""),
            {"workspace": identity.workspace_id, "task": task_id},
        ).one_or_none()
    if row is None or row.owner_id != identity.actor_id:
        raise ResearchTaskError("task_not_found")
    if not (
        row.task_model
        and row.run_model
        and row.graph_version == "research-model-v2"
        and row.input_schema == "profile-plan-v2"
        and row.plan_status == "confirmed"
    ):
        reason = "unsupported"
    elif row.cancel_requested or row.pause_requested:
        reason = "control_requested"
    elif row.result_unknown:
        reason = "result_unknown"
    elif row.published:
        reason = "already_published"
    elif (
        row.status != "retry_wait"
        or row.run_status != "retry_wait"
        or row.lease_owner is not None
        or row.lease_until is not None
    ):
        reason = "not_stopped"
    elif not row.result_available:
        reason = "result_unavailable"
    else:
        reason = "ready"
    return {
        "task_id": task_id,
        "run_id": row.current_run_id,
        "resume_no": row.resume_no,
        "eligible": reason == "ready",
        "reason": reason,
    }

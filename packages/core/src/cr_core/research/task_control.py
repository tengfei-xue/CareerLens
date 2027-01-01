"""Owner and version checks for explicit task controls."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.research.delivery import append_research_delivery
from cr_core.research.errors import ResearchTaskError
from cr_core.research.events import append_task_event
from cr_core.research.planning import execution_plan
from cr_core.tenancy import WorkspaceContext, workspace_session


def resume_plan_ready(snapshot: dict) -> bool:
    if snapshot.get("schema_version") == "profile-plan-v2":
        return snapshot.get("plan", {}).get("status") == "confirmed"
    try:
        execution_plan(snapshot)
    except ValueError:
        return False
    return True


def _guard_profile_owner(session, identity, task_id, *, expected_version: int | None = None):
    if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
        raise ResearchTaskError("invalid_task_version")
    row = session.execute(
        text("""SELECT t.owner_id,t.status,t.version,r.input_snapshot,t.model_ledger_required task_model,
            r.model_ledger_required run_model,r.graph_version FROM research_tasks t
            JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:w AND t.id=:t FOR UPDATE OF t,r"""),
        {"w": identity.workspace_id, "t": task_id},
    ).one_or_none()
    if expected_version is not None:
        # Web controls are always owner-bound, including legacy workspace tasks.
        # The task/run lock holds the version check through the subsequent write.
        if row is None or row.owner_id != identity.actor_id:
            raise ResearchTaskError("task_not_found")
        if row.version != expected_version:
            raise ResearchTaskError("task_version_conflict")
    if (
        row
        and (
            row.input_snapshot.get("schema_version") in {"profile-plan-v1", "profile-plan-v2"}
            or row.task_model
            or row.run_model
            or row.graph_version != "research-v1"
        )
        and row.owner_id != identity.actor_id
    ):
        raise ResearchTaskError("task_not_found")
    return row


def request_cancel(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int | None = None,
) -> None:
    with workspace_session(engine, identity) as session:
        pending = _guard_profile_owner(
            session, identity, task_id, expected_version=expected_version
        )
        if (
            pending
            and pending.status == "waiting_user"
            and pending.input_snapshot.get("schema_version")
            in {"profile-plan-v1", "profile-plan-v2"}
        ):
            raise ResearchTaskError("plan_decision_required")
        row = session.execute(
            text("""
            UPDATE research_tasks SET cancel_requested=true,
                status=CASE WHEN status IN ('queued','paused') THEN 'cancelled' ELSE status END,
                updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task
              AND status NOT IN ('succeeded','partial','failed','cancelled')
            RETURNING current_run_id
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        ).one_or_none()
        if row is not None:
            session.execute(
                text("""
                UPDATE research_runs SET status='cancelled',finished_at=now(),error_code='task_cancelled'
                WHERE workspace_id=:workspace AND task_id=:task AND status IN ('queued','paused')
                  AND id=:run
                """),
                {"workspace": identity.workspace_id, "task": task_id, "run": row.current_run_id},
            )
            append_task_event(
                session, identity, task_id, row.current_run_id, "cancel_requested", {}
            )
    if row is None:
        raise ResearchTaskError("task_not_cancellable")


def request_pause(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int | None = None,
) -> None:
    with workspace_session(engine, identity) as session:
        pending = _guard_profile_owner(
            session, identity, task_id, expected_version=expected_version
        )
        row = session.execute(
            text("""
            UPDATE research_tasks SET pause_requested=true,
                status=CASE WHEN status='queued' THEN 'paused' ELSE status END,
                updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task
              AND (status IN ('queued','running') OR (status='retry_wait' AND :model_retry_wait))
              AND NOT cancel_requested
            RETURNING current_run_id,status
            """),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "model_retry_wait": bool(
                    pending and pending.input_snapshot.get("schema_version") == "profile-plan-v2"
                ),
            },
        ).one_or_none()
        if row is not None:
            if row.status == "paused":
                session.execute(
                    text("""
                    UPDATE research_runs SET status='paused',finished_at=now(),error_code='task_paused'
                    WHERE workspace_id=:workspace AND id=:run AND status='queued'
                    """),
                    {"workspace": identity.workspace_id, "run": row.current_run_id},
                )
            append_task_event(session, identity, task_id, row.current_run_id, "pause_requested", {})
    if row is None:
        raise ResearchTaskError("task_not_pausable")


def close_unrecoverable_task(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int,
) -> None:
    """Move a reconciling task with an UNKNOWN model call to the failed terminal state.

    Reconciling means the model call's outcome cannot be recovered: the budget is
    blocked and no publication exists. Without this exit the task would stay in
    that state forever. The usage hold and operation row are intentionally left
    untouched because the real cost is unknown.
    """
    with workspace_session(engine, identity) as session:
        task = _guard_profile_owner(session, identity, task_id, expected_version=expected_version)
        if task is None or task.status != "reconciling":
            raise ResearchTaskError("task_not_closable")
        run = session.execute(
            text("""SELECT r.id,r.status,o.id operation_id,o.status operation_status
                FROM research_runs r
                LEFT JOIN tool_operations o
                  ON o.workspace_id=r.workspace_id AND o.run_id=r.id
                WHERE r.workspace_id=:workspace AND r.task_id=:task
                  AND r.id=(SELECT current_run_id FROM research_tasks
                      WHERE workspace_id=:workspace AND id=:task)
                FOR UPDATE OF r"""),
            {"workspace": identity.workspace_id, "task": task_id},
        ).one_or_none()
        if run is None or run.status != "reconciling" or run.operation_status != "UNKNOWN":
            raise ResearchTaskError("task_not_closable")
        if session.execute(
            text("""SELECT 1 FROM model_report_publications
                WHERE workspace_id=:workspace AND task_id=:task"""),
            {"workspace": identity.workspace_id, "task": task_id},
        ).first():
            raise ResearchTaskError("task_not_closable")
        closed = session.execute(
            text("""UPDATE research_tasks SET status='failed',updated_at=now(),version=version+1
                WHERE workspace_id=:workspace AND id=:task
                  AND status='reconciling' AND version=:version
                RETURNING version"""),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "version": expected_version,
            },
        ).one_or_none()
        if closed is None:
            raise ResearchTaskError("task_version_conflict")
        session.execute(
            text("""UPDATE research_runs SET status='failed',finished_at=now()
                WHERE workspace_id=:workspace AND id=:run AND status='reconciling'"""),
            {"workspace": identity.workspace_id, "run": run.id},
        )
        append_task_event(
            session,
            identity,
            task_id,
            run.id,
            "model_run_closed",
            {"task_id": str(task_id), "run_id": str(run.id), "operation_id": str(run.operation_id)},
        )


def remove_failed_task(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int,
) -> None:
    """Hide a terminal failed/cancelled task from the catalog; history stays intact.

    Only the owner may remove a task, and only after it reached a terminal
    failed or cancelled state. Runs, events, budgets and operations are never
    deleted, so audit and cost records survive the removal.
    """
    with workspace_session(engine, identity) as session:
        task = _guard_profile_owner(session, identity, task_id, expected_version=expected_version)
        if task is None or task.status not in {"failed", "cancelled"}:
            raise ResearchTaskError("task_not_removable")
        removed = session.execute(
            text("""UPDATE research_tasks SET removed_at=now(),updated_at=now(),version=version+1
                WHERE workspace_id=:workspace AND id=:task
                  AND status IN ('failed','cancelled') AND version=:version
                  AND removed_at IS NULL
                RETURNING version"""),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "version": expected_version,
            },
        ).one_or_none()
        if removed is None:
            raise ResearchTaskError("task_version_conflict")
        append_task_event(
            session, identity, task_id, None, "task_removed", {"task_id": str(task_id)}
        )


def resume_task(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    resume_key: str | None = None,
    expected_version: int | None = None,
) -> None:
    if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
        raise ResearchTaskError("invalid_task_version")
    with workspace_session(engine, identity) as session:
        recovery = session.execute(
            text(
                "SELECT t.current_run_id,t.owner_id,t.status,r.input_snapshot FROM research_tasks t "
                "JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id "
                "WHERE t.workspace_id=:w AND t.id=:t"
            ),
            {"w": identity.workspace_id, "t": task_id},
        ).one_or_none()
    if (
        recovery
        and (recovery.status == "retry_wait" or resume_key is not None)
        and recovery.input_snapshot.get("schema_version") == "profile-plan-v2"
    ):
        if recovery.owner_id != identity.actor_id:
            raise ResearchTaskError("task_not_found")
        if resume_key is None:
            raise ResearchTaskError("resume_key_required")
        from cr_core.research.model_resume import resume_model_publish

        if expected_version is not None:
            raise ResearchTaskError("model_recovery_required")
        resume_model_publish(engine, identity, task_id, recovery.current_run_id, resume_key)
        return
    with workspace_session(engine, identity) as session:
        current = _guard_profile_owner(
            session, identity, task_id, expected_version=expected_version
        )
        if expected_version is not None and current.status != "paused":
            raise ResearchTaskError("task_not_resumable")
        row = session.execute(
            text("""
            SELECT t.current_run_id,t.owner_id,r.input_snapshot,t.model_ledger_required task_model,
                r.model_ledger_required run_model,r.graph_version,r.generation,r.resume_no
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task
              AND t.status IN ('paused','waiting_user','retry_wait') FOR UPDATE OF t,r
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        ).one_or_none()
        if row is None:
            raise ResearchTaskError("task_not_resumable")
        if row.owner_id != identity.actor_id:
            # New deliveries are owner-bound by the database. Reject before
            # state writes rather than leaking an integrity error for legacy runs.
            raise ResearchTaskError("task_not_found")
        pending_answers = session.scalar(
            text("""SELECT EXISTS(SELECT 1 FROM task_user_questions
                WHERE workspace_id=:w AND run_id=:r AND submitted_at IS NULL)"""),
            {"w": identity.workspace_id, "r": row.current_run_id},
        )
        if pending_answers:
            raise ResearchTaskError("interaction_answers_required")
        if row.input_snapshot.get("schema_version") == "profile-plan-v2":
            # Read inside the current transaction: a nested session would need a
            # second pooled connection while this transaction holds row locks.
            operation = session.execute(
                text(
                    """
                    SELECT status FROM tool_operations
                    WHERE workspace_id=:workspace AND run_id=:run
                    """
                ),
                {"workspace": identity.workspace_id, "run": row.current_run_id},
            ).scalar_one_or_none()
            if operation in {"STARTED", "UNKNOWN"}:
                raise ResearchTaskError("model_result_unknown")
        if not resume_plan_ready(row.input_snapshot):
            raise ResearchTaskError("plan_not_confirmed")
        session.execute(
            text("""
            UPDATE research_runs SET status='queued',lease_owner=NULL,lease_until=NULL,
                finished_at=NULL,error_code=NULL
            WHERE workspace_id=:workspace AND id=:run AND status IN ('paused','waiting_user','retry_wait')
            """),
            {"workspace": identity.workspace_id, "run": row.current_run_id},
        )
        session.execute(
            text("""
            UPDATE research_tasks SET status='queued',pause_requested=false,cancel_requested=false,
                updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        )
        model_v2 = row.input_snapshot.get("schema_version") == "profile-plan-v2"
        event_id, delivery_no = append_research_delivery(
            session,
            identity,
            task_id,
            row.current_run_id,
            row.generation,
            resume_no=row.resume_no if model_v2 else 0,
        )
        resumed_payload = {"event_id": str(event_id), "delivery_no": delivery_no}
        append_task_event(
            session, identity, task_id, row.current_run_id, "resumed", resumed_payload
        )

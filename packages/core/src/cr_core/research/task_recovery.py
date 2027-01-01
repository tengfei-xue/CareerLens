"""Bounded sweeps and convergence after workers or deliveries are lost."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from cr_core.research.delivery import current_delivery_no
from cr_core.research.errors import ResearchTaskError, model_unknown_denied
from cr_core.research.events import append_task_event
from cr_core.research.task_control import close_unrecoverable_task
from cr_core.tenancy import WorkspaceContext, workspace_session

# A reconciling task whose model call ended UNKNOWN can never be resumed: the
# provider result is lost and the budget is already blocked. Without a sweep it
# stays in that state forever and the only exit is the manual close endpoint.
# The grace period only prevents closing a run that is still settling.
RECONCILING_AUTO_CLOSE_AFTER_SECONDS = 1800


def close_abandoned_reconciling_tasks(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    limit: int = 20,
    grace_seconds: int = RECONCILING_AUTO_CLOSE_AFTER_SECONDS,
) -> int:
    """Close reconciling tasks whose UNKNOWN model call can never be resumed.

    A reconciling run means the model call's outcome is unknown. When it also
    has no publication, no live lease and the grace period has elapsed, no
    later step can turn it into a report, so leaving it open only leaves the
    task list permanently stuck. The sweep reuses the same terminal transition
    as the manual close endpoint, so the audit event and run state stay
    identical no matter who ends the task.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_reconciling_scan_limit")
    if type(grace_seconds) is not int or grace_seconds < 0:
        raise ResearchTaskError("invalid_reconciling_grace")
    with workspace_session(engine, identity, read_only=True) as session:
        candidates = (
            session.execute(
                text(
                    """SELECT t.id task_id,t.version task_version
                    FROM research_tasks t
                    JOIN research_runs r
                      ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                    JOIN tool_operations o
                      ON o.workspace_id=r.workspace_id AND o.run_id=r.id
                    WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                      AND t.status='reconciling' AND r.status='reconciling'
                      AND o.status='UNKNOWN'
                      AND NOT t.pause_requested AND NOT t.cancel_requested
                      AND coalesce(r.started_at,r.created_at)
                          <= now() - (CAST(:grace AS integer) * interval '1 second')
                      AND NOT EXISTS (SELECT 1 FROM model_report_publications p
                          WHERE p.workspace_id=t.workspace_id AND p.task_id=t.id)
                    ORDER BY coalesce(r.started_at,r.created_at),t.id
                    LIMIT :limit"""
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "grace": grace_seconds,
                    "limit": limit,
                },
            )
            .mappings()
            .all()
        )
    closed = 0
    for candidate in candidates:
        try:
            close_unrecoverable_task(
                engine,
                identity,
                candidate["task_id"],
                expected_version=candidate["task_version"],
            )
        except ResearchTaskError:
            # The task moved between the scan and the write (resumed, closed by
            # the user, or superseded). Skipping keeps the sweep idempotent.
            continue
        closed += 1
    return closed


def close_orphaned_initial_outbox(
    engine: Engine, identity: WorkspaceContext, *, limit: int = 20
) -> int:
    """Retire initial run messages whose task and run are already terminal.

    A run can fail before its ``research.run`` message is ever claimed (for
    example, source publication fails while the task is still being created).
    ``claim_outbox`` only selects queued/running work, so that row would stay
    unpublished forever, keep the operations page reporting pending delivery,
    and make the retry guard see an outbox message that can never be sent.
    Retiring it records the terminal outcome without sending anything.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_outbox_scan_limit")
    with workspace_session(engine, identity) as session:
        retired = session.execute(
            text(
                """UPDATE research_outbox_events o SET
                       published_at=now(),claim_owner=NULL,claim_until=NULL
                   WHERE o.workspace_id=:workspace AND o.id IN (
                       SELECT candidate.id FROM research_outbox_events candidate
                       JOIN research_tasks t
                         ON t.workspace_id=candidate.workspace_id AND t.id=candidate.task_id
                       JOIN research_runs r
                         ON r.workspace_id=candidate.workspace_id AND r.id=candidate.run_id
                       WHERE candidate.workspace_id=:workspace AND t.owner_id=:actor
                         AND candidate.event_type='research.run'
                         AND candidate.delivery_no=0 AND candidate.resume_no=0
                         AND candidate.published_at IS NULL
                         AND (candidate.claim_until IS NULL OR candidate.claim_until<now())
                         AND t.status IN ('failed','cancelled')
                         AND r.status IN ('failed','cancelled')
                         AND NOT EXISTS (SELECT 1 FROM research_reports report
                             WHERE report.workspace_id=candidate.workspace_id
                               AND report.run_id=candidate.run_id)
                         AND NOT EXISTS (SELECT 1 FROM research_outbox_events newer
                             WHERE newer.workspace_id=candidate.workspace_id
                               AND newer.run_id=candidate.run_id
                               AND (newer.delivery_no>0 OR newer.resume_no>0))
                       ORDER BY candidate.created_at,candidate.id
                       LIMIT :limit FOR UPDATE SKIP LOCKED)
                   RETURNING o.id"""
            ),
            {"workspace": identity.workspace_id, "actor": identity.actor_id, "limit": limit},
        ).all()
        return len(retired)


def classify_abandoned_started_operations(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    limit: int = 20,
) -> int:
    """Classify STARTED sends left behind by an already terminal task.

    Older builds could commit a failed task before its STARTED operation was
    classified. No worker can finish that operation once the task is terminal,
    so the only truthful outcome is UNKNOWN: the hold stays, and no retry is
    offered. The sweep is bounded and owner-scoped.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_started_scan_limit")
    with workspace_session(engine, identity, read_only=True) as session:
        candidates = (
            session.execute(
                text("""
                SELECT o.id operation_id,a.owner attempt_owner,a.fencing_token attempt_fence
                FROM tool_operations o
                JOIN tool_attempts a ON a.workspace_id=o.workspace_id
                  AND a.operation_id=o.id AND a.attempt_no=1
                JOIN research_runs r ON r.workspace_id=o.workspace_id AND r.id=o.run_id
                JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                WHERE o.workspace_id=:workspace AND t.owner_id=:actor
                  AND o.status='STARTED'
                  AND r.status IN ('failed','cancelled','paused')
                  AND t.status IN ('failed','cancelled','paused')
                  AND a.network_deadline<=clock_timestamp()
                ORDER BY a.network_deadline,o.id LIMIT :limit
                """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "limit": limit,
                },
            )
            .mappings()
            .all()
        )
    classified = 0
    for candidate in candidates:
        try:
            with workspace_session(engine, identity) as session:
                session.execute(
                    text(
                        "SELECT cr_model_unknown_operation("
                        ":operation,:owner,:fence,'model_result_unknown')"
                    ),
                    {
                        "operation": candidate["operation_id"],
                        "owner": candidate["attempt_owner"],
                        "fence": candidate["attempt_fence"],
                    },
                )
        except DBAPIError as exc:
            # Another classifier settled this row after the scan. The terminal
            # outcome is already recorded, so skipping keeps the sweep idempotent.
            if model_unknown_denied(exc):
                continue
            raise
        classified += 1
    return classified


def fail_expired_run(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    *,
    expected_task_id: UUID | None = None,
    expected_generation: int | None = None,
    expected_resume_no: int | None = None,
    expected_delivery_no: int | None = None,
    expected_operation_id: UUID | None = None,
) -> bool:
    """Finalize an expired lease. Only a ledger-aware sweep can stop a finished operation."""
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("""
            SELECT t.id,t.cancel_requested,t.pause_requested,t.model_ledger_required task_model,
                r.model_ledger_required run_model,r.graph_version,r.input_snapshot,r.generation,r.resume_no,
                o.id operation_id,o.status operation_status,o.error_code operation_error,
                a.owner attempt_owner,a.fencing_token attempt_fence,a.network_deadline
            FROM research_runs r
            JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
            LEFT JOIN tool_operations o ON o.workspace_id=r.workspace_id AND o.run_id=r.id
            LEFT JOIN tool_attempts a ON a.workspace_id=o.workspace_id
                AND a.operation_id=o.id AND a.attempt_no=1
            WHERE r.workspace_id=:workspace AND r.id=:run AND t.current_run_id=r.id
              AND t.owner_id=:actor AND t.id=coalesce(CAST(:task AS uuid),t.id)
              AND r.status='running' AND r.lease_until<=now() FOR UPDATE OF t,r
            """),
            {
                "workspace": identity.workspace_id,
                "run": run_id,
                "actor": identity.actor_id,
                "task": expected_task_id,
            },
        ).one_or_none()
        if row is None:
            return False
        if (expected_generation is not None and row.generation != expected_generation) or (
            expected_resume_no is not None and row.resume_no != expected_resume_no
        ):
            return False
        if expected_delivery_no is not None:
            latest_delivery_no = current_delivery_no(session, identity, run_id)
            if latest_delivery_no != expected_delivery_no:
                return False
        if expected_operation_id is not None and row.operation_id != expected_operation_id:
            return False
        status = (
            "cancelled" if row.cancel_requested else "paused" if row.pause_requested else "failed"
        )
        if row.input_snapshot.get("schema_version") == "profile-plan-v2":
            if row.operation_status == "STARTED":
                if (
                    row.network_deadline is None
                    or row.network_deadline
                    > session.execute(text("SELECT clock_timestamp()")).scalar_one()
                ):
                    return False
                session.execute(
                    text(
                        """
                    SELECT cr_model_unknown_operation(:operation,:owner,:fence,'model_result_unknown')
                    """
                    ),
                    {
                        "operation": row.operation_id,
                        "owner": row.attempt_owner,
                        "fence": row.attempt_fence,
                    },
                )
                return True
            if row.operation_status == "UNKNOWN":
                # The restricted UNKNOWN writer already owns task/run convergence.
                return False
            if not row.cancel_requested and row.operation_status in {"SUCCEEDED", "FAILED"}:
                # An exhausted delivery alone cannot choose the fate of a model
                # result. The sweeper checked the current operation and publication.
                if not row.pause_requested and expected_operation_id is None:
                    return False
                if row.operation_status == "FAILED":
                    status = "failed"
                elif not row.pause_requested:
                    status = "retry_wait"
        code = {
            "cancelled": "task_cancelled",
            "paused": "task_paused",
            "retry_wait": "model_publish_interrupted",
            "failed": row.operation_error or "worker_lost",
        }[status]
        session.execute(
            text("""
            UPDATE research_runs SET status=:status,lease_owner=NULL,lease_until=NULL,
                finished_at=now(),error_code=:error
            WHERE workspace_id=:workspace AND id=:run AND status='running' AND lease_until<=now()
            """),
            {"workspace": identity.workspace_id, "run": run_id, "status": status, "error": code},
        )
        session.execute(
            text("""
            UPDATE research_tasks SET status=:status,updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run
            """),
            {"workspace": identity.workspace_id, "task": row.id, "run": run_id, "status": status},
        )
        if status == "retry_wait":
            append_task_event(
                session,
                identity,
                row.id,
                run_id,
                "model_publish_blocked",
                {"error_code": code, "operation_id": str(row.operation_id)},
            )
        else:
            append_task_event(session, identity, row.id, run_id, status, {"error_code": code})
    return True


def converge_expired_controlled_runs(
    engine: Engine, identity: WorkspaceContext, *, limit: int = 20
) -> int:
    """Recover expired controls and durable sends even if the broker lost the message.

    Exclude unfinished network requests before LIMIT. PREPARED operations with
    no permit remain the responsibility of the normal bounded delivery scan.
    """
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ResearchTaskError("invalid_control_scan_limit")
    with workspace_session(engine, identity, read_only=True) as session:
        candidates = session.execute(
            text(
                """
                SELECT t.id,t.current_run_id,o.id AS operation_id
                FROM research_tasks t
                JOIN research_runs r ON r.workspace_id=t.workspace_id
                    AND r.id=t.current_run_id
                LEFT JOIN tool_operations o ON o.workspace_id=r.workspace_id AND o.run_id=r.id
                    AND o.task_id=t.id AND o.operation_slot='report.generate.v1'
                LEFT JOIN tool_attempts a ON a.workspace_id=o.workspace_id
                    AND a.operation_id=o.id AND a.attempt_no=1
                WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                  AND t.status='running' AND r.status='running' AND r.lease_until<=now()
                  AND (o.status IS DISTINCT FROM 'STARTED' OR a.network_deadline<=now())
                  AND (t.pause_requested OR t.cancel_requested OR (
                      t.model_ledger_required AND r.model_ledger_required
                      AND r.graph_version='research-model-v2'
                      AND r.input_snapshot->>'schema_version'='profile-plan-v2'
                      AND r.input_snapshot->'plan'->>'status'='confirmed'
                      AND o.status IN ('STARTED','SUCCEEDED','FAILED')
                      AND NOT EXISTS (SELECT 1 FROM model_report_publications p
                          WHERE p.workspace_id=r.workspace_id AND p.run_id=r.id)
                  ))
                ORDER BY r.lease_until,t.id LIMIT :limit
                """
            ),
            {"workspace": identity.workspace_id, "actor": identity.actor_id, "limit": limit},
        ).all()
    settled = 0
    for task_id, run_id, operation_id in candidates:
        if fail_expired_run(
            engine,
            identity,
            run_id,
            expected_task_id=task_id,
            expected_operation_id=operation_id,
        ):
            settled += 1
    return settled

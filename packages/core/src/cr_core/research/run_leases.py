"""Claim, verify, renew and finish fenced runs under the workspace transaction."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from cr_core.research.delivery import current_delivery_no
from cr_core.research.errors import FencedRunError, ResearchTaskError, model_unknown_denied
from cr_core.research.events import append_task_event
from cr_core.research.planning import execution_plan
from cr_core.research.status import TERMINAL_STATUSES
from cr_core.tenancy import WorkspaceContext, workspace_session


@dataclass(frozen=True)
class RunLease:
    task_id: UUID
    run_id: UUID
    generation: int
    fencing_token: int
    goal: str
    input_snapshot: dict
    budget: dict
    owner: str


def _is_model_v2(row) -> bool:
    return (
        row.input_schema == "profile-plan-v2"
        or bool(getattr(row, "task_model", False))
        or bool(getattr(row, "run_model", False))
        or row.graph_version == "research-model-v2"
    )


def _supports_model_v2(row) -> bool:
    return (
        row.input_schema == "profile-plan-v2"
        and row.graph_version == "research-model-v2"
        and bool(row.task_model)
        and bool(row.run_model)
    )


def _workflow_flags(engine: Engine, identity: WorkspaceContext, lease: RunLease):
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.execute(
            text("""
            SELECT t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                r.graph_version,r.input_snapshot->>'schema_version' AS input_schema
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task AND r.id=:run
            """),
            {"workspace": identity.workspace_id, "task": lease.task_id, "run": lease.run_id},
        ).one_or_none()
    if row is None:
        raise FencedRunError()
    return row


def require_deterministic_run(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> None:
    """Reject unsupported/model-marked runs before constructing external clients."""
    row = _workflow_flags(engine, identity, lease)
    if _is_model_v2(row) or row.graph_version != "research-v1":
        raise ResearchTaskError("model_workflow_not_enabled")


def is_model_v2_run(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> bool:
    return _supports_model_v2(_workflow_flags(engine, identity, lease))


def _renew(session, identity: WorkspaceContext, lease: RunLease, seconds: int) -> None:
    # now() is the transaction start. Check wall time *after* taking the lock so
    # a worker blocked past expiry cannot resurrect its lease. Never shorten it.
    updated = session.execute(
        text("""
        WITH locked AS MATERIALIZED (
            SELECT workspace_id,id,lease_until FROM research_runs
            WHERE workspace_id=:workspace AND task_id=:task AND id=:run
              AND generation=:generation AND status='running'
              AND lease_owner=:owner AND fencing_token=:token
            FOR UPDATE
        )
        UPDATE research_runs r SET lease_until=GREATEST(
            r.lease_until, clock_timestamp()+make_interval(secs=>:seconds))
        FROM locked WHERE r.workspace_id=locked.workspace_id AND r.id=locked.id
          AND locked.lease_until>clock_timestamp()
        RETURNING r.id
    """),
        {
            "workspace": identity.workspace_id,
            "task": lease.task_id,
            "run": lease.run_id,
            "generation": lease.generation,
            "owner": lease.owner,
            "token": lease.fencing_token,
            "seconds": seconds,
        },
    ).scalar_one_or_none()
    if updated is None:
        raise FencedRunError()


def assert_run_continues(
    engine: Engine, identity: WorkspaceContext, lease: RunLease, started_at: float
) -> None:
    import time

    if time.monotonic() - started_at > lease.budget.get("timeout_seconds", 1200):
        raise ResearchTaskError("task_timeout")
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("""
            SELECT t.cancel_requested,t.pause_requested,
                t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                r.graph_version,r.input_snapshot->>'schema_version' AS input_schema
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task AND r.id=:run
            """),
            {"workspace": identity.workspace_id, "task": lease.task_id, "run": lease.run_id},
        ).one_or_none()
        if row is None:
            raise FencedRunError()
        if not _supports_model_v2(row) and (
            _is_model_v2(row) or row.graph_version != "research-v1"
        ):
            raise ResearchTaskError("model_workflow_not_enabled")
        seconds = (
            max(300, _model_lease_seconds(session, identity, lease.run_id))
            if row.run_model
            else 300
        )
        _renew(session, identity, lease, seconds)
    if row.cancel_requested:
        raise ResearchTaskError("task_cancelled")
    if row.pause_requested:
        raise ResearchTaskError("task_paused")


def _model_lease_seconds(session, identity: WorkspaceContext, run_id: UUID) -> int:
    """Run lease that always outlives the consented model network deadline.

    ``cr_model_start_operation`` refuses to start when the lease ends before
    ``total_timeout_ms + 5s``. Deriving the lease from the same consent keeps
    the two layers consistent instead of hard-coding a value that silently
    breaks every longer model call.
    """
    timeout_ms = session.scalar(
        text(
            """
            SELECT (config_json->>'total_timeout_ms')::integer
            FROM model_run_consents
            WHERE workspace_id=:workspace AND run_id=:run
            """
        ),
        {"workspace": identity.workspace_id, "run": run_id},
    )
    return max(240, (timeout_ms or 0) // 1000 + 60)


def claim_run(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    owner: str,
    *,
    expected_task_id: UUID | None = None,
    lease_seconds: int | None = None,
    expected_generation: int | None = None,
    expected_resume_no: int = 0,
    expected_delivery_no: int = 0,
) -> RunLease:
    if lease_seconds is not None and (type(lease_seconds) is not int or lease_seconds <= 0):
        raise ResearchTaskError("invalid_lease_seconds")
    if not owner or len(owner) > 128:
        raise ResearchTaskError("invalid_worker")
    if type(expected_resume_no) is not int or expected_resume_no < 0:
        raise FencedRunError()
    if type(expected_delivery_no) is not int or expected_delivery_no < 0:
        raise FencedRunError()
    with workspace_session(engine, identity) as session:
        if lease_seconds is None:
            lease_seconds = _model_lease_seconds(session, identity, run_id)
        task = session.execute(
            text("""
            SELECT t.cancel_requested,t.pause_requested,
                t.model_ledger_required task_model,r.model_ledger_required run_model,
                r.graph_version,r.input_snapshot,r.status run_status,r.resume_no,r.generation
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.current_run_id=:run
              AND t.owner_id=:actor AND t.id=coalesce(CAST(:task AS uuid),t.id)
            FOR UPDATE OF t,r
            """),
            {
                "workspace": identity.workspace_id,
                "run": run_id,
                "actor": identity.actor_id,
                "task": expected_task_id,
            },
        ).one_or_none()
        if (
            task is None
            or task.resume_no != expected_resume_no
            or (expected_generation is not None and task.generation != expected_generation)
            or task.run_status in TERMINAL_STATUSES
        ):
            raise FencedRunError(retryable=False)
        latest_delivery_no = current_delivery_no(session, identity, run_id)
        if latest_delivery_no != expected_delivery_no:
            raise FencedRunError(retryable=False)
        if task.input_snapshot.get("schema_version") == "profile-plan-v2":
            if task.input_snapshot.get("plan", {}).get("status") != "confirmed":
                raise ResearchTaskError("plan_not_confirmed")
        if task.cancel_requested or task.pause_requested:
            raise FencedRunError()
        if (
            task.input_snapshot.get("schema_version") == "profile-plan-v2"
            and task.run_status == "reconciling"
        ):
            # UNKNOWN/reconciling is the authoritative terminal outcome of a v2
            # operation whose result can no longer be established. Reopening it
            # would create a lease without any valid send path and mislead
            # schedulers/observers; resume_task already rejects this state.
            raise ResearchTaskError("model_result_unknown")
        row = (
            session.execute(
                text("""
            UPDATE research_runs r SET status='running',lease_owner=:owner,
                lease_until=clock_timestamp()+(CAST(:seconds AS integer) * interval '1 second'),fencing_token=r.fencing_token+1,
                started_at=coalesce(r.started_at,now())
            WHERE r.workspace_id=:workspace AND r.id=:run
              AND (CAST(:generation AS integer) IS NULL OR r.generation=CAST(:generation AS integer))
              AND r.resume_no=:resume_no
              AND (r.status IN ('queued','reconciling') OR (r.status='running' AND r.lease_until <= clock_timestamp()))
            RETURNING r.task_id,r.id,r.generation,r.fencing_token,r.input_snapshot,r.budget,
                      (SELECT goal FROM research_tasks WHERE workspace_id=r.workspace_id AND id=r.task_id) AS goal
            """),
                {
                    "workspace": identity.workspace_id,
                    "run": run_id,
                    "owner": owner,
                    "seconds": lease_seconds,
                    "generation": expected_generation,
                    "resume_no": expected_resume_no,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise FencedRunError()
        # v2 snapshots are validated above; execution_plan only understands the
        # legacy profile-plan-v1 schema and must not reject a confirmed v2 run.
        if row["input_snapshot"].get("schema_version") != "profile-plan-v2":
            try:
                execution_plan(row["input_snapshot"])
            except ValueError:
                raise ResearchTaskError("plan_not_confirmed") from None
        append_task_event(session, identity, row["task_id"], run_id, "running", {"owner": owner})
        session.execute(
            text("""
            UPDATE research_tasks SET status='running',updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run
            """),
            {"workspace": identity.workspace_id, "task": row["task_id"], "run": run_id},
        )
    return RunLease(
        row["task_id"],
        row["id"],
        row["generation"],
        row["fencing_token"],
        row["goal"],
        row["input_snapshot"],
        row["budget"],
        owner,
    )


def renew_lease(
    engine: Engine, identity: WorkspaceContext, lease: RunLease, *, lease_seconds: int = 240
) -> None:
    if type(lease_seconds) is not int or lease_seconds <= 0:
        raise ResearchTaskError("invalid_lease_seconds")
    with workspace_session(engine, identity) as session:
        _renew(session, identity, lease, lease_seconds)


def renew_model_lease(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> None:
    """Renew just before sending, so the lease covers the model deadline from now."""
    with workspace_session(engine, identity) as session:
        _renew(session, identity, lease, _model_lease_seconds(session, identity, lease.run_id))


def mark_run_finished(
    engine: Engine,
    identity: WorkspaceContext,
    lease: RunLease,
    status: str,
    error_code: str | None = None,
    failure_detail: dict[str, str] | None = None,
) -> str | None:
    if status not in {"succeeded", "partial", "failed", "cancelled", "waiting_user", "paused"}:
        raise ResearchTaskError("invalid_terminal_status")
    with workspace_session(engine, identity) as session:
        if status in {"failed", "cancelled", "paused"}:
            # A STARTED send has no authoritative outcome. Recording a terminal
            # task status first would leave the operation unreachable forever, so
            # converge it through the restricted UNKNOWN writer before finishing.
            started = session.execute(
                text("""
                SELECT o.id operation_id,a.owner attempt_owner,a.fencing_token attempt_fence,
                    a.network_deadline
                FROM tool_operations o
                JOIN tool_attempts a ON a.workspace_id=o.workspace_id
                    AND a.operation_id=o.id AND a.attempt_no=1
                WHERE o.workspace_id=:workspace AND o.run_id=:run AND o.status='STARTED'
                """),
                {"workspace": identity.workspace_id, "run": lease.run_id},
            ).one_or_none()
            if started is not None:
                if (
                    started.network_deadline is None
                    or started.network_deadline
                    > session.execute(text("SELECT clock_timestamp()")).scalar_one()
                ):
                    raise ResearchTaskError("model_operation_in_flight")
                try:
                    session.execute(
                        text(
                            "SELECT cr_model_unknown_operation("
                            ":operation,:owner,:fence,'model_result_unknown')"
                        ),
                        {
                            "operation": started.operation_id,
                            "owner": started.attempt_owner,
                            "fence": started.attempt_fence,
                        },
                    )
                except DBAPIError as exc:
                    # A concurrent classifier or worker settled the send after
                    # the read. Only an UNKNOWN result owns run/task convergence;
                    # any other terminal outcome lets this finish proceed.
                    if not model_unknown_denied(exc):
                        raise
                    session.rollback()
                    settled = session.execute(
                        text(
                            "SELECT status FROM tool_operations "
                            "WHERE workspace_id=:workspace AND id=:operation"
                        ),
                        {
                            "workspace": identity.workspace_id,
                            "operation": started.operation_id,
                        },
                    ).scalar_one_or_none()
                    if settled != "UNKNOWN":
                        session.rollback()
                    else:
                        return "model_result_unknown"
                else:
                    return "model_result_unknown"
        task_flags = session.execute(
            text("""
            SELECT t.cancel_requested,t.pause_requested,t.current_run_id
            FROM research_tasks t JOIN research_runs r ON r.workspace_id=t.workspace_id
              AND r.task_id=t.id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task FOR UPDATE OF t,r
            """),
            {"workspace": identity.workspace_id, "task": lease.task_id},
        ).one_or_none()
        if task_flags is None or task_flags.current_run_id != lease.run_id:
            raise FencedRunError()
        if task_flags.cancel_requested:
            status, error_code = "cancelled", "task_cancelled"
        elif task_flags.pause_requested and status not in {"cancelled", "failed"}:
            status, error_code = "paused", "task_paused"
        count = session.execute(
            text("""
            UPDATE research_runs SET status=:status,lease_owner=NULL,lease_until=NULL,
                finished_at=now(),error_code=:error
            WHERE workspace_id=:workspace AND id=:run AND status='running'
              AND generation=:generation AND lease_owner=:owner AND fencing_token=:token
              AND lease_until>clock_timestamp()
            """),
            {
                "workspace": identity.workspace_id,
                "run": lease.run_id,
                "status": status,
                "error": error_code,
                "generation": lease.generation,
                "owner": lease.owner,
                "token": lease.fencing_token,
            },
        ).rowcount
        if count != 1:
            raise FencedRunError()
        session.execute(
            text("""
            UPDATE research_tasks SET status=:status,updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run
            """),
            {
                "workspace": identity.workspace_id,
                "task": lease.task_id,
                "run": lease.run_id,
                "status": status,
            },
        )
        append_task_event(
            session,
            identity,
            lease.task_id,
            lease.run_id,
            status,
            {"error_code": error_code, **(failure_detail or {})},
        )
    # Return the outcome chosen under the same task lock as the committed state.
    return error_code

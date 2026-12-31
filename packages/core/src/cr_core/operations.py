"""Workspace administrator projections; never return personal task/source content.

The caller supplies the server-bound identity. This module checks current database
membership on every call; it is not HTTP authentication or a global system role.
"""

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from cr_core.database import BASELINE_REVISION
from cr_core.tenancy import WorkspaceContext, workspace_session


def _role(session: Session, identity: WorkspaceContext) -> str:
    role = session.scalar(
        text("""
        SELECT role FROM memberships
        WHERE workspace_id=:workspace AND user_id=:actor AND status='active'
        """),
        {"workspace": identity.workspace_id, "actor": identity.actor_id},
    )
    if role not in {"owner", "admin", "member"}:
        raise PermissionError("No active membership")
    return role


def get_operations_access(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        role = _role(session, identity)
        workspace_name = session.scalar(
            text("SELECT name FROM workspaces WHERE id=:workspace AND status='active'"),
            {"workspace": identity.workspace_id},
        )
        if workspace_name is None:
            raise PermissionError("Workspace is unavailable")
        return {
            "allowed": role in {"owner", "admin"},
            "scope": "current_workspace",
            "workspace_name": workspace_name,
            "role": role,
        }


def get_operations_snapshot(engine: Engine, identity: WorkspaceContext) -> dict:
    """Bounded read-only counts across owners in the authorized workspace.

    Outbox counts describe durable database delivery records, not Redis queue
    depth. Leases describe current runs, not the fleet's worker heartbeat.
    """
    with workspace_session(engine, identity, read_only=True) as session:
        if _role(session, identity) not in {"owner", "admin"}:
            raise PermissionError("Workspace administrator required")
        session.execute(text("SET LOCAL statement_timeout='2000ms'"))
        checked_at = session.scalar(text("SELECT transaction_timestamp()"))
        params = {"workspace": identity.workspace_id, "checked_at": checked_at}
        task_counts = {
            row.status: row.count
            for row in session.execute(
                text("""
                SELECT status, count(*) FROM research_tasks
                WHERE workspace_id=:workspace GROUP BY status
                """),
                params,
            )
        }
        runs = dict(
            session.execute(
                text("""
                SELECT
                  count(*) FILTER (WHERE t.current_run_id=r.id AND r.status='running'
                    AND r.lease_until>:checked_at) AS active_leases,
                  count(*) FILTER (WHERE t.current_run_id=r.id AND r.status='running'
                    AND r.lease_until<=:checked_at) AS expired_leases,
                  count(*) FILTER (WHERE r.status='failed'
                    AND COALESCE(r.finished_at,r.created_at)>=:checked_at-interval '24 hours')
                    AS failed_24h,
                  count(*) FILTER (WHERE t.current_run_id=r.id AND r.status='reconciling')
                    AS reconciling,
                  count(*) FILTER (WHERE t.current_run_id=r.id AND r.status='retry_wait')
                    AS retry_wait
                FROM research_runs r JOIN research_tasks t
                  ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                WHERE r.workspace_id=:workspace
                """),
                params,
            )
            .mappings()
            .one()
        )
        outbox = dict(
            session.execute(
                text("""
                SELECT count(*) AS pending,
                  count(*) FILTER (WHERE claim_until>:checked_at) AS claimed,
                  count(*) FILTER (WHERE claim_until<=:checked_at) AS expired_claims,
                  count(*) FILTER (WHERE claim_until IS NULL AND next_attempt_at>:checked_at)
                    AS retry_wait,
                  count(*) FILTER (WHERE claim_until IS NULL AND next_attempt_at<=:checked_at)
                    AS ready,
                  min(created_at) AS oldest_pending_at
                FROM research_outbox_events
                WHERE workspace_id=:workspace AND published_at IS NULL
                """),
                params,
            )
            .mappings()
            .one()
        )
        outbox["oldest_pending_wait_seconds"] = max(
            0.0,
            float(
                session.scalar(
                    text("""
                    SELECT coalesce(
                      extract(epoch FROM (:checked_at-min(created_at)))::double precision, 0
                    )
                    FROM research_outbox_events
                    WHERE workspace_id=:workspace AND published_at IS NULL
                    """),
                    params,
                )
                or 0
            ),
        )
        queues = {}
        for row in session.execute(
            text("""
            SELECT event_type, count(*) AS pending,
              coalesce(max(greatest(
                0, extract(epoch FROM (:checked_at-created_at))
              )::double precision), 0) AS oldest_wait_seconds
            FROM research_outbox_events
            WHERE workspace_id=:workspace AND published_at IS NULL
            GROUP BY event_type
            """),
            params,
        ).mappings():
            queues[f"research:{row['event_type']}"] = {
                "pending": row["pending"],
                "oldest_wait_seconds": row["oldest_wait_seconds"],
            }
        queues["job_discovery"] = dict(
            session.execute(
                text("""
                SELECT count(*) FILTER (WHERE status='queued') AS pending,
                  coalesce(max(greatest(
                    0, extract(epoch FROM (:checked_at-created_at))
                  )::double precision) FILTER (WHERE status='queued'), 0)
                    AS oldest_wait_seconds
                FROM job_discovery_runs
                WHERE workspace_id=:workspace
                """),
                params,
            )
            .mappings()
            .one()
        )
        queues["learning_refresh"] = dict(
            session.execute(
                text("""
                SELECT count(*) FILTER (WHERE next_due_at<=:checked_at) AS pending,
                  coalesce(max(greatest(
                    0, extract(epoch FROM (:checked_at-next_due_at))
                  )::double precision) FILTER (WHERE next_due_at<=:checked_at), 0)
                    AS oldest_wait_seconds
                FROM learning_refreshes
                WHERE workspace_id=:workspace
                """),
                params,
            )
            .mappings()
            .one()
        )
        controls = dict(
            session.execute(
                text("""
                SELECT
                  count(*) FILTER (WHERE t.cancel_requested) AS cancel_pending,
                  count(*) FILTER (WHERE t.pause_requested) AS pause_pending,
                  coalesce(max(greatest(
                    0, extract(epoch FROM (:checked_at-control.requested_at))
                  )::double precision) FILTER (WHERE t.cancel_requested), 0)
                    AS cancel_oldest_wait_seconds,
                  coalesce(max(greatest(
                    0, extract(epoch FROM (:checked_at-control.requested_at))
                  )::double precision) FILTER (WHERE t.pause_requested), 0)
                    AS pause_oldest_wait_seconds
                FROM research_tasks t
                CROSS JOIN LATERAL (
                  SELECT coalesce(
                    (SELECT max(e.created_at) FROM research_task_events e
                     WHERE e.workspace_id=t.workspace_id AND e.task_id=t.id
                       AND e.event_type=CASE WHEN t.cancel_requested
                         THEN 'cancel_requested' ELSE 'pause_requested' END),
                    t.updated_at
                  ) AS requested_at
                ) control
                WHERE t.workspace_id=:workspace
                  AND (t.cancel_requested OR t.pause_requested)
                """),
                params,
            )
            .mappings()
            .one()
        )
        reconciling = dict(
            session.execute(
                text("""
                SELECT count(*) AS count,
                  coalesce(max(greatest(
                    0, extract(epoch FROM (:checked_at-coalesce(r.started_at,r.created_at)))
                  )::double precision), 0) AS oldest_age_seconds
                FROM research_runs r JOIN research_tasks t
                  ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                WHERE r.workspace_id=:workspace
                  AND t.current_run_id=r.id AND r.status='reconciling'
                """),
                params,
            )
            .mappings()
            .one()
        )
        model_calls = dict(
            session.execute(
                text("""
                SELECT count(*) FILTER (WHERE status='SUCCEEDED') AS succeeded,
                  count(*) FILTER (WHERE status='FAILED') AS failed,
                  count(*) FILTER (WHERE status='UNKNOWN') AS unknown,
                  count(*) FILTER (WHERE status='STARTED') AS in_flight,
                  coalesce((avg(extract(epoch FROM (ended_at-started_at)))
                    FILTER (WHERE ended_at IS NOT NULL))::double precision, 0) AS average_seconds,
                  coalesce((max(extract(epoch FROM (ended_at-started_at)))
                    FILTER (WHERE ended_at IS NOT NULL))::double precision, 0) AS max_seconds
                FROM tool_attempts
                WHERE workspace_id=:workspace
                  AND started_at>=:checked_at-interval '24 hours'
                """),
                params,
            )
            .mappings()
            .one()
        )
        completed_calls = int(model_calls["succeeded"]) + int(model_calls["failed"])
        model_calls["success_rate"] = (
            round(int(model_calls["succeeded"]) / completed_calls, 6) if completed_calls else None
        )
        reports = dict(
            session.execute(
                text("""
                WITH recent_runs AS (
                  SELECT id FROM research_runs
                  WHERE workspace_id=:workspace
                    AND finished_at>=:checked_at-interval '24 hours'
                    AND status IN ('succeeded','partial')
                )
                SELECT
                  (SELECT count(*) FROM recent_runs) AS eligible,
                  (SELECT count(DISTINCT r.run_id) FROM research_reports r
                   JOIN recent_runs c ON c.id=r.run_id
                   WHERE r.workspace_id=:workspace) AS generated
                """),
                params,
            )
            .mappings()
            .one()
        )
        eligible_reports = int(reports["eligible"])
        reports["generation_rate"] = (
            round(int(reports["generated"]) / eligible_reports, 6) if eligible_reports else None
        )
        current_revision = session.scalar(text("SELECT version_num FROM alembic_version"))
        migration = {
            "current": current_revision,
            "expected": BASELINE_REVISION,
            "consistent": current_revision == BASELINE_REVISION,
        }
        ingestion = dict(
            session.execute(
                text("""
                SELECT
                  (SELECT count(*) FROM sources WHERE workspace_id=:workspace) AS sources,
                  count(*) AS versions,
                  count(*) FILTER (WHERE index_status='indexing') AS indexing,
                  count(*) FILTER (WHERE index_status='failed') AS failed
                FROM source_versions WHERE workspace_id=:workspace
                """),
                params,
            )
            .mappings()
            .one()
        )
        return {
            "schema_version": "cr-operations-v1",
            "scope": "current_workspace",
            "checked_at": checked_at,
            "window_hours": 24,
            "tasks": {"total": sum(task_counts.values()), "counts": task_counts},
            "runs": runs,
            "outbox": outbox,
            "queues": queues,
            "controls": controls,
            "reconciling": reconciling,
            "model_calls": model_calls,
            "reports": reports,
            "migration": migration,
            "ingestion": ingestion,
        }

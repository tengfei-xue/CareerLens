"""Workspace administrator projections; never return personal task/source content.

The caller supplies the server-bound identity. This module checks current database
membership on every call; it is not HTTP authentication or a global system role.
"""

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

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
            "ingestion": ingestion,
        }

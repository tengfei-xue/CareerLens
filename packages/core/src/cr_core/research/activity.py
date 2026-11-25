"""Owner-bound, payload-free projection of durable task lifecycle events."""

from uuid import UUID

from sqlalchemy import Engine, bindparam, text

from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import WorkspaceContext, workspace_session

# Only lifecycle facts. Unknown/new event kinds require explicit product review.
ACTIVITY_TYPES = (
    "queued",
    "running",
    "resumed",
    "retry_scheduled",
    "paused",
    "failed",
    "cancelled",
    "succeeded",
    "partial",
    "cancel_requested",
    "pause_requested",
    "plan_pending_confirmation",
    "plan_confirmed",
    "plan_rejected",
    "questions_pending",
    "answers_submitted",
    "model_publish_blocked",
    "model_publish_resumed",
)
MAX_SEQUENCE = 9223372036854775807


def list_task_activity(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    limit: int = 30,
    before: int | None = None,
) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_activity_query")
    if before is not None and (type(before) is not int or not 1 <= before <= MAX_SEQUENCE):
        raise ResearchTaskError("invalid_activity_query")
    params = {
        "workspace": identity.workspace_id,
        "actor": identity.actor_id,
        "task": task_id,
        "limit": limit + 1,
        "types": ACTIVITY_TYPES,
    }
    boundary = "AND e.seq < :before" if before is not None else ""
    if before is not None:
        params["before"] = before
    with workspace_session(engine, identity, read_only=True) as session:
        task = session.execute(
            text("""SELECT current_run_id FROM research_tasks
                WHERE workspace_id=:workspace AND id=:task AND owner_id=:actor"""),
            {key: params[key] for key in ("workspace", "task", "actor")},
        ).one_or_none()
        if task is None:
            raise ResearchTaskError("task_not_found")
        # Never SELECT payload: plan events contain entire personal input snapshots.
        rows = (
            session.execute(
                text(f"""SELECT e.seq,e.run_id,e.event_type,e.created_at
                    FROM research_task_events e JOIN research_tasks t
                      ON t.workspace_id=e.workspace_id AND t.id=e.task_id
                    WHERE e.workspace_id=:workspace AND e.task_id=:task
                      AND t.owner_id=:actor AND e.event_type IN :types {boundary}
                    ORDER BY e.seq DESC LIMIT :limit""").bindparams(
                    bindparam("types", expanding=True)
                ),
                params,
            )
            .mappings()
            .all()
        )
    return {
        "task_id": task_id,
        "current_run_id": task.current_run_id,
        "items": [dict(row) for row in rows[:limit]],
        "next_before": rows[limit - 1].seq if len(rows) > limit else None,
    }

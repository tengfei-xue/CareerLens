"""Schema-version dispatch for the shared owner-bound plan read route."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.research.model_plans import get_model_plan
from cr_core.research.plans import get_plan
from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import WorkspaceContext, workspace_session

_READERS = {
    "profile-plan-v1": get_plan,
    "profile-plan-v2": get_model_plan,
}


def get_research_plan(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> dict:
    """Read the current run's plan with the reader for its stored schema version."""
    with workspace_session(engine, identity, read_only=True) as session:
        schema_version = session.scalar(
            text("""
            SELECT r.input_snapshot->>'schema_version'
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task AND t.owner_id=:actor
            """),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "actor": identity.actor_id,
            },
        )
    reader = _READERS.get(schema_version)
    if reader is None:
        raise ResearchTaskError("plan_not_found")
    return reader(engine, identity, task_id)

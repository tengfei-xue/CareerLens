"""Schema-version dispatch for the shared owner-bound plan write routes."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.research.model_plans import ModelPlanError, decide_model_plan, revise_model_plan
from cr_core.research.plans import decide_plan, revise_plan
from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import WorkspaceContext, workspace_session


def _schema_version(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> Any:
    with workspace_session(engine, identity, read_only=True) as session:
        return session.scalar(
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


def _policy(loader: Callable[[], Any]) -> Any:
    policy = loader()
    if policy is None:
        raise ModelPlanError("preparation_model_unavailable")
    return policy


def revise_research_plan(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    revision: int,
    content: Any,
    load_policy: Callable[[], Any],
) -> dict:
    """Revise the current run's plan with the writer for its stored schema version."""
    schema_version = _schema_version(engine, identity, task_id)
    if schema_version == "profile-plan-v1":
        return revise_plan(engine, identity, task_id, revision, content)
    if schema_version == "profile-plan-v2":
        policy = _policy(load_policy)
        return revise_model_plan(
            engine,
            identity,
            task_id,
            revision,
            content,
            policy.account_id,
            policy.config,
            policy.quota,
        )
    raise ResearchTaskError("plan_not_found")


def decide_research_plan(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    revision: int,
    digest: str,
    decision: str,
    load_policy: Callable[[], Any] | None,
) -> dict:
    """Decide the current run's plan with the writer for its stored schema version."""
    schema_version = _schema_version(engine, identity, task_id)
    if decision not in {"confirmed", "rejected"}:
        raise ResearchTaskError("invalid_plan_decision")
    if schema_version == "profile-plan-v1":
        return decide_plan(engine, identity, task_id, revision, digest, decision)
    if schema_version == "profile-plan-v2":
        policy = _policy(load_policy) if decision == "confirmed" else None
        return decide_model_plan(
            engine,
            identity,
            task_id,
            revision,
            digest,
            decision,
            policy.config if policy is not None else None,
        )
    raise ResearchTaskError("plan_not_found")

"""Owner-bound, read-only model outcome projection and ledger inspection."""

from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.database import database_health
from cr_core.research.tasks import ResearchTaskError, RunLease
from cr_core.tenancy import WorkspaceContext, workspace_session


def existing_unknown_operation(
    engine: Engine, identity: WorkspaceContext, lease: RunLease
) -> UUID | None:
    """Read only IDs; UNKNOWN is viewable without reviving a released lease.

    Reconciling run/task status is what the UNKNOWN commit writes when it is the
    first commit, so together with the operation status it identifies the
    authoritative outcome. A control request recorded afterwards is deliberately
    not part of the predicate: it may only record itself and must not hide the
    committed result.

    The same normal transaction writes both facts, so an UNKNOWN operation under
    a task or run that is not reconciling is never a state this projection may
    explain away. Every such state raises ``model_ledger_inconsistent``,
    including when a control flag is recorded: a recorded control is not a
    known-legitimate UNKNOWN path, and no caller may fall through to a
    checkpoint or a finish on a run whose outcome is unknown.
    """
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text("""
                SELECT o.id AS operation_id,t.status AS task_status,r.status AS run_status,
                  EXISTS (SELECT 1 FROM model_report_publications p
                    WHERE p.workspace_id=r.workspace_id AND p.run_id=r.id) AS published
                FROM research_tasks t
                JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.task_id=t.id
                  AND r.id=t.current_run_id
                JOIN tool_operations o ON o.workspace_id=r.workspace_id
                  AND o.task_id=t.id AND o.run_id=r.id
                WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                  AND t.id=:task AND r.id=:run
                  AND t.model_ledger_required AND r.model_ledger_required
                  AND r.graph_version='research-model-v2'
                  AND r.input_snapshot->>'schema_version'='profile-plan-v2'
                  AND o.operation_slot='report.generate.v1' AND o.status='UNKNOWN'
            """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "task": lease.task_id,
                    "run": lease.run_id,
                },
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    if row["task_status"] != "reconciling" or row["run_status"] != "reconciling":
        raise ResearchTaskError("model_ledger_inconsistent")
    if row["published"]:
        return None
    return row["operation_id"]


def inspect_model_run(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> dict:
    """View one current operation, never account totals, content or reconciliation actions."""
    database_health(engine)
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text("""
                SELECT t.id AS task_id,t.status AS task_status,r.id AS run_id,
                  r.status AS run_status,o.id AS operation_id,o.status AS operation_status,
                  a.attempt_no,a.status AS attempt_status,u.cost_status,
                  u.held_cost_micro,u.settled_cost_micro
                FROM research_tasks t
                JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.task_id=t.id
                  AND r.id=t.current_run_id
                LEFT JOIN tool_operations o ON o.workspace_id=r.workspace_id
                  AND o.task_id=t.id AND o.run_id=r.id AND o.operation_slot='report.generate.v1'
                LEFT JOIN tool_attempts a ON a.workspace_id=o.workspace_id
                  AND a.operation_id=o.id AND a.run_id=r.id AND a.attempt_no=1
                LEFT JOIN usage_ledger u ON u.workspace_id=o.workspace_id AND u.operation_id=o.id
                WHERE t.workspace_id=:workspace AND t.id=:task AND t.owner_id=:actor
                  AND t.model_ledger_required AND r.model_ledger_required
                  AND r.graph_version='research-model-v2'
                  AND r.input_snapshot->>'schema_version'='profile-plan-v2'
            """),
                {"workspace": identity.workspace_id, "actor": identity.actor_id, "task": task_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise ResearchTaskError("task_not_found")
    if row["operation_id"] is None:
        raise ResearchTaskError("model_operation_not_found")
    if row["attempt_no"] is None or row["cost_status"] is None:
        raise ResearchTaskError("model_inspection_unavailable")
    result = dict(row)
    result["billing_note"] = (
        "费用已按核对记录结算。"
        if row["cost_status"] == "RECONCILED"
        else (
            "费用未知，预留保持，未结算；已结算金额为 0 不代表免费。"
            if row["cost_status"] == "UNKNOWN"
            else "费用未结算，预留保持；已结算金额为 0 不代表免费。"
        )
    )
    if row["operation_status"] == "UNKNOWN":
        result["outcome_note"] = "结果不确定，需人工核对；不会自动再次生成。"
    return result

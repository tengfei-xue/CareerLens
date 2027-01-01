"""Owner-scoped deletion impact checks and atomic erasure."""

from hashlib import sha256
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from cr_core.tenancy import WorkspaceContext, require_application_role, workspace_session


class PersonalDeletionError(ValueError):
    pass


def personal_deletion_scope_binding(identity: WorkspaceContext) -> str:
    """Scope fingerprint only: never a replacement for server authentication."""
    return sha256(
        f"cr-personal-deletion-v1:{identity.workspace_id}:{identity.actor_id}".encode("ascii")
    ).hexdigest()


def erase_personal_data(engine, identity: WorkspaceContext, request_id: UUID) -> dict:
    """Dedicated transaction: exclusive erasure fence precedes all content reads.

    Do not call through workspace_session: its initial shared lock would require
    a lock upgrade and could deadlock concurrent erasers. The SQL entrypoint
    verifies active membership, blockers and ownership before any deletion.
    """
    if not isinstance(identity, WorkspaceContext) or not isinstance(request_id, UUID):
        raise ValueError("Explicit validated identity and request UUID are required")
    try:
        with engine.begin() as connection:
            require_application_role(connection)
            connection.exec_driver_sql("SET LOCAL statement_timeout='12000ms'")
            connection.execute(
                text(
                    "SELECT set_config('cr.workspace_id',:workspace,true),"
                    "set_config('cr.actor_id',:actor,true)"
                ),
                {"workspace": str(identity.workspace_id), "actor": str(identity.actor_id)},
            )
            receipt = connection.scalar(
                text("SELECT public.cr_erase_personal_data(:request)"), {"request": request_id}
            )
        return receipt
    except DBAPIError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        blocker = getattr(getattr(exc.orig, "diag", None), "message_primary", "")
        if state == "P0409" and blocker in {
            "tasks_must_stop",
            "model_request_in_flight",
            "model_usage_requires_reconciliation",
            "linked_sources_require_ownership_review",
            "background_work_must_finish",
            "linked_records_require_ownership_review",
        }:
            raise PersonalDeletionError(blocker) from None
        if state == "42501":
            raise PermissionError("No active membership in workspace") from None
        code = (
            "personal_deletion_busy"
            if state in {"55P03", "57014", "40001", "40P01"}
            else "personal_deletion_unavailable"
        )
        raise PersonalDeletionError(code) from None


_OWNED = "workspace_id=:workspace AND owner_id=:actor"
_TASKS = f"SELECT id FROM research_tasks WHERE {_OWNED}"
_RUNS = f"SELECT id FROM research_runs WHERE workspace_id=:workspace AND task_id IN ({_TASKS})"
_OPERATIONS = (
    f"SELECT id FROM tool_operations WHERE workspace_id=:workspace AND task_id IN ({_TASKS})"
)
# Fixed SQL identifiers, never supplied by the caller. Include historical versions
# and removed records: deleting only the visible/current rows would leave copies.
_COUNTS = {
    "profile_versions": f"SELECT count(*) FROM profile_versions WHERE {_OWNED}",
    "role_versions": f"SELECT count(*) FROM role_versions WHERE {_OWNED}",
    "role_progress": f"SELECT count(*) FROM role_progress WHERE {_OWNED}",
    "interview_reviews": f"SELECT count(*) FROM interview_reviews WHERE {_OWNED}",
    "role_requirement_decisions": f"SELECT count(*) FROM role_requirement_decisions WHERE {_OWNED}",
    "learning_results": f"SELECT count(*) FROM learning_results WHERE {_OWNED}",
    "preparation_drafts": f"SELECT count(*) FROM interview_preparation_plans WHERE {_OWNED}",
    "saved_resources": f"SELECT count(*) FROM saved_resources WHERE {_OWNED}",
    "saved_resource_file_blobs": (
        f"SELECT count(*) FROM saved_resources WHERE {_OWNED} AND file_bytes IS NOT NULL"
    ),
    "job_postings": f"SELECT count(*) FROM job_postings WHERE {_OWNED}",
    "job_discovery_runs": f"SELECT count(*) FROM job_discovery_runs WHERE {_OWNED}",
    "active_job_discovery_runs": f"SELECT count(*) FROM job_discovery_runs WHERE {_OWNED} AND status IN ('queued','running')",
    "preferences": f"SELECT count(*) FROM user_preferences WHERE {_OWNED}",
    "model_credentials": f"SELECT count(*) FROM user_model_credentials WHERE {_OWNED}",
    "model_provider_settings": f"SELECT count(*) FROM user_model_provider_settings WHERE {_OWNED}",
    "account_settings": f"SELECT count(*) FROM user_account_settings WHERE {_OWNED}",
    "preparation_schedules": f"SELECT count(*) FROM preparation_schedules WHERE {_OWNED}",
    "tasks": f"SELECT count(*) FROM research_tasks WHERE {_OWNED}",
    "task_answers": f"SELECT count(*) FROM task_user_questions WHERE {_OWNED}",
    "runs": f"SELECT count(*) FROM research_runs WHERE workspace_id=:workspace AND task_id IN ({_TASKS})",
    "reports": f"SELECT count(*) FROM research_reports WHERE workspace_id=:workspace AND task_id IN ({_TASKS})",
    "task_events": f"SELECT count(*) FROM research_task_events WHERE workspace_id=:workspace AND task_id IN ({_TASKS})",
    "checkpoints": f"SELECT count(*) FROM checkpoints WHERE workspace_id=:workspace AND thread_id IN (SELECT id::text FROM research_runs WHERE workspace_id=:workspace AND id IN ({_RUNS}))",
    "model_runs": f"SELECT count(*) FROM model_run_budgets WHERE workspace_id=:workspace AND task_id IN ({_TASKS})",
    "active_tasks": f"SELECT count(*) FROM research_tasks WHERE {_OWNED} AND status NOT IN ('succeeded','partial','failed','cancelled')",
    "active_model_requests": f"SELECT count(*) FROM tool_attempts WHERE workspace_id=:workspace AND run_id IN ({_RUNS}) AND status='STARTED'",
    "unresolved_model_usage": f"SELECT count(*) FROM usage_ledger WHERE workspace_id=:workspace AND (cost_status<>'RECONCILED' OR held_cost_micro<>0) AND operation_id IN ({_OPERATIONS})",
    "linked_source_versions": f"SELECT count(DISTINCT source_version_id) FROM profile_versions WHERE {_OWNED} AND source_version_id IS NOT NULL",
    "live_run_leases": f"SELECT count(*) FROM research_runs WHERE workspace_id=:workspace AND id IN ({_RUNS}) AND lease_until>transaction_timestamp()",
    "live_outbox_claims": f"SELECT count(*) FROM research_outbox_events WHERE workspace_id=:workspace AND task_id IN ({_TASKS}) AND claim_until>transaction_timestamp()",
    "model_budget_accounts": "SELECT count(*) FROM model_budget_accounts WHERE workspace_id=:workspace AND owner_actor_id=:actor",
    "model_run_evidence_seal_items": f"SELECT count(*) FROM model_run_evidence_seal_items WHERE workspace_id=:workspace AND seal_id IN (SELECT id FROM model_run_evidence_seals WHERE workspace_id=:workspace AND task_id IN ({_TASKS}))",
    "claims": f"SELECT count(*) FROM research_claims WHERE workspace_id=:workspace AND report_id IN (SELECT id FROM research_reports WHERE workspace_id=:workspace AND task_id IN ({_TASKS}))",
    "citations": f"SELECT count(*) FROM research_citations WHERE workspace_id=:workspace AND report_id IN (SELECT id FROM research_reports WHERE workspace_id=:workspace AND task_id IN ({_TASKS}))",
}
for _table in (
    "research_outbox_events",
    "tool_operations",
    "model_run_consents",
    "model_run_evidence_seals",
    "model_report_publications",
):
    _COUNTS[_table] = (
        f"SELECT count(*) FROM {_table} WHERE workspace_id=:workspace AND task_id IN ({_TASKS})"
    )
for _table in ("checkpoint_blobs", "checkpoint_writes"):
    _COUNTS[_table] = (
        f"SELECT count(*) FROM {_table} WHERE workspace_id=:workspace AND thread_id IN "
        f"(SELECT id::text FROM research_runs WHERE workspace_id=:workspace AND id IN ({_RUNS}))"
    )
for _table in ("tool_operation_evidence", "tool_attempts", "approvals", "usage_ledger"):
    _COUNTS[_table] = (
        f"SELECT count(*) FROM {_table} WHERE workspace_id=:workspace AND operation_id IN ({_OPERATIONS})"
    )


def preview_personal_deletion(engine, identity: WorkspaceContext) -> dict:
    """One read-only snapshot; no raw content, identifiers, locks or deletion claim.

    This is an impact inventory, not a delete authorization. Any future erasure
    must recheck ownership and blockers in its own transaction. Shared source
    files cannot be attributed to an actor by the current source schema.
    """
    params = {"workspace": identity.workspace_id, "actor": identity.actor_id}
    try:
        with workspace_session(
            engine.execution_options(isolation_level="REPEATABLE READ"), identity, read_only=True
        ) as session:
            session.execute(text("SET LOCAL statement_timeout='3000ms'"))
            snapshot_at = session.scalar(text("SELECT transaction_timestamp()"))
            counts = {key: session.scalar(text(query), params) for key, query in _COUNTS.items()}
            memory_installed = (
                session.scalar(text("SELECT to_regclass('cr_memory.facts')")) is not None
            )
            counts["memories"] = (
                session.scalar(text(f"SELECT count(*) FROM cr_memory.facts WHERE {_OWNED}"), params)
                if memory_installed
                else 0
            )
        blockers = []
        if counts["active_tasks"]:
            blockers.append("tasks_must_stop")
        if counts["active_model_requests"]:
            blockers.append("model_request_in_flight")
        if counts["unresolved_model_usage"]:
            blockers.append("model_usage_requires_reconciliation")
        if counts["linked_source_versions"]:
            blockers.append("linked_sources_require_ownership_review")
        if (
            counts["live_run_leases"]
            or counts["live_outbox_claims"]
            or counts["active_job_discovery_runs"]
        ):
            blockers.append("background_work_must_finish")
        return {
            "schema_version": "cr-personal-deletion-preview-v1",
            "scope": "current_user_in_current_workspace",
            "scope_binding": personal_deletion_scope_binding(identity),
            "snapshot_at": snapshot_at.isoformat(),
            "counts": counts,
            "blockers": blockers,
            "memory_availability": "installed" if memory_installed else "not_installed",
            "excluded_data": [
                "shared_source_files_and_indexes",
                "other_members_data",
                "browser_only_records_and_downloaded_exports",
                "external_provider_records_and_backups",
            ],
        }
    except DBAPIError as exc:
        code = (
            "personal_deletion_preview_timeout"
            if getattr(exc.orig, "sqlstate", None) == "57014"
            else "personal_deletion_preview_unavailable"
        )
        raise PersonalDeletionError(code) from None

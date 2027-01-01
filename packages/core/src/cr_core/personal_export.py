"""Bounded, read-only personal-data snapshots; never a workspace database dump."""

import json
import time
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from cr_core.research.activity import ACTIVITY_TYPES
from cr_core.tenancy import WorkspaceContext, workspace_session

EXPORT_SCHEMA = "cr-personal-export-v1"
MAX_EXPORT_BYTES = 16 * 1024 * 1024
MAX_SECTION_ROWS = 10000
MAX_DURATION_SECONDS = 30


class PersonalExportError(ValueError):
    pass


# These are reviewed application constants, never client-selected tables or SQL.
# Every child joins its task owner, including legacy workspace-visible v1 records.
_OWNED_TASK = "t.workspace_id=:workspace AND t.owner_id=:actor"
_REPORT_FROM = """
FROM research_reports p
JOIN research_tasks t ON t.workspace_id=p.workspace_id AND t.id=p.task_id
JOIN research_runs r ON r.workspace_id=p.workspace_id AND r.id=p.run_id
"""
_PUBLISHED_REPORT = """
AND (NOT (t.model_ledger_required OR r.model_ledger_required
           OR r.graph_version='research-model-v2'
           OR coalesce(r.input_snapshot->>'schema_version','')='profile-plan-v2')
     OR EXISTS (SELECT 1 FROM model_report_publications pub
                WHERE pub.workspace_id=p.workspace_id AND pub.task_id=p.task_id
                  AND pub.run_id=p.run_id AND pub.report_id=p.id))
"""
_SECTIONS = {
    "identity": """
        SELECT u.id AS actor_id,u.issuer,u.external_subject,u.status AS actor_status,
               u.version AS actor_version,u.created_at AS actor_created_at,u.updated_at AS actor_updated_at,
               m.id AS membership_id,m.role,m.status AS membership_status,m.version AS membership_version,
               m.created_at AS membership_created_at,m.updated_at AS membership_updated_at,
               w.id AS workspace_id,w.name AS workspace_name,w.status AS workspace_status,
               w.version AS workspace_version,w.created_at AS workspace_created_at,w.updated_at AS workspace_updated_at
        FROM users u JOIN memberships m ON m.user_id=u.id
        JOIN workspaces w ON w.id=m.workspace_id
        WHERE w.id=:workspace AND u.id=:actor
    """,
    "profile_versions": """
        SELECT id,revision,schema_version,content_json AS content,content_sha256,
               source_version_id,created_at FROM profile_versions
        WHERE workspace_id=:workspace AND owner_id=:actor ORDER BY revision,id
    """,
    "role_versions": """
        SELECT id,role_id,revision,title,company,location,source_kind,source_url,
               discovery_provider,provider_job_id,published_at,fetched_at,availability,
               archived,description,content_sha256,created_at FROM role_versions
        WHERE workspace_id=:workspace AND owner_id=:actor ORDER BY role_id,revision
    """,
    "role_progress": """
        SELECT role_id,role_revision,revision,stage,updated_at FROM role_progress
        WHERE workspace_id=:workspace AND owner_id=:actor ORDER BY role_id
    """,
    "interview_reviews": """
        SELECT id,role_id,role_revision,revision,interview_date,round_name,outcome,rejection_reason,notes,
               next_practice,updated_at FROM interview_reviews
        WHERE workspace_id=:workspace AND owner_id=:actor ORDER BY role_id,interview_date,id
    """,
    "job_postings": """
        SELECT platform,platform_job_id,title,company,city,salary,requirements,duties,career,
               source_url,fetched_at,deliver_end,status,created_at,updated_at
        FROM job_postings WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY platform,platform_job_id
    """,
    "job_discovery_runs": """
        SELECT id,request_id,platform,query,city,result_limit,status,error_code,
               scanned_count,skipped_count,discovered_count,attempts,
               created_at,started_at,finished_at,updated_at
        FROM job_discovery_runs WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY created_at,id
    """,
    "role_requirement_decisions": """
        SELECT id,role_id,requirement_line,revision,request_id,request_sha256,
               role_revision,role_sha256,profile_version_id,profile_revision,profile_sha256,
               requirement_sha256,status,detail,created_at
        FROM role_requirement_decisions WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY role_id,requirement_line,revision
    """,
    "preparation_drafts": """
        SELECT id,role_id,role_revision,profile_version_id,profile_revision,
               snapshot_json AS snapshot,snapshot_sha256,created_at
        FROM interview_preparation_plans WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY created_at,id
    """,
    "preferences": """
        SELECT revision,time_budget_seconds,timezone,memory_reuse_enabled,
               remind_questions,remind_results,remind_interrupted,learning_auto_enabled,
               learning_notify_new,learning_dismissed_urls,diagnostic_snapshots,job_dismissed,
               feedback_tone,daily_minutes,preferred_days,global_note,notify_report_done,
               notify_overdue,use_personal_background,use_saved_sources,
               created_at,updated_at
        FROM user_preferences
        WHERE workspace_id=:workspace AND owner_id=:actor
    """,
    "model_provider_settings": """
        SELECT provider,enabled,base_url,models,active_model,revision,created_at,updated_at
        FROM user_model_provider_settings
        WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY provider
    """,
    "account_settings": """
        SELECT display_name,email,avatar_content_type,avatar_sha256,revision,
               CASE WHEN avatar_bytes IS NULL THEN NULL
                    ELSE encode(avatar_bytes,'base64') END AS avatar_content_base64,
               created_at,updated_at
        FROM user_account_settings
        WHERE workspace_id=:workspace AND owner_id=:actor
    """,
    "learning_refresh": """
        SELECT next_due_at, result, failed, new_count FROM learning_refreshes
        WHERE workspace_id=:workspace AND owner_id=:actor
    """,
    "learning_results": """
        SELECT role_id,topic,role_revision,profile_revision,checked_at,incomplete,items
        FROM learning_results WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY role_id,topic
    """,
    "admin_access_events": """
        SELECT id,action,decision,role_at_access,created_at FROM admin_access_events
        WHERE workspace_id=:workspace AND actor_id=:actor ORDER BY created_at,id
    """,
    "preparation_schedule": """
        SELECT revision,availability_json AS availability,items_json AS items,created_at,updated_at
        FROM preparation_schedules WHERE workspace_id=:workspace AND owner_id=:actor
    """,
    "saved_resources": """
        SELECT id,revision,title,url,category,note,tags,origin,source_id,source_version_id,
               file_name,file_content_type,file_size,file_sha256,file_deleted_at,
               CASE WHEN file_bytes IS NULL THEN NULL ELSE encode(file_bytes,'base64') END AS file_content_base64,
               created_at,updated_at,removed_at FROM saved_resources
        WHERE workspace_id=:workspace AND owner_id=:actor ORDER BY created_at,id
    """,
    "tasks": f"""
        SELECT t.id,t.task_type,t.goal,t.status,t.current_run_id,t.version,
               t.cancel_requested,t.pause_requested,t.created_at,t.updated_at
        FROM research_tasks t WHERE {_OWNED_TASK} ORDER BY t.created_at,t.id
    """,
    "task_answers": """
        SELECT task_id,run_id,batch_no,revision,plan_digest,questions_json AS questions,
               answers_json AS answers,created_at,updated_at,submitted_at
        FROM task_user_questions WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY created_at,run_id,batch_no
    """,
    "runs": f"""
        SELECT r.id,r.task_id,r.parent_run_id,r.generation,r.status,r.graph_version,
               r.input_snapshot,r.budget,r.resume_no,r.started_at,r.finished_at,
               r.error_code,r.created_at
        FROM research_runs r JOIN research_tasks t
          ON t.workspace_id=r.workspace_id AND t.id=r.task_id
        WHERE {_OWNED_TASK} ORDER BY r.task_id,r.generation
    """,
    "plan_revisions": f"""
        SELECT e.task_id,e.run_id,e.seq,e.event_type,e.payload->'plan' AS plan,e.created_at
        FROM research_task_events e JOIN research_tasks t
          ON t.workspace_id=e.workspace_id AND t.id=e.task_id
        WHERE {_OWNED_TASK} AND e.event_type IN
          ('plan_pending_confirmation','plan_confirmed','plan_rejected')
          AND jsonb_typeof(e.payload->'plan')='object' ORDER BY e.task_id,e.seq
    """,
    "task_activity": f"""
        SELECT e.task_id,e.run_id,e.seq,e.event_type,e.created_at
        FROM research_task_events e JOIN research_tasks t
          ON t.workspace_id=e.workspace_id AND t.id=e.task_id
        WHERE {_OWNED_TASK} AND e.event_type IN ({",".join(repr(v) for v in ACTIVITY_TYPES)})
        ORDER BY e.task_id,e.seq
    """,
    "reports": f"""
        SELECT p.id,p.task_id,p.run_id,p.revision,p.schema_version,p.body_json AS body,p.created_at
        {_REPORT_FROM} WHERE {_OWNED_TASK} {_PUBLISHED_REPORT} ORDER BY p.task_id,p.revision
    """,
    "claims": f"""
        SELECT c.report_id,c.id,c.claim_type,c.text,c.review_status {_REPORT_FROM}
        JOIN research_claims c ON c.workspace_id=p.workspace_id AND c.report_id=p.id
        WHERE {_OWNED_TASK} {_PUBLISHED_REPORT} ORDER BY c.report_id,c.id
    """,
    "citations": f"""
        SELECT c.report_id,c.claim_id,c.ordinal,c.source_id,c.source_version_id,
               c.chunk_id,c.quote,c.locator_json AS locator {_REPORT_FROM}
        JOIN research_citations c ON c.workspace_id=p.workspace_id AND c.report_id=p.id
        WHERE {_OWNED_TASK} {_PUBLISHED_REPORT} ORDER BY c.report_id,c.claim_id,c.ordinal,c.chunk_id
    """,
    "model_consents": f"""
        SELECT c.run_id,c.task_id,c.plan_revision,c.plan_digest,c.consent_version,
               c.consent_json AS consent,c.consent_sha256,c.valid_from,c.expires_at,c.confirmed_at,
               (SELECT min(e.created_at) FROM research_task_events e
                WHERE e.workspace_id=c.workspace_id AND e.task_id=c.task_id AND e.run_id=c.run_id
                  AND e.event_type='model_authorization_withdrawn') AS withdrawn_at
        FROM model_run_consents c JOIN research_tasks t
          ON t.workspace_id=c.workspace_id AND t.id=c.task_id
        WHERE {_OWNED_TASK} AND c.confirmed_by=:actor ORDER BY c.confirmed_at,c.run_id
    """,
    "model_decisions": f"""
        SELECT a.id,o.task_id,o.run_id,a.decision,a.operation_version,a.plan_digest,
               a.reason_code,a.invoice_cost_micro,a.expires_at,a.consumed_at,a.created_at
        FROM approvals a JOIN tool_operations o
          ON o.workspace_id=a.workspace_id AND o.id=a.operation_id
        JOIN research_tasks t ON t.workspace_id=o.workspace_id AND t.id=o.task_id
        WHERE {_OWNED_TASK} AND a.actor_id=:actor ORDER BY a.created_at,a.id
    """,
    "model_usage": f"""
        SELECT o.task_id,o.run_id,o.id AS operation_id,o.provider,o.model,
               u.account_id,u.pricing_version,u.pricing_sha256,u.request_units,
               u.reserved_input_tokens,u.reserved_output_tokens,u.reserved_cost_micro,
               u.held_cost_micro,u.settled_cost_micro,u.cost_status,u.reported_input_tokens,
               u.reported_output_tokens,u.reported_estimate_micro,u.invoice_cost_micro,
               u.reconciliation_id,u.created_at,u.updated_at
        FROM usage_ledger u JOIN tool_operations o
          ON o.workspace_id=u.workspace_id AND o.id=u.operation_id
        JOIN research_tasks t ON t.workspace_id=o.workspace_id AND t.id=o.task_id
        WHERE {_OWNED_TASK} ORDER BY u.created_at,u.operation_id
    """,
}
_MEMORIES = """
    SELECT id,kind,statement,excerpt,provenance_kind,evidence_status,confirmed_at,
           revision,status,expires_at,deleted_at,created_at,updated_at
    FROM cr_memory.facts WHERE workspace_id=:workspace AND owner_id=:actor
    ORDER BY created_at,id
"""
EXCLUDED_DATA = [
    "service_credentials_and_configuration",
    "worker_leases_checkpoints_and_raw_tool_payloads",
    "unpublished_model_reports",
    "other_members_data_and_shared_library_files",
    "original_resume_files",
    "browser_only_records",
]


def _json_default(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError("Unsupported personal export value")


def _encode(value) -> bytes:
    return json.dumps(
        value, default=_json_default, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def export_personal_data(engine, identity: WorkspaceContext) -> bytes:
    """One repeatable-read snapshot, explicit ownership, no retained download file.

    Limits fail the entire request; a partial/truncated export is never returned.
    Operational configuration, queue payloads and shared source binaries are not
    personal product records and are deliberately outside the declared scope.
    """
    started = time.monotonic()
    sections, size = {}, 0
    params = {
        "workspace": identity.workspace_id,
        "actor": identity.actor_id,
        "limit": MAX_SECTION_ROWS + 1,
    }
    try:
        with workspace_session(
            engine.execution_options(isolation_level="REPEATABLE READ"), identity, read_only=True
        ) as session:
            session.execute(text("SET LOCAL statement_timeout='3000ms'"))
            snapshot_at = session.scalar(text("SELECT transaction_timestamp()"))
            memory_installed = (
                session.scalar(text("SELECT to_regnamespace('cr_memory')")) is not None
            )
            queries = dict(_SECTIONS)
            if memory_installed:
                queries["memories"] = _MEMORIES
            else:
                sections["memories"] = []
            for name, query in queries.items():
                rows = []
                result = session.execute(
                    text(query + " LIMIT :limit").execution_options(stream_results=True), params
                ).mappings()
                try:
                    for row in result:
                        if time.monotonic() - started > MAX_DURATION_SECONDS:
                            raise PersonalExportError("personal_export_timeout")
                        if len(rows) >= MAX_SECTION_ROWS:
                            raise PersonalExportError("personal_export_too_large")
                        item = dict(row)
                        size += len(_encode(item)) + 1
                        if size > MAX_EXPORT_BYTES:
                            raise PersonalExportError("personal_export_too_large")
                        rows.append(item)
                finally:
                    result.close()
                sections[name] = rows
        result = _encode(
            {
                "schema_version": EXPORT_SCHEMA,
                "snapshot_at": snapshot_at,
                "scope": "current_user_in_current_workspace",
                "workspace_id": identity.workspace_id,
                "actor_id": identity.actor_id,
                "section_counts": {key: len(value) for key, value in sections.items()},
                "availability": {"memories": "included" if memory_installed else "not_installed"},
                "excluded_data": EXCLUDED_DATA,
                "sections": sections,
            }
        )
        if len(result) > MAX_EXPORT_BYTES:
            raise PersonalExportError("personal_export_too_large")
        if time.monotonic() - started > MAX_DURATION_SECONDS:
            raise PersonalExportError("personal_export_timeout")
        return result
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "57014":
            raise PersonalExportError("personal_export_timeout") from None
        raise PersonalExportError("personal_export_unavailable") from None

"""Task ledger, outbox delivery and run fencing.

All database work uses the normal workspace transaction boundary. Celery and
other network calls happen only after these transactions have closed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from cr_core.research.delivery import (
    MAX_RECOVERY_DELIVERIES,
)
from cr_core.research.delivery import append_research_delivery as append_research_delivery
from cr_core.research.delivery import current_delivery_no as current_delivery_no
from cr_core.research.delivery import (
    schedule_expired_research_deliveries as schedule_expired_research_deliveries,
)
from cr_core.research.errors import FencedRunError as FencedRunError
from cr_core.research.errors import ResearchTaskError
from cr_core.research.outbox import (
    OutboxClaim,
    _delivery_send_allowed,
    claim_outbox,
    release_outbox,
    submit_outbox,
)
from cr_core.research.run_leases import RunLease as RunLease
from cr_core.research.run_leases import assert_run_continues as assert_run_continues
from cr_core.research.run_leases import claim_run as claim_run
from cr_core.research.run_leases import is_model_v2_run as is_model_v2_run
from cr_core.research.run_leases import mark_run_finished as mark_run_finished
from cr_core.research.run_leases import renew_lease as renew_lease
from cr_core.research.run_leases import renew_model_lease as renew_model_lease
from cr_core.research.run_leases import require_deterministic_run as require_deterministic_run
from cr_core.research.status import task_lifecycle
from cr_core.research.task_control import close_unrecoverable_task as close_unrecoverable_task
from cr_core.research.task_control import remove_failed_task as remove_failed_task
from cr_core.research.task_control import request_cancel as request_cancel
from cr_core.research.task_control import request_pause as request_pause
from cr_core.research.task_control import resume_plan_ready
from cr_core.research.task_control import resume_task as resume_task
from cr_core.research.task_recovery import (
    RECONCILING_AUTO_CLOSE_AFTER_SECONDS as RECONCILING_AUTO_CLOSE_AFTER_SECONDS,
)
from cr_core.research.task_recovery import (
    classify_abandoned_started_operations as classify_abandoned_started_operations,
)
from cr_core.research.task_recovery import (
    close_abandoned_reconciling_tasks as close_abandoned_reconciling_tasks,
)
from cr_core.research.task_recovery import (
    close_orphaned_initial_outbox as close_orphaned_initial_outbox,
)
from cr_core.research.task_recovery import (
    converge_expired_controlled_runs as converge_expired_controlled_runs,
)
from cr_core.research.task_recovery import fail_expired_run as fail_expired_run
from cr_core.research.task_retry import (
    MAX_MANUAL_RETRIES,
    MODEL_RETRY_ERROR_CODES,
    confirmed_profile_plan,
)
from cr_core.research.task_retry import retry_failed_task as retry_failed_task
from cr_core.sources.acquire import normalize_public_markdown_urls
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session

_TASK_FAILURE_MESSAGES = {
    "model_key_required": (
        "需要配置模型密钥",
        "这次准备没有发送到模型，因为当前还没有可用的模型密钥。",
        "打开模型设置，填写你的 API Key，然后重新发起这次准备。",
    ),
    "model_provider_changed": (
        "模型设置已变化",
        "本次授权的模型设置已变化，任务已停止。",
        "请按同一岗位重新准备并确认当前模型设置。",
    ),
    "model_key_invalid": (
        "模型密钥不可用",
        "当前配置的模型密钥无法通过校验，这次请求没有成功发送。",
        "打开模型设置，检查并重新填写 API Key，然后重新发起这次准备。",
    ),
    "worker_lost": (
        "任务执行中断",
        "执行任务的进程意外停止，本次结果尚未完成。",
        "刷新当前状态；如果页面提供重试，请先确认后重试。",
    ),
}
_GENERIC_TASK_FAILURE = (
    "task_failed",
    "任务没有完成",
    "系统未能完成这次任务，已保留当前记录。",
    "返回任务页查看当前状态，或重新发起一次。",
)


def task_failure_contract(status: str, error_code: str | None) -> dict | None:
    if status != "failed" or not error_code:
        return None
    if error_code in _TASK_FAILURE_MESSAGES:
        code = error_code
        title, message, next_step = _TASK_FAILURE_MESSAGES[error_code]
    else:
        code, title, message, next_step = _GENERIC_TASK_FAILURE
    return {
        "code": code,
        "title": title,
        "message": message,
        "next_step": next_step,
    }


@dataclass(frozen=True)
class TaskHandle:
    task_id: UUID
    run_id: UUID
    generation: int


def create_task(
    engine: Engine,
    identity: WorkspaceContext,
    goal: str,
    *,
    task_id: UUID | None = None,
    input_snapshot: dict | None = None,
    budget: dict | None = None,
) -> TaskHandle:
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 4000:
        raise ResearchTaskError("invalid_goal")
    task_id = task_id or uuid4()
    run_id = uuid4()
    input_snapshot = {"goal": goal} if input_snapshot is None else input_snapshot
    if not isinstance(input_snapshot, dict) or input_snapshot.get("goal") != goal:
        raise ResearchTaskError("invalid_input_snapshot")
    if set(input_snapshot) - {"goal", "source_urls"}:
        raise ResearchTaskError("invalid_input_snapshot")
    if "source_urls" in input_snapshot:
        try:
            source_urls = normalize_public_markdown_urls(input_snapshot["source_urls"])
        except SourceError:
            raise ResearchTaskError("invalid_sources") from None
        input_snapshot = {"goal": goal, "source_urls": list(source_urls)}
    elif set(input_snapshot) != {"goal"}:
        raise ResearchTaskError("invalid_input_snapshot")
    budget = budget or {"max_rounds": 1, "max_results": 10}
    if (
        set(budget) - {"max_rounds", "max_results", "timeout_seconds"}
        or type(budget.get("max_rounds", 1)) is not int
        or not 1 <= budget.get("max_rounds", 1) <= 1
        or type(budget.get("max_results", 10)) is not int
        or not 1 <= budget.get("max_results", 10) <= 10
        or type(budget.get("timeout_seconds", 1200)) is not int
        or not 1 <= budget.get("timeout_seconds", 1200) <= 1800
    ):
        raise ResearchTaskError("invalid_budget")
    try:
        with workspace_session(engine, identity) as session:
            existing = session.execute(
                text("""
                SELECT t.goal,t.owner_id,t.current_run_id,r.generation,r.budget,r.input_snapshot FROM research_tasks t
                JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.id=:task
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            ).one_or_none()
            if existing is not None:
                if (
                    existing.goal != goal
                    or existing.owner_id != identity.actor_id
                    or existing.budget != budget
                    or existing.input_snapshot != input_snapshot
                ):
                    raise ResearchTaskError("task_id_conflict")
                return TaskHandle(task_id, existing.current_run_id, existing.generation)
            session.execute(
                text("""
                INSERT INTO research_tasks(workspace_id,id,owner_id,goal,status)
                VALUES (:workspace,:task,:actor,:goal,'queued')
                """),
                {
                    "workspace": identity.workspace_id,
                    "task": task_id,
                    "actor": identity.actor_id,
                    "goal": goal,
                },
            )
            session.execute(
                text("""
                INSERT INTO research_runs(workspace_id,id,task_id,generation,status,graph_version,
                    input_snapshot,budget)
                VALUES (:workspace,:run,:task,1,'queued','research-v1',CAST(:input AS jsonb),CAST(:budget AS jsonb))
                """),
                {
                    "workspace": identity.workspace_id,
                    "run": run_id,
                    "task": task_id,
                    "input": json.dumps(input_snapshot, ensure_ascii=False),
                    "budget": json.dumps(budget, ensure_ascii=False),
                },
            )
            session.execute(
                text("""
                UPDATE research_tasks SET current_run_id=:run, updated_at=now()
                WHERE workspace_id=:workspace AND id=:task
                """),
                {"workspace": identity.workspace_id, "task": task_id, "run": run_id},
            )
            session.execute(
                text("""
                INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
                VALUES (:workspace,:task,1,:run,'queued',jsonb_build_object('goal',CAST(:goal AS text)))
                """),
                {"workspace": identity.workspace_id, "task": task_id, "run": run_id, "goal": goal},
            )
            session.execute(
                text("""
                INSERT INTO research_outbox_events(id,workspace_id,task_id,run_id,event_type,payload)
                VALUES (:event,:workspace,:task,:run,'research.run',jsonb_build_object(
                    'workspace_id',CAST(:workspace AS uuid),'actor_id',CAST(:actor AS uuid),
                    'task_id',CAST(:task AS uuid),'run_id',CAST(:run AS uuid),
                    'generation',CAST(1 AS integer)))
                """),
                {
                    "event": uuid4(),
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "task": task_id,
                    "run": run_id,
                },
            )
    except IntegrityError as exc:
        with workspace_session(engine, identity) as session:
            existing = session.execute(
                text("""
                SELECT t.goal,t.owner_id,t.current_run_id,r.generation,r.budget,r.input_snapshot FROM research_tasks t
                JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.id=:task
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            ).one_or_none()
        if (
            existing is None
            or existing.goal != goal
            or existing.owner_id != identity.actor_id
            or existing.budget != budget
            or existing.input_snapshot != input_snapshot
        ):
            raise ResearchTaskError("task_id_conflict") from exc
        return TaskHandle(task_id, existing.current_run_id, existing.generation)
    return TaskHandle(task_id, run_id, 1)


def get_task(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> dict:
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text("""
            SELECT t.id,t.goal,t.status,t.current_run_id,t.version,t.cancel_requested,t.pause_requested,
                   r.generation,r.parent_run_id,r.status AS run_status,r.error_code,t.owner_id,
                   r.input_snapshot->>'schema_version' AS input_schema,
                   CASE WHEN t.status IN ('paused','failed') THEN r.input_snapshot END AS retry_input_snapshot,
                   t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                   r.graph_version,
                   CASE WHEN t.status='failed' THEN (SELECT count(*) FROM research_task_events retry_event
                    WHERE retry_event.workspace_id=t.workspace_id AND retry_event.task_id=t.id
                      AND retry_event.event_type='retry_scheduled') END AS retry_count,
                   t.status='failed' AND EXISTS (SELECT 1 FROM research_reports report
                           WHERE report.workspace_id=t.workspace_id AND report.task_id=t.id
                             AND report.run_id=r.id) AS retry_report,
                   t.status='failed' AND EXISTS (SELECT 1 FROM tool_operations operation
                           WHERE operation.workspace_id=t.workspace_id AND operation.run_id=r.id
                             AND (operation.status<>'FAILED'
                                  OR operation.result_json IS NOT NULL
                                  OR operation.result_sha256 IS NOT NULL))
                       AS retry_operation,
                   t.status='failed' AND EXISTS (SELECT 1 FROM cr_current_research_outbox pending
                           WHERE pending.workspace_id=t.workspace_id AND pending.run_id=r.id
                             AND pending.published_at IS NULL) AS retry_pending_outbox,
                   t.status IN ('failed','paused') AND EXISTS (SELECT 1 FROM task_user_questions answer
                           WHERE answer.workspace_id=t.workspace_id AND answer.run_id=r.id
                             AND answer.submitted_at IS NULL) AS retry_answers_pending,
                   CASE WHEN t.status='failed' THEN (SELECT count(*) FROM model_run_budgets budget
                    WHERE budget.workspace_id=t.workspace_id AND budget.run_id=r.id) END AS retry_budgets,
                   CASE WHEN t.status='failed' THEN (SELECT count(*) FROM model_run_consents consent
                    WHERE consent.workspace_id=t.workspace_id AND consent.run_id=r.id) END AS retry_consents,
                   recovery.attempts AS recovery_attempts,
                   recovery.last_attempt_at AS recovery_last_attempt_at,
                   EXISTS (SELECT 1 FROM cr_current_research_outbox o
                          WHERE o.workspace_id=t.workspace_id AND o.run_id=r.id
                            AND o.event_type='research.run.delivery' AND o.published_at IS NULL) AS recovery_pending,
                   t.status='paused' AND EXISTS (SELECT 1 FROM tool_operations operation
                           WHERE operation.workspace_id=t.workspace_id
                             AND operation.run_id=r.id
                             AND operation.status IN ('STARTED','UNKNOWN')) AS resume_operation_blocked
            FROM research_tasks t LEFT JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            CROSS JOIN LATERAL (
                    SELECT count(*) AS attempts, max(o.created_at) AS last_attempt_at FROM research_outbox_events o
                    WHERE o.workspace_id=t.workspace_id AND o.run_id=r.id
                      AND o.event_type='research.run.delivery'
                      AND NOT EXISTS (SELECT 1 FROM research_task_events e
                        WHERE e.workspace_id=o.workspace_id AND e.task_id=o.task_id
                          AND e.run_id=o.run_id AND e.event_type='resumed'
                          AND e.payload=jsonb_build_object('event_id',o.id,'delivery_no',o.delivery_no))
            ) recovery
            WHERE t.workspace_id=:workspace AND t.id=:task
            """),
                {"workspace": identity.workspace_id, "task": task_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise ResearchTaskError("task_not_found")
    owner_bound = (
        row["input_schema"] in {"profile-plan-v1", "profile-plan-v2"}
        or row["task_model"]
        or row["run_model"]
        or row["graph_version"] not in {None, "research-v1"}
    )
    if owner_bound and row["owner_id"] != identity.actor_id:
        raise ResearchTaskError("task_not_found")
    result = {
        k: v
        for k, v in row.items()
        if k
        not in {
            "owner_id",
            "input_schema",
            "retry_input_snapshot",
            "task_model",
            "run_model",
            "graph_version",
            "retry_count",
            "retry_report",
            "retry_operation",
            "retry_pending_outbox",
            "retry_answers_pending",
            "retry_budgets",
            "retry_consents",
            "recovery_attempts",
            "recovery_last_attempt_at",
            "recovery_pending",
            "resume_operation_blocked",
        }
    }
    attempts = row["recovery_attempts"]
    if row["graph_version"] == "research-v1" and row["owner_id"] is not None and not owner_bound:
        if (
            row["run_status"] == "failed"
            and row["error_code"] == "worker_lost"
            and attempts >= MAX_RECOVERY_DELIVERIES
        ):
            recovery_status = "exhausted"
        elif row["status"] not in {"queued", "running"} or attempts == 0:
            recovery_status = "none"
        elif row["recovery_pending"]:
            recovery_status = "scheduled"
        else:
            recovery_status = "waiting"
        result["delivery_recovery"] = {
            "status": recovery_status,
            "attempts": attempts,
            "limit": MAX_RECOVERY_DELIVERIES,
            "last_attempt_at": row["recovery_last_attempt_at"],
        }
    else:
        result["delivery_recovery"] = None
    result["retry_available"] = bool(
        row["status"] == row["run_status"] == "failed"
        and (
            (
                row["error_code"] == "worker_lost"
                and row["input_schema"] == "profile-plan-v1"
                and row["graph_version"] == "research-v1"
                and not row["task_model"]
                and not row["run_model"]
            )
            or (
                row["error_code"] in MODEL_RETRY_ERROR_CODES
                and row["input_schema"] == "profile-plan-v2"
                and row["graph_version"] == "research-model-v2"
                and row["task_model"]
                and row["run_model"]
                and row["retry_budgets"] == 1
                and row["retry_consents"] == 1
            )
        )
        and not row["retry_report"]
        and not row["retry_operation"]
        and not row["retry_pending_outbox"]
        and not row["retry_answers_pending"]
        and not row["cancel_requested"]
        and not row["pause_requested"]
        and row["retry_count"] < MAX_MANUAL_RETRIES
        and confirmed_profile_plan(row["retry_input_snapshot"])
    )
    resume_available = bool(
        row["status"] == "paused"
        and row["run_status"] == "paused"
        and row["current_run_id"] is not None
        and not row["retry_answers_pending"]
        and not row["resume_operation_blocked"]
        and resume_plan_ready(row["retry_input_snapshot"])
    )
    result.update(
        task_lifecycle(
            row["status"],
            retry_available=result["retry_available"],
            resume_available=resume_available,
            can_control=row["owner_id"] == identity.actor_id,
            pause_requested=row["pause_requested"],
            cancel_requested=row["cancel_requested"],
        )
    )
    result["failure"] = task_failure_contract(row["status"], row["error_code"])
    return result


def dispatch_one(engine: Engine, identity: WorkspaceContext, send, *, owner: str) -> bool:
    claim: OutboxClaim | None = claim_outbox(engine, identity, owner)
    if claim is None:
        return False
    try:
        if claim.delivery_no and not _delivery_send_allowed(engine, identity, claim, owner):
            release_outbox(engine, identity, claim.event_id, owner)
            return False
        send(claim.payload)
    except Exception:
        release_outbox(engine, identity, claim.event_id, owner)
        raise
    submit_outbox(engine, identity, claim.event_id, owner)
    return True

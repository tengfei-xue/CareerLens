"""Task ledger, outbox delivery and run fencing.

All database work uses the normal workspace transaction boundary. Celery and
other network calls happen only after these transactions have closed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from cr_core.research.planning import execution_plan
from cr_core.sources.acquire import normalize_public_markdown_urls
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session


class ResearchTaskError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class FencedRunError(ResearchTaskError):
    def __init__(self):
        super().__init__("run_fenced")


MAX_RECOVERY_DELIVERIES = 5
MAX_MANUAL_RETRIES = 2


def _model_unknown_denied(exc: DBAPIError) -> bool:
    """True when the restricted UNKNOWN writer refused a no-longer-current row.

    cr_app has SELECT but no UPDATE on the ledger tables, so a concurrent
    classifier or a lease move is expected to surface as the frozen 42501
    denial instead of a serialization error.
    """
    original = exc.orig
    return getattr(original, "sqlstate", None) == "42501" and (
        getattr(getattr(original, "diag", None), "message_primary", None) == "model unknown denied"
    )


# Only failures that prove the request produced no usable side effect, or that
# rejected a model output before publication, may be replayed by hand. Unknown
# outcomes, consumed permits and consumed calls are deliberately absent.
MODEL_RETRY_ERROR_CODES = frozenset(
    {
        "model_config_mismatch",
        "model_binding_mismatch",
        "model_payload_mismatch",
        "model_output_rejected",
        "model_quote_mismatch",
        "model_claim_invalid",
        "model_reference_rejected",
        "model_extract_mismatch",
    }
)
_TASK_FAILURE_MESSAGES = {
    "model_key_required": (
        "需要配置模型密钥",
        "这次准备没有发送到模型，因为当前还没有可用的模型密钥。",
        "打开模型设置，填写你的 API Key，然后重新发起这次准备。",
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


LOST_MODEL_MESSAGE_AFTER_SECONDS = 300
# A reconciling task whose model call ended UNKNOWN can never be resumed: the
# provider result is lost and the budget is already blocked. Without a sweep it
# stays in that state forever and the only exit is the manual close endpoint.
# The grace period only prevents closing a run that is still settling.
RECONCILING_AUTO_CLOSE_AFTER_SECONDS = 1800
# The v2 outbox guard does not allow new delivery rows for model runs. Replaying
# the original five-field message is therefore limited to runs that never
# created a tool operation, or whose only operation is still PREPARED with no
# attempt and no usage hold. Both prove the model call never left the process,
# so a lost dispatch can be replayed without risking a duplicate request.
LOST_MODEL_MESSAGE_PREDICATE = """
published_at<=now()-make_interval(secs=>:lost_after)
AND (claim_until IS NULL OR claim_until < now())
AND event_type='research.run' AND delivery_no=0 AND resume_no=0
AND EXISTS (SELECT 1 FROM research_tasks t JOIN research_runs r
    ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id AND r.task_id=t.id
    WHERE t.workspace_id=research_outbox_events.workspace_id
      AND t.id=research_outbox_events.task_id
      AND r.id=research_outbox_events.run_id AND t.owner_id=:actor
      AND NOT t.pause_requested AND NOT t.cancel_requested
      AND t.model_ledger_required AND r.model_ledger_required
      AND r.resume_no=0 AND r.graph_version='research-model-v2'
      AND r.input_snapshot->>'schema_version'='profile-plan-v2'
      AND r.input_snapshot->'plan'->>'status'='confirmed'
      AND (
          (t.status='queued' AND r.status='queued'
           AND r.lease_owner IS NULL AND r.lease_until IS NULL)
          OR
          (t.status='running' AND r.status='running'
           AND r.lease_until<=now()-interval '30 seconds'
           AND NOT EXISTS (SELECT 1 FROM tool_operations o
               WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                 AND (o.status<>'PREPARED'
                      OR EXISTS (SELECT 1 FROM tool_attempts a
                          WHERE a.workspace_id=o.workspace_id
                            AND a.operation_id=o.id)
                      OR EXISTS (SELECT 1 FROM usage_ledger u
                          WHERE u.workspace_id=o.workspace_id
                            AND u.operation_id=o.id))))
      )
      AND NOT EXISTS (SELECT 1 FROM research_outbox_events newer
          WHERE newer.workspace_id=research_outbox_events.workspace_id
            AND newer.run_id=research_outbox_events.run_id
            AND (newer.delivery_no>0 OR newer.resume_no>0)))
"""
# A resume supersedes the original five-field message even when its publication
# never committed (a dispatcher crash between send and submit). Replaying it
# after resume would fence every worker and delay the authorized resume message.
SUPERSEDED_INITIAL_MESSAGE_PREDICATE = """
NOT EXISTS (SELECT 1 FROM research_outbox_events newer
    WHERE newer.workspace_id=research_outbox_events.workspace_id
      AND newer.run_id=research_outbox_events.run_id
      AND newer.resume_no>0)
"""


@dataclass(frozen=True)
class TaskHandle:
    task_id: UUID
    run_id: UUID
    generation: int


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


@dataclass(frozen=True)
class OutboxClaim:
    event_id: UUID
    run_id: UUID
    task_id: UUID
    payload: dict
    resume_no: int = 0
    delivery_no: int = 0


def _is_model_v2(row) -> bool:
    return (
        row.input_snapshot.get("schema_version") == "profile-plan-v2"
        or bool(getattr(row, "task_model", False))
        or bool(getattr(row, "run_model", False))
        or row.graph_version == "research-model-v2"
    )


def _supports_model_v2(row) -> bool:
    return (
        row.input_snapshot.get("schema_version") == "profile-plan-v2"
        and row.graph_version == "research-model-v2"
        and bool(row.task_model)
        and bool(row.run_model)
    )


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
                   r.input_snapshot AS retry_input_snapshot,
                   t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                   r.graph_version,
                   (SELECT count(*) FROM research_task_events retry_event
                    WHERE retry_event.workspace_id=t.workspace_id AND retry_event.task_id=t.id
                      AND retry_event.event_type='retry_scheduled') AS retry_count,
                   EXISTS (SELECT 1 FROM research_reports report
                           WHERE report.workspace_id=t.workspace_id AND report.task_id=t.id
                             AND report.run_id=r.id) AS retry_report,
                   EXISTS (SELECT 1 FROM tool_operations operation
                           WHERE operation.workspace_id=t.workspace_id AND operation.run_id=r.id
                             AND (operation.status<>'FAILED'
                                  OR operation.result_json IS NOT NULL
                                  OR operation.result_sha256 IS NOT NULL))
                       AS retry_operation,
                   EXISTS (SELECT 1 FROM research_outbox_events pending
                           WHERE pending.workspace_id=t.workspace_id AND pending.run_id=r.id
                             AND pending.published_at IS NULL) AS retry_pending_outbox,
                   EXISTS (SELECT 1 FROM task_user_questions answer
                           WHERE answer.workspace_id=t.workspace_id AND answer.run_id=r.id
                             AND answer.submitted_at IS NULL) AS retry_answers_pending,
                   (SELECT count(*) FROM model_run_budgets budget
                    WHERE budget.workspace_id=t.workspace_id AND budget.run_id=r.id) AS retry_budgets,
                   (SELECT count(*) FROM model_run_consents consent
                    WHERE consent.workspace_id=t.workspace_id AND consent.run_id=r.id) AS retry_consents,
                   (SELECT count(*) FROM research_outbox_events o
                    WHERE o.workspace_id=t.workspace_id AND o.run_id=r.id
                      AND o.event_type='research.run.delivery'
                      AND NOT EXISTS (SELECT 1 FROM research_task_events e
                        WHERE e.workspace_id=o.workspace_id AND e.task_id=o.task_id
                          AND e.run_id=o.run_id AND e.event_type='resumed'
                          AND e.payload=jsonb_build_object('event_id',o.id,'delivery_no',o.delivery_no))) AS recovery_attempts,
                   (SELECT max(o.created_at) FROM research_outbox_events o
                    WHERE o.workspace_id=t.workspace_id AND o.run_id=r.id
                      AND o.event_type='research.run.delivery'
                      AND NOT EXISTS (SELECT 1 FROM research_task_events e
                        WHERE e.workspace_id=o.workspace_id AND e.task_id=o.task_id
                          AND e.run_id=o.run_id AND e.event_type='resumed'
                          AND e.payload=jsonb_build_object('event_id',o.id,'delivery_no',o.delivery_no))) AS recovery_last_attempt_at,
                   EXISTS (SELECT 1 FROM research_outbox_events o
                          WHERE o.workspace_id=t.workspace_id AND o.run_id=r.id
                            AND o.event_type='research.run.delivery' AND o.published_at IS NULL) AS recovery_pending
            FROM research_tasks t LEFT JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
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
        and _confirmed_profile_plan(row["retry_input_snapshot"])
    )
    result["failure"] = task_failure_contract(row["status"], row["error_code"])
    return result


def retry_failed_task(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int,
    expected_run_id: UUID,
    request_id: UUID,
) -> dict:
    """Create an immutable child run for an owner-bound, retryable failure."""
    if type(expected_version) is not int or expected_version < 1:
        raise ResearchTaskError("invalid_task_version")
    if not isinstance(expected_run_id, UUID) or not isinstance(request_id, UUID):
        raise ResearchTaskError("invalid_retry_request")

    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("""
            SELECT t.owner_id,t.status,t.current_run_id,t.version,t.cancel_requested,
                   t.pause_requested,t.model_ledger_required AS task_model,
                   r.id AS run_id,r.generation,r.status AS run_status,r.error_code,
                   r.input_snapshot,r.budget,r.graph_version,r.model_ledger_required AS run_model
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id AND r.task_id=t.id
            WHERE t.workspace_id=:workspace AND t.id=:task
            FOR UPDATE OF t,r
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        ).one_or_none()
        if row is None or row.owner_id != identity.actor_id:
            raise ResearchTaskError("task_not_found")

        replay = (
            session.execute(
                text("""
            SELECT payload FROM research_task_events
            WHERE workspace_id=:workspace AND task_id=:task
              AND event_type='retry_scheduled' AND payload->>'request_id'=:request
            ORDER BY seq DESC LIMIT 1
            """),
                {"workspace": identity.workspace_id, "task": task_id, "request": str(request_id)},
            )
            .mappings()
            .one_or_none()
        )
        if replay is not None:
            payload = replay["payload"]
            if payload.get("expected_version") != expected_version or payload.get(
                "parent_run_id"
            ) != str(expected_run_id):
                raise ResearchTaskError("retry_request_conflict")
            return {key: payload[key] for key in ("task_id", "run_id", "generation", "version")}

        if row.version != expected_version:
            raise ResearchTaskError("task_version_conflict")
        if row.current_run_id != expected_run_id or row.run_id != expected_run_id:
            raise ResearchTaskError("task_run_conflict")
        is_v2 = (
            row.input_snapshot.get("schema_version") == "profile-plan-v2"
            or row.graph_version == "research-model-v2"
            or bool(row.task_model)
            or bool(row.run_model)
        )
        if is_v2:
            return _retry_failed_model_task(
                session,
                identity,
                task_id,
                row,
                expected_version=expected_version,
                expected_run_id=expected_run_id,
                request_id=request_id,
            )
        if (
            row.status != "failed"
            or row.run_status != "failed"
            or row.error_code != "worker_lost"
            or row.cancel_requested
            or row.pause_requested
            or row.input_snapshot.get("schema_version") != "profile-plan-v1"
            or row.graph_version != "research-v1"
            or row.task_model
            or row.run_model
            or not _confirmed_profile_plan(row.input_snapshot)
        ):
            raise ResearchTaskError("task_retry_not_allowed")

        unsafe_write = session.scalar(
            text("""
            SELECT EXISTS(SELECT 1 FROM research_reports
                WHERE workspace_id=:workspace AND task_id=:task AND run_id=:run)
                OR EXISTS(SELECT 1 FROM tool_operations WHERE workspace_id=:workspace AND run_id=:run)
                OR EXISTS(SELECT 1 FROM research_outbox_events
                    WHERE workspace_id=:workspace AND run_id=:run AND published_at IS NULL)
            """),
            {"workspace": identity.workspace_id, "task": task_id, "run": expected_run_id},
        )
        if unsafe_write:
            raise ResearchTaskError("task_retry_not_allowed")

        answer_rows = (
            session.execute(
                text("""
            SELECT batch_no,plan_digest,questions_json,answers_json,submitted_request_id,submitted_at
            FROM task_user_questions
            WHERE workspace_id=:workspace AND owner_id=:owner AND task_id=:task AND run_id=:run
            ORDER BY batch_no
            """),
                {
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "task": task_id,
                    "run": expected_run_id,
                },
            )
            .mappings()
            .all()
        )
        if any(answer["submitted_at"] is None for answer in answer_rows):
            raise ResearchTaskError("interaction_answers_required")

        retry_count = session.scalar(
            text("""SELECT count(*) FROM research_task_events
                WHERE workspace_id=:workspace AND task_id=:task AND event_type='retry_scheduled'"""),
            {"workspace": identity.workspace_id, "task": task_id},
        )
        if retry_count >= MAX_MANUAL_RETRIES:
            raise ResearchTaskError("task_retry_limit")

        run_id = uuid4()
        generation = row.generation + 1
        version = row.version + 1
        session.execute(
            text("""INSERT INTO research_runs(
                workspace_id,id,task_id,parent_run_id,generation,status,graph_version,
                model_ledger_required,input_snapshot,budget)
                VALUES(:workspace,:run,:task,:parent,:generation,'queued',:graph_version,
                       :model_required,CAST(:snapshot AS jsonb),CAST(:budget AS jsonb))"""),
            {
                "workspace": identity.workspace_id,
                "run": run_id,
                "task": task_id,
                "parent": expected_run_id,
                "generation": generation,
                "graph_version": row.graph_version,
                "model_required": row.run_model,
                "snapshot": json.dumps(row.input_snapshot, ensure_ascii=False),
                "budget": json.dumps(row.budget, ensure_ascii=False),
            },
        )
        for answer in answer_rows:
            session.execute(
                text("""INSERT INTO task_user_questions(
                    workspace_id,owner_id,task_id,run_id,batch_no,revision,plan_digest,
                    questions_json,answers_json)
                    VALUES(:workspace,:owner,:task,:run,:batch,1,:digest,
                           CAST(:questions AS jsonb),'[]'::jsonb)"""),
                {
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "task": task_id,
                    "run": run_id,
                    "batch": answer["batch_no"],
                    "digest": answer["plan_digest"],
                    "questions": json.dumps(answer["questions_json"], ensure_ascii=False),
                },
            )
            session.execute(
                text("""UPDATE task_user_questions SET answers_json=CAST(:answers AS jsonb),
                    revision=2,submitted_request_id=:request,submitted_at=:submitted,updated_at=now()
                    WHERE workspace_id=:workspace AND run_id=:run AND batch_no=:batch"""),
                {
                    "workspace": identity.workspace_id,
                    "run": run_id,
                    "batch": answer["batch_no"],
                    "answers": json.dumps(answer["answers_json"], ensure_ascii=False),
                    "request": answer["submitted_request_id"],
                    "submitted": answer["submitted_at"],
                },
            )

        if answer_rows:
            from cr_core.research.preparation_context import (
                load_preparation_answers,
                load_preparation_context,
            )

            plan = execution_plan(row.input_snapshot)
            context = load_preparation_context(session, identity, plan)
            load_preparation_answers(session, identity, run_id, context)

        session.execute(
            text("""UPDATE research_tasks SET current_run_id=:run,status='queued',
                cancel_requested=false,pause_requested=false,updated_at=now(),version=:version
                WHERE workspace_id=:workspace AND id=:task AND current_run_id=:parent"""),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "run": run_id,
                "parent": expected_run_id,
                "version": version,
            },
        )
        receipt = {
            "task_id": str(task_id),
            "run_id": str(run_id),
            "generation": generation,
            "version": version,
        }
        payload = {
            **receipt,
            "request_id": str(request_id),
            "expected_version": expected_version,
            "parent_run_id": str(expected_run_id),
        }
        session.execute(
            text("""INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
                SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'retry_scheduled',CAST(:payload AS jsonb)
                FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task"""),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "run": run_id,
                "payload": json.dumps(payload, ensure_ascii=False),
            },
        )
        session.execute(
            text("""INSERT INTO research_outbox_events(id,workspace_id,task_id,run_id,event_type,payload)
                VALUES(:event,:workspace,:task,:run,'research.run',jsonb_build_object(
                    'workspace_id',CAST(:workspace AS uuid),'actor_id',CAST(:owner AS uuid),
                    'task_id',CAST(:task AS uuid),'run_id',CAST(:run AS uuid),
                    'generation',CAST(:generation AS integer)))"""),
            {
                "event": uuid4(),
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "task": task_id,
                "run": run_id,
                "generation": generation,
            },
        )
        return receipt


def _retry_failed_model_task(
    session,
    identity: WorkspaceContext,
    task_id: UUID,
    row,
    *,
    expected_version: int,
    expected_run_id: UUID,
    request_id: UUID,
) -> dict:
    """Copy the parent v2 authorization onto a new run in one SQL transaction."""
    if row.error_code not in MODEL_RETRY_ERROR_CODES:
        raise ResearchTaskError("task_retry_not_allowed")
    if (
        row.status != "failed"
        or row.run_status != "failed"
        or row.input_snapshot.get("schema_version") != "profile-plan-v2"
        or row.graph_version != "research-model-v2"
        or not row.task_model
        or not row.run_model
        or row.cancel_requested
        or row.pause_requested
        or not _confirmed_profile_plan(row.input_snapshot)
    ):
        raise ResearchTaskError("task_retry_not_allowed")
    try:
        receipt = session.execute(
            text("SELECT public.cr_model_retry_task(:task,:version,:run,:request)"),
            {
                "task": task_id,
                "version": expected_version,
                "run": expected_run_id,
                "request": request_id,
            },
        ).scalar_one()
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        diag = getattr(exc.orig, "diag", None)
        message = str(getattr(diag, "message_primary", None) or exc.orig)
        if sqlstate == "P0409":
            raise ResearchTaskError("task_version_conflict") from None
        if sqlstate == "P0404":
            raise ResearchTaskError("task_not_found") from None
        if "model retry limit" in message:
            raise ResearchTaskError("task_retry_limit") from None
        if "model retry answers required" in message:
            raise ResearchTaskError("interaction_answers_required") from None
        if "model retry request conflict" in message:
            raise ResearchTaskError("retry_request_conflict") from None
        raise ResearchTaskError("task_retry_not_allowed") from None
    return {key: receipt[key] for key in ("task_id", "run_id", "generation", "version")}


def _confirmed_profile_plan(snapshot: dict) -> bool:
    if snapshot.get("schema_version") == "profile-plan-v2":
        return snapshot.get("plan", {}).get("status") == "confirmed"
    try:
        return execution_plan(snapshot) is not None
    except ValueError:
        return False


def _guard_profile_owner(session, identity, task_id, *, expected_version: int | None = None):
    if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
        raise ResearchTaskError("invalid_task_version")
    row = session.execute(
        text("""SELECT t.owner_id,t.status,t.version,r.input_snapshot,t.model_ledger_required task_model,
            r.model_ledger_required run_model,r.graph_version FROM research_tasks t
            JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:w AND t.id=:t FOR UPDATE OF t,r"""),
        {"w": identity.workspace_id, "t": task_id},
    ).one_or_none()
    if expected_version is not None:
        # Web controls are always owner-bound, including legacy workspace tasks.
        # The task/run lock holds the version check through the subsequent write.
        if row is None or row.owner_id != identity.actor_id:
            raise ResearchTaskError("task_not_found")
        if row.version != expected_version:
            raise ResearchTaskError("task_version_conflict")
    if (
        row
        and (
            row.input_snapshot.get("schema_version") in {"profile-plan-v1", "profile-plan-v2"}
            or row.task_model
            or row.run_model
            or row.graph_version != "research-v1"
        )
        and row.owner_id != identity.actor_id
    ):
        raise ResearchTaskError("task_not_found")
    return row


def request_cancel(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int | None = None,
) -> None:
    with workspace_session(engine, identity) as session:
        pending = _guard_profile_owner(
            session, identity, task_id, expected_version=expected_version
        )
        if (
            pending
            and pending.status == "waiting_user"
            and pending.input_snapshot.get("schema_version")
            in {"profile-plan-v1", "profile-plan-v2"}
        ):
            raise ResearchTaskError("plan_decision_required")
        count = session.execute(
            text("""
            UPDATE research_tasks SET cancel_requested=true,
                status=CASE WHEN status IN ('queued','paused') THEN 'cancelled' ELSE status END,
                updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task
              AND status NOT IN ('succeeded','partial','failed','cancelled')
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        ).rowcount
        if count == 1:
            session.execute(
                text("""
                UPDATE research_runs SET status='cancelled',finished_at=now(),error_code='task_cancelled'
                WHERE workspace_id=:workspace AND task_id=:task AND status IN ('queued','paused')
                  AND id=(SELECT current_run_id FROM research_tasks
                      WHERE workspace_id=:workspace AND id=:task)
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            )
            session.execute(
                text("""
                INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
                SELECT :workspace,:task,coalesce(max(seq),0)+1,current_run_id,'cancel_requested','{}'::jsonb
                FROM research_task_events e JOIN research_tasks t
                  ON t.workspace_id=e.workspace_id AND t.id=e.task_id
                WHERE e.workspace_id=:workspace AND e.task_id=:task
                GROUP BY current_run_id
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            )
    if count != 1:
        raise ResearchTaskError("task_not_cancellable")


def request_pause(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int | None = None,
) -> None:
    with workspace_session(engine, identity) as session:
        pending = _guard_profile_owner(
            session, identity, task_id, expected_version=expected_version
        )
        row = session.execute(
            text("""
            UPDATE research_tasks SET pause_requested=true,
                status=CASE WHEN status='queued' THEN 'paused' ELSE status END,
                updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task
              AND (status IN ('queued','running') OR (status='retry_wait' AND :model_retry_wait))
              AND NOT cancel_requested
            RETURNING current_run_id,status
            """),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "model_retry_wait": bool(
                    pending and pending.input_snapshot.get("schema_version") == "profile-plan-v2"
                ),
            },
        ).one_or_none()
        if row is not None:
            if row.status == "paused":
                session.execute(
                    text("""
                    UPDATE research_runs SET status='paused',finished_at=now(),error_code='task_paused'
                    WHERE workspace_id=:workspace AND id=:run AND status='queued'
                    """),
                    {"workspace": identity.workspace_id, "run": row.current_run_id},
                )
            session.execute(
                text("""
                INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
                SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'pause_requested','{}'::jsonb
                FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
                """),
                {"workspace": identity.workspace_id, "task": task_id, "run": row.current_run_id},
            )
    if row is None:
        raise ResearchTaskError("task_not_pausable")


def close_unrecoverable_task(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int,
) -> None:
    """Move a reconciling task with an UNKNOWN model call to the failed terminal state.

    Reconciling means the model call's outcome cannot be recovered: the budget is
    blocked and no publication exists. Without this exit the task would stay in
    that state forever. The usage hold and operation row are intentionally left
    untouched because the real cost is unknown.
    """
    with workspace_session(engine, identity) as session:
        task = _guard_profile_owner(session, identity, task_id, expected_version=expected_version)
        if task is None or task.status != "reconciling":
            raise ResearchTaskError("task_not_closable")
        run = session.execute(
            text("""SELECT r.id,r.status,o.id operation_id,o.status operation_status
                FROM research_runs r
                LEFT JOIN tool_operations o
                  ON o.workspace_id=r.workspace_id AND o.run_id=r.id
                WHERE r.workspace_id=:workspace AND r.task_id=:task
                  AND r.id=(SELECT current_run_id FROM research_tasks
                      WHERE workspace_id=:workspace AND id=:task)
                FOR UPDATE OF r"""),
            {"workspace": identity.workspace_id, "task": task_id},
        ).one_or_none()
        if run is None or run.status != "reconciling" or run.operation_status != "UNKNOWN":
            raise ResearchTaskError("task_not_closable")
        if session.execute(
            text("""SELECT 1 FROM model_report_publications
                WHERE workspace_id=:workspace AND task_id=:task"""),
            {"workspace": identity.workspace_id, "task": task_id},
        ).first():
            raise ResearchTaskError("task_not_closable")
        closed = session.execute(
            text("""UPDATE research_tasks SET status='failed',updated_at=now(),version=version+1
                WHERE workspace_id=:workspace AND id=:task
                  AND status='reconciling' AND version=:version
                RETURNING version"""),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "version": expected_version,
            },
        ).one_or_none()
        if closed is None:
            raise ResearchTaskError("task_version_conflict")
        session.execute(
            text("""UPDATE research_runs SET status='failed',finished_at=now()
                WHERE workspace_id=:workspace AND id=:run AND status='reconciling'"""),
            {"workspace": identity.workspace_id, "run": run.id},
        )
        session.execute(
            text("""INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
                SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'model_run_closed',
                    jsonb_build_object('task_id',:task,'run_id',:run,'operation_id',:operation)
                FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task"""),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "run": run.id,
                "operation": run.operation_id,
            },
        )


def remove_failed_task(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    expected_version: int,
) -> None:
    """Hide a terminal failed/cancelled task from the catalog; history stays intact.

    Only the owner may remove a task, and only after it reached a terminal
    failed or cancelled state. Runs, events, budgets and operations are never
    deleted, so audit and cost records survive the removal.
    """
    with workspace_session(engine, identity) as session:
        task = _guard_profile_owner(session, identity, task_id, expected_version=expected_version)
        if task is None or task.status not in {"failed", "cancelled"}:
            raise ResearchTaskError("task_not_removable")
        removed = session.execute(
            text("""UPDATE research_tasks SET removed_at=now(),updated_at=now(),version=version+1
                WHERE workspace_id=:workspace AND id=:task
                  AND status IN ('failed','cancelled') AND version=:version
                  AND removed_at IS NULL
                RETURNING version"""),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "version": expected_version,
            },
        ).one_or_none()
        if removed is None:
            raise ResearchTaskError("task_version_conflict")
        session.execute(
            text("""INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
                SELECT :workspace,:task,coalesce(max(seq),0)+1,NULL,'task_removed',
                    jsonb_build_object('task_id',:task)
                FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task"""),
            {"workspace": identity.workspace_id, "task": task_id},
        )


def close_abandoned_reconciling_tasks(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    limit: int = 20,
    grace_seconds: int = RECONCILING_AUTO_CLOSE_AFTER_SECONDS,
) -> int:
    """Close reconciling tasks whose UNKNOWN model call can never be resumed.

    A reconciling run means the model call's outcome is unknown. When it also
    has no publication, no live lease and the grace period has elapsed, no
    later step can turn it into a report, so leaving it open only leaves the
    task list permanently stuck. The sweep reuses the same terminal transition
    as the manual close endpoint, so the audit event and run state stay
    identical no matter who ends the task.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_reconciling_scan_limit")
    if type(grace_seconds) is not int or grace_seconds < 0:
        raise ResearchTaskError("invalid_reconciling_grace")
    with workspace_session(engine, identity, read_only=True) as session:
        candidates = (
            session.execute(
                text(
                    """SELECT t.id task_id,t.version task_version
                    FROM research_tasks t
                    JOIN research_runs r
                      ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                    JOIN tool_operations o
                      ON o.workspace_id=r.workspace_id AND o.run_id=r.id
                    WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                      AND t.status='reconciling' AND r.status='reconciling'
                      AND o.status='UNKNOWN'
                      AND NOT t.pause_requested AND NOT t.cancel_requested
                      AND coalesce(r.started_at,r.created_at)
                          <= now() - (CAST(:grace AS integer) * interval '1 second')
                      AND NOT EXISTS (SELECT 1 FROM model_report_publications p
                          WHERE p.workspace_id=t.workspace_id AND p.task_id=t.id)
                    ORDER BY coalesce(r.started_at,r.created_at),t.id
                    LIMIT :limit"""
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "grace": grace_seconds,
                    "limit": limit,
                },
            )
            .mappings()
            .all()
        )
    closed = 0
    for candidate in candidates:
        try:
            close_unrecoverable_task(
                engine,
                identity,
                candidate["task_id"],
                expected_version=candidate["task_version"],
            )
        except ResearchTaskError:
            # The task moved between the scan and the write (resumed, closed by
            # the user, or superseded). Skipping keeps the sweep idempotent.
            continue
        closed += 1
    return closed


def close_orphaned_initial_outbox(
    engine: Engine, identity: WorkspaceContext, *, limit: int = 20
) -> int:
    """Retire initial run messages whose task and run are already terminal.

    A run can fail before its ``research.run`` message is ever claimed (for
    example, source publication fails while the task is still being created).
    ``claim_outbox`` only selects queued/running work, so that row would stay
    unpublished forever, keep the operations page reporting pending delivery,
    and make the retry guard see an outbox message that can never be sent.
    Retiring it records the terminal outcome without sending anything.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_outbox_scan_limit")
    with workspace_session(engine, identity) as session:
        retired = session.execute(
            text(
                """UPDATE research_outbox_events o SET
                       published_at=now(),claim_owner=NULL,claim_until=NULL
                   WHERE o.workspace_id=:workspace AND o.id IN (
                       SELECT candidate.id FROM research_outbox_events candidate
                       JOIN research_tasks t
                         ON t.workspace_id=candidate.workspace_id AND t.id=candidate.task_id
                       JOIN research_runs r
                         ON r.workspace_id=candidate.workspace_id AND r.id=candidate.run_id
                       WHERE candidate.workspace_id=:workspace AND t.owner_id=:actor
                         AND candidate.event_type='research.run'
                         AND candidate.delivery_no=0 AND candidate.resume_no=0
                         AND candidate.published_at IS NULL
                         AND (candidate.claim_until IS NULL OR candidate.claim_until<now())
                         AND t.status IN ('failed','cancelled')
                         AND r.status IN ('failed','cancelled')
                         AND NOT EXISTS (SELECT 1 FROM research_reports report
                             WHERE report.workspace_id=candidate.workspace_id
                               AND report.run_id=candidate.run_id)
                         AND NOT EXISTS (SELECT 1 FROM research_outbox_events newer
                             WHERE newer.workspace_id=candidate.workspace_id
                               AND newer.run_id=candidate.run_id
                               AND (newer.delivery_no>0 OR newer.resume_no>0))
                       ORDER BY candidate.created_at,candidate.id
                       LIMIT :limit FOR UPDATE SKIP LOCKED)
                   RETURNING o.id"""
            ),
            {"workspace": identity.workspace_id, "actor": identity.actor_id, "limit": limit},
        ).all()
        return len(retired)


def classify_abandoned_started_operations(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    limit: int = 20,
) -> int:
    """Classify STARTED sends left behind by an already terminal task.

    Older builds could commit a failed task before its STARTED operation was
    classified. No worker can finish that operation once the task is terminal,
    so the only truthful outcome is UNKNOWN: the hold stays, and no retry is
    offered. The sweep is bounded and owner-scoped.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_started_scan_limit")
    with workspace_session(engine, identity, read_only=True) as session:
        candidates = (
            session.execute(
                text("""
                SELECT o.id operation_id,a.owner attempt_owner,a.fencing_token attempt_fence
                FROM tool_operations o
                JOIN tool_attempts a ON a.workspace_id=o.workspace_id
                  AND a.operation_id=o.id AND a.attempt_no=1
                JOIN research_runs r ON r.workspace_id=o.workspace_id AND r.id=o.run_id
                JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
                WHERE o.workspace_id=:workspace AND t.owner_id=:actor
                  AND o.status='STARTED'
                  AND r.status IN ('failed','cancelled','paused')
                  AND t.status IN ('failed','cancelled','paused')
                  AND a.network_deadline<=clock_timestamp()
                ORDER BY a.network_deadline,o.id LIMIT :limit
                """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "limit": limit,
                },
            )
            .mappings()
            .all()
        )
    classified = 0
    for candidate in candidates:
        try:
            with workspace_session(engine, identity) as session:
                session.execute(
                    text(
                        "SELECT cr_model_unknown_operation("
                        ":operation,:owner,:fence,'model_result_unknown')"
                    ),
                    {
                        "operation": candidate["operation_id"],
                        "owner": candidate["attempt_owner"],
                        "fence": candidate["attempt_fence"],
                    },
                )
        except DBAPIError as exc:
            # Another classifier settled this row after the scan. The terminal
            # outcome is already recorded, so skipping keeps the sweep idempotent.
            if _model_unknown_denied(exc):
                continue
            raise
        classified += 1
    return classified


def resume_task(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    *,
    resume_key: str | None = None,
    expected_version: int | None = None,
) -> None:
    if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
        raise ResearchTaskError("invalid_task_version")
    with workspace_session(engine, identity) as session:
        recovery = session.execute(
            text(
                "SELECT t.current_run_id,t.owner_id,t.status,r.input_snapshot FROM research_tasks t "
                "JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id "
                "WHERE t.workspace_id=:w AND t.id=:t"
            ),
            {"w": identity.workspace_id, "t": task_id},
        ).one_or_none()
    if (
        recovery
        and (recovery.status == "retry_wait" or resume_key is not None)
        and recovery.input_snapshot.get("schema_version") == "profile-plan-v2"
    ):
        if recovery.owner_id != identity.actor_id:
            raise ResearchTaskError("task_not_found")
        if resume_key is None:
            raise ResearchTaskError("resume_key_required")
        from cr_core.research.model_resume import resume_model_publish

        if expected_version is not None:
            raise ResearchTaskError("model_recovery_required")
        resume_model_publish(engine, identity, task_id, recovery.current_run_id, resume_key)
        return
    with workspace_session(engine, identity) as session:
        current = _guard_profile_owner(
            session, identity, task_id, expected_version=expected_version
        )
        if expected_version is not None:
            if (
                current.input_snapshot.get("schema_version") == "profile-plan-v2"
                or current.graph_version != "research-v1"
                or current.task_model
                or current.run_model
            ):
                raise ResearchTaskError("model_recovery_required")
            if current.status != "paused":
                raise ResearchTaskError("task_not_resumable")
        row = session.execute(
            text("""
            SELECT t.current_run_id,t.owner_id,r.input_snapshot,t.model_ledger_required task_model,
                r.model_ledger_required run_model,r.graph_version,r.generation
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task
              AND t.status IN ('paused','waiting_user','retry_wait') FOR UPDATE OF t,r
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        ).one_or_none()
        if row is None:
            raise ResearchTaskError("task_not_resumable")
        if row.owner_id != identity.actor_id:
            # New deliveries are owner-bound by the database. Reject before
            # state writes rather than leaking an integrity error for legacy runs.
            raise ResearchTaskError("task_not_found")
        pending_answers = session.scalar(
            text("""SELECT EXISTS(SELECT 1 FROM task_user_questions
                WHERE workspace_id=:w AND run_id=:r AND submitted_at IS NULL)"""),
            {"w": identity.workspace_id, "r": row.current_run_id},
        )
        if pending_answers:
            raise ResearchTaskError("interaction_answers_required")
        if row.input_snapshot.get("schema_version") == "profile-plan-v2":
            # Read inside the current transaction: a nested session would need a
            # second pooled connection while this transaction holds row locks.
            operation = session.execute(
                text(
                    """
                    SELECT status FROM tool_operations
                    WHERE workspace_id=:workspace AND run_id=:run
                    """
                ),
                {"workspace": identity.workspace_id, "run": row.current_run_id},
            ).scalar_one_or_none()
            if operation in {"STARTED", "UNKNOWN"}:
                raise ResearchTaskError("model_result_unknown")
        if row.input_snapshot.get("schema_version") != "profile-plan-v2":
            try:
                execution_plan(row.input_snapshot)
            except ValueError:
                raise ResearchTaskError("plan_not_confirmed") from None
        elif row.input_snapshot.get("plan", {}).get("status") != "confirmed":
            raise ResearchTaskError("plan_not_confirmed")
        session.execute(
            text("""
            UPDATE research_runs SET status='queued',lease_owner=NULL,lease_until=NULL,
                finished_at=NULL,error_code=NULL
            WHERE workspace_id=:workspace AND id=:run AND status IN ('paused','waiting_user','retry_wait')
            """),
            {"workspace": identity.workspace_id, "run": row.current_run_id},
        )
        session.execute(
            text("""
            UPDATE research_tasks SET status='queued',pause_requested=false,cancel_requested=false,
                updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        )
        resumed_payload = {}
        if row.input_snapshot.get("schema_version") != "profile-plan-v2":
            event_id, delivery_no = _append_research_delivery(
                session, identity, task_id, row.current_run_id, row.generation
            )
            resumed_payload = {"event_id": str(event_id), "delivery_no": delivery_no}
        session.execute(
            text("""
            INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'resumed',CAST(:payload AS jsonb)
            FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
            """),
            {
                "workspace": identity.workspace_id,
                "task": task_id,
                "run": row.current_run_id,
                "payload": json.dumps(resumed_payload),
            },
        )


def fail_expired_run(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    *,
    expected_task_id: UUID | None = None,
    expected_generation: int | None = None,
    expected_resume_no: int | None = None,
    expected_delivery_no: int | None = None,
) -> bool:
    """Close a lost worker's run after bounded Celery redelivery is exhausted."""
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("""
            SELECT t.id,t.cancel_requested,t.pause_requested,t.model_ledger_required task_model,
                r.model_ledger_required run_model,r.graph_version,r.input_snapshot,r.generation,r.resume_no,
                o.id operation_id,o.status operation_status,a.owner attempt_owner,
                a.fencing_token attempt_fence,a.network_deadline
            FROM research_runs r
            JOIN research_tasks t ON t.workspace_id=r.workspace_id AND t.id=r.task_id
            LEFT JOIN tool_operations o ON o.workspace_id=r.workspace_id AND o.run_id=r.id
            LEFT JOIN tool_attempts a ON a.workspace_id=o.workspace_id
                AND a.operation_id=o.id AND a.attempt_no=1
            WHERE r.workspace_id=:workspace AND r.id=:run AND t.current_run_id=r.id
              AND t.owner_id=:actor AND t.id=coalesce(CAST(:task AS uuid),t.id)
              AND r.status='running' AND r.lease_until<=now() FOR UPDATE OF t,r
            """),
            {
                "workspace": identity.workspace_id,
                "run": run_id,
                "actor": identity.actor_id,
                "task": expected_task_id,
            },
        ).one_or_none()
        if row is None:
            return False
        if (expected_generation is not None and row.generation != expected_generation) or (
            expected_resume_no is not None and row.resume_no != expected_resume_no
        ):
            return False
        if expected_delivery_no is not None:
            latest_delivery_no = session.execute(
                text(
                    "SELECT coalesce(max(delivery_no),0) FROM research_outbox_events "
                    "WHERE workspace_id=:workspace AND run_id=:run "
                    "AND event_type='research.run.delivery'"
                ),
                {"workspace": identity.workspace_id, "run": run_id},
            ).scalar_one()
            if latest_delivery_no != expected_delivery_no:
                return False
        if row.input_snapshot.get("schema_version") == "profile-plan-v2":
            if row.operation_status == "STARTED":
                if (
                    row.network_deadline is None
                    or row.network_deadline
                    > session.execute(text("SELECT clock_timestamp()")).scalar_one()
                ):
                    return False
                session.execute(
                    text(
                        """
                    SELECT cr_model_unknown_operation(:operation,:owner,:fence,'model_result_unknown')
                    """
                    ),
                    {
                        "operation": row.operation_id,
                        "owner": row.attempt_owner,
                        "fence": row.attempt_fence,
                    },
                )
                return True
            # A completed operation is recoverable by the v2 executor. Keep its
            # result and hold untouched; the next worker may publish it.
            if row.operation_status in {"SUCCEEDED", "UNKNOWN", "FAILED"}:
                return False
        status = (
            "cancelled" if row.cancel_requested else ("paused" if row.pause_requested else "failed")
        )
        code = (
            "task_cancelled"
            if row.cancel_requested
            else ("task_paused" if row.pause_requested else "worker_lost")
        )
        session.execute(
            text("""
            UPDATE research_runs SET status=:status,lease_owner=NULL,lease_until=NULL,
                finished_at=now(),error_code=:error
            WHERE workspace_id=:workspace AND id=:run AND status='running' AND lease_until<=now()
            """),
            {"workspace": identity.workspace_id, "run": run_id, "status": status, "error": code},
        )
        session.execute(
            text("""
            UPDATE research_tasks SET status=:status,updated_at=now(),version=version+1
            WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run
            """),
            {"workspace": identity.workspace_id, "task": row.id, "run": run_id, "status": status},
        )
        session.execute(
            text("""
            INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,:status,
                   jsonb_build_object('error_code',CAST(:error AS text))
            FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
            """),
            {
                "workspace": identity.workspace_id,
                "task": row.id,
                "run": run_id,
                "status": status,
                "error": code,
            },
        )
    return True


def require_deterministic_run(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> None:
    """Reject unsupported/model-marked runs before constructing external clients."""
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("""
            SELECT t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                r.graph_version,r.input_snapshot
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task AND r.id=:run
            """),
            {"workspace": identity.workspace_id, "task": lease.task_id, "run": lease.run_id},
        ).one_or_none()
    if row is None:
        raise FencedRunError()
    if _is_model_v2(row) or row.graph_version != "research-v1":
        raise ResearchTaskError("model_workflow_not_enabled")


def is_model_v2_run(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> bool:
    """Return whether the claimed run is the explicitly supported v2 workflow."""
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text(
                """
            SELECT t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                r.graph_version,r.input_snapshot
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task AND r.id=:run
            """
            ),
            {"workspace": identity.workspace_id, "task": lease.task_id, "run": lease.run_id},
        ).one_or_none()
    if row is None:
        raise FencedRunError()
    return _supports_model_v2(row)


def assert_run_continues(
    engine: Engine, identity: WorkspaceContext, lease: RunLease, started_at: float
) -> None:
    import time

    if time.monotonic() - started_at > lease.budget.get("timeout_seconds", 1200):
        raise ResearchTaskError("task_timeout")
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("""
            SELECT t.cancel_requested,t.pause_requested,r.lease_owner,r.fencing_token,r.lease_until,
                t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                r.graph_version,r.input_snapshot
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
        renewed = None
        if (
            row is not None
            and row.lease_owner == lease.owner
            and row.fencing_token == lease.fencing_token
        ):
            # Never shorten an existing lease: the model ledger requires the
            # lease to outlive the consent's network deadline plus a margin.
            # A fixed 5-minute renewal silently broke every 300 s model run.
            renewed = session.execute(
                text("""
                UPDATE research_runs SET lease_until=GREATEST(
                    lease_until,
                    now()+(CAST(:seconds AS integer) * interval '1 second'))
                WHERE workspace_id=:workspace AND id=:run AND status='running'
                  AND lease_owner=:owner AND fencing_token=:token AND lease_until>now()
                """),
                {
                    "workspace": identity.workspace_id,
                    "run": lease.run_id,
                    "owner": lease.owner,
                    "token": lease.fencing_token,
                    "seconds": max(300, _model_lease_seconds(session, identity, lease.run_id)),
                },
            ).rowcount
    if row is None or row.lease_owner != lease.owner or row.fencing_token != lease.fencing_token:
        raise FencedRunError()
    if row.cancel_requested:
        raise ResearchTaskError("task_cancelled")
    if row.pause_requested:
        raise ResearchTaskError("task_paused")
    if renewed != 1:
        raise FencedRunError()


def claim_outbox(
    engine: Engine, identity: WorkspaceContext, owner: str, *, lease_seconds: int = 30
) -> OutboxClaim | None:
    if not owner or len(owner) > 128:
        raise ResearchTaskError("invalid_dispatcher")
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text(
                    """
            SELECT id,task_id,run_id,payload,resume_no,delivery_no FROM research_outbox_events
            WHERE workspace_id=:workspace
              AND EXISTS (SELECT 1 FROM research_tasks owner_task
                  WHERE owner_task.workspace_id=research_outbox_events.workspace_id
                    AND owner_task.id=research_outbox_events.task_id
                    AND owner_task.owner_id=:actor
                    AND (owner_task.status IN ('queued','running')
                         OR (owner_task.status='retry_wait'
                             AND research_outbox_events.event_type='research.run'
                             AND owner_task.current_run_id=research_outbox_events.run_id
                             AND EXISTS (SELECT 1 FROM research_runs retry_run
                                 WHERE retry_run.workspace_id=research_outbox_events.workspace_id
                                   AND retry_run.id=research_outbox_events.run_id
                                   AND retry_run.status='retry_wait'
                                   AND retry_run.graph_version='research-model-v2'
                                   AND retry_run.input_snapshot->>'schema_version'='profile-plan-v2')))
                    AND NOT owner_task.pause_requested
                    AND NOT owner_task.cancel_requested)
              AND ((published_at IS NULL
                    AND (claim_until IS NULL OR claim_until < now())
                    AND next_attempt_at <= now()
                    AND (event_type<>'research.run' OR """
                    + SUPERSEDED_INITIAL_MESSAGE_PREDICATE
                    + """)
                    AND (event_type<>'research.run.delivery' OR EXISTS (
                  SELECT 1 FROM research_tasks t JOIN research_runs r
                    ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                  WHERE t.workspace_id=research_outbox_events.workspace_id
                    AND t.id=research_outbox_events.task_id AND r.id=research_outbox_events.run_id
                    AND t.owner_id=:actor AND NOT t.pause_requested AND NOT t.cancel_requested
                    AND t.status=r.status
                    AND (r.status='queued' OR (r.status='running'
                        AND r.lease_until<=now()-interval '30 seconds'))
                    AND NOT EXISTS (SELECT 1 FROM research_outbox_events newer
                        WHERE newer.workspace_id=r.workspace_id AND newer.run_id=r.id
                          AND newer.delivery_no>research_outbox_events.delivery_no))))
                OR ("""
                    + LOST_MODEL_MESSAGE_PREDICATE
                    + """))
            ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
            """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        updated = (
            session.execute(
                text(
                    """
            UPDATE research_outbox_events
            SET claim_owner=:owner,claim_until=now()+(:seconds * interval '1 second'),attempts=attempts+1
            WHERE workspace_id=:workspace AND id=:event
              AND (published_at IS NULL
                   AND (claim_until IS NULL OR claim_until < now())
                   AND next_attempt_at <= now()
                   AND (event_type<>'research.run' OR """
                    + SUPERSEDED_INITIAL_MESSAGE_PREDICATE
                    + """)
                   OR ("""
                    + LOST_MODEL_MESSAGE_PREDICATE
                    + """))
            RETURNING id,task_id,run_id,payload,resume_no,delivery_no
            """
                ),
                {
                    "workspace": identity.workspace_id,
                    "event": row["id"],
                    "owner": owner,
                    "seconds": lease_seconds,
                    "actor": identity.actor_id,
                    "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
                },
            )
            .mappings()
            .one()
        )
    return OutboxClaim(
        updated["id"],
        updated["run_id"],
        updated["task_id"],
        updated["payload"],
        updated["resume_no"],
        updated["delivery_no"],
    )


def schedule_expired_research_deliveries(
    engine: Engine, identity: WorkspaceContext, *, limit: int = 20
) -> int:
    """Append recovery messages for expired, non-model research-v1 runs."""
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ResearchTaskError("invalid_delivery_scan_limit")
    scheduled = 0
    eligible = """
                SELECT t.id task_id,t.current_run_id run_id,t.owner_id,r.generation,r.status run_status,
                    (SELECT count(*)
                     FROM research_outbox_events o
                     WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                       AND o.event_type='research.run.delivery'
                       AND NOT EXISTS (SELECT 1 FROM research_task_events e
                           WHERE e.workspace_id=o.workspace_id AND e.task_id=o.task_id
                             AND e.run_id=o.run_id AND e.event_type='resumed'
                             AND e.payload=jsonb_build_object(
                                 'event_id',o.id,'delivery_no',o.delivery_no))) automatic_deliveries
                FROM research_tasks t JOIN research_runs r
                  ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                  AND ((t.status='running' AND r.status='running'
                        AND r.lease_until<=now()-interval '30 seconds')
                    OR (t.status='queued' AND r.status='queued'))
                  AND NOT t.pause_requested AND NOT t.cancel_requested
                  AND NOT t.model_ledger_required AND NOT r.model_ledger_required
                  AND r.graph_version='research-v1' AND r.resume_no=0
                  AND r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
                  AND (r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v1'
                    OR r.input_snapshot->'plan'->>'status'='confirmed')
                  AND NOT EXISTS (SELECT 1 FROM public.tool_operations o
                      WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id)
                  AND (SELECT CASE WHEN o.task_id=t.id AND o.resume_no=r.resume_no
                        AND o.payload=(jsonb_build_object('workspace_id',t.workspace_id,
                            'actor_id',t.owner_id,'task_id',t.id,'run_id',r.id,
                            'generation',r.generation) || CASE
                            WHEN o.event_type='research.run.delivery'
                            THEN jsonb_build_object('delivery_no',o.delivery_no)
                            ELSE '{}'::jsonb END) THEN o.published_at END
                      FROM public.research_outbox_events o
                      WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                        AND o.event_type IN ('research.run','research.run.delivery')
                      ORDER BY o.delivery_no DESC LIMIT 1)<=now()-interval '5 minutes'
                  AND NOT EXISTS (SELECT 1 FROM public.research_outbox_events o
                      WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                        AND o.event_type='research.run.delivery' AND o.published_at IS NULL)
                  AND NOT EXISTS (SELECT 1 FROM public.research_task_events e
                      WHERE e.workspace_id=t.workspace_id AND e.task_id=t.id
                        AND e.run_id=r.id AND e.event_type='research_delivery_scheduled'
                        AND e.created_at>now()-interval '5 minutes')
                """
    params = {"workspace": identity.workspace_id, "actor": identity.actor_id, "limit": limit}
    # Discovery never retains batch-long locks; each candidate is rechecked below.
    with workspace_session(engine, identity, read_only=True) as session:
        candidates = (
            session.execute(text(eligible + " ORDER BY r.lease_until,t.id LIMIT :limit"), params)
            .mappings()
            .all()
        )
    for candidate in candidates:
        with workspace_session(engine, identity) as session:
            params.update(task=candidate["task_id"], run=candidate["run_id"])
            task = session.execute(
                text(
                    "SELECT current_run_id FROM research_tasks WHERE workspace_id=:workspace "
                    "AND id=:task AND owner_id=:actor FOR UPDATE SKIP LOCKED"
                ),
                params,
            ).one_or_none()
            if task is None or task.current_run_id != candidate["run_id"]:
                continue
            run = session.execute(
                text(
                    "SELECT id FROM research_runs WHERE workspace_id=:workspace AND id=:run "
                    "FOR UPDATE SKIP LOCKED"
                ),
                params,
            ).one_or_none()
            if run is None:
                continue
            latest = session.execute(
                text(
                    "SELECT id FROM research_outbox_events WHERE workspace_id=:workspace "
                    "AND id=(SELECT id FROM research_outbox_events WHERE workspace_id=:workspace "
                    "AND run_id=:run AND event_type IN ('research.run','research.run.delivery') "
                    "ORDER BY delivery_no DESC LIMIT 1) FOR UPDATE SKIP LOCKED"
                ),
                params,
            ).one_or_none()
            if latest is None:
                continue
            row = (
                session.execute(text(eligible + " AND t.id=:task AND r.id=:run"), params)
                .mappings()
                .one_or_none()
            )
            if row is None:
                continue
            if row["automatic_deliveries"] >= MAX_RECOVERY_DELIVERIES:
                closed = session.execute(
                    text(
                        "UPDATE research_runs SET status='failed',lease_owner=NULL,lease_until=NULL,"
                        "finished_at=now(),error_code='worker_lost' WHERE workspace_id=:workspace "
                        "AND id=:run AND status=:status "
                        "AND (:status='queued' OR lease_until<=now())"
                    ),
                    {
                        "workspace": identity.workspace_id,
                        "run": row["run_id"],
                        "status": row["run_status"],
                    },
                ).rowcount
                if closed != 1:
                    continue
                session.execute(
                    text(
                        "UPDATE research_tasks SET status='failed',updated_at=now(),version=version+1 "
                        "WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run"
                    ),
                    {
                        "workspace": identity.workspace_id,
                        "task": row["task_id"],
                        "run": row["run_id"],
                    },
                )
                session.execute(
                    text(
                        "INSERT INTO research_task_events"
                        "(workspace_id,task_id,seq,run_id,event_type,payload) "
                        "SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'failed',"
                        "jsonb_build_object('error_code','worker_lost') "
                        "FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task"
                    ),
                    {
                        "workspace": identity.workspace_id,
                        "task": row["task_id"],
                        "run": row["run_id"],
                    },
                )
                scheduled += 1
                continue
            _append_research_delivery(
                session, identity, row["task_id"], row["run_id"], row["generation"]
            )
            scheduled += 1
    return scheduled


def _append_research_delivery(
    session: Session, identity: WorkspaceContext, task_id: UUID, run_id: UUID, generation: int
) -> tuple[UUID, int]:
    """Caller holds task/run locks; paired audit and Outbox commit together."""
    delivery_no = session.execute(
        text(
            "SELECT coalesce(max(delivery_no),0)+1 FROM research_outbox_events "
            "WHERE workspace_id=:workspace AND run_id=:run "
            "AND event_type='research.run.delivery'"
        ),
        {"workspace": identity.workspace_id, "run": run_id},
    ).scalar_one()
    event_id = uuid4()
    session.execute(
        text(
            """
            INSERT INTO research_task_events
                (workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,
                'research_delivery_scheduled',
                jsonb_build_object('event_id',:event,'delivery_no',:delivery)
            FROM research_task_events
            WHERE workspace_id=:workspace AND task_id=:task
            """
        ),
        {
            "workspace": identity.workspace_id,
            "task": task_id,
            "run": run_id,
            "event": event_id,
            "delivery": delivery_no,
        },
    )
    session.execute(
        text(
            """
            INSERT INTO research_outbox_events
                (id,workspace_id,task_id,run_id,event_type,payload,delivery_no)
            VALUES (:event,:workspace,:task,:run,'research.run.delivery',
                jsonb_build_object('workspace_id',:workspace,'actor_id',:actor,
                    'task_id',:task,'run_id',:run,'generation',:generation,
                    'delivery_no',:delivery),:delivery)
            """
        ),
        {
            "event": event_id,
            "workspace": identity.workspace_id,
            "actor": identity.actor_id,
            "task": task_id,
            "run": run_id,
            "generation": generation,
            "delivery": delivery_no,
        },
    )
    return event_id, delivery_no


def submit_outbox(engine: Engine, identity: WorkspaceContext, event_id: UUID, owner: str) -> None:
    with workspace_session(engine, identity) as session:
        count = session.execute(
            text("""
            UPDATE research_outbox_events SET
                published_at=coalesce(published_at,now()),
                claim_owner=NULL,claim_until=NULL
            WHERE workspace_id=:workspace AND id=:event AND claim_owner=:owner
              AND (published_at IS NULL
                   OR published_at<=now()-make_interval(secs=>:lost_after))
            """),
            {
                "workspace": identity.workspace_id,
                "event": event_id,
                "owner": owner,
                "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
            },
        ).rowcount
    if count != 1:
        raise ResearchTaskError("outbox_claim_lost")


def release_outbox(engine: Engine, identity: WorkspaceContext, event_id: UUID, owner: str) -> None:
    with workspace_session(engine, identity) as session:
        session.execute(
            text("""
            UPDATE research_outbox_events
            SET claim_owner=NULL,claim_until=NULL,next_attempt_at=now()+interval '5 seconds'
            WHERE workspace_id=:workspace AND id=:event AND claim_owner=:owner
              AND (published_at IS NULL
                   OR published_at<=now()-make_interval(secs=>:lost_after))
            """),
            {
                "workspace": identity.workspace_id,
                "event": event_id,
                "owner": owner,
                "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
            },
        )


def _research_delivery_send_allowed(
    engine: Engine, identity: WorkspaceContext, claim: OutboxClaim, owner: str
) -> bool:
    # A final authorization point, not an atomic DB/broker transaction. A control
    # committed after this point is still enforced by the worker's claim/fence.
    with workspace_session(engine, identity) as session:
        params = {
            "workspace": identity.workspace_id,
            "actor": identity.actor_id,
            "task": claim.task_id,
            "run": claim.run_id,
            "event": claim.event_id,
            "owner": owner,
        }
        task = session.execute(
            text(
                "SELECT current_run_id,status,pause_requested,cancel_requested,"
                "model_ledger_required FROM research_tasks WHERE workspace_id=:workspace "
                "AND id=:task AND owner_id=:actor FOR UPDATE"
            ),
            params,
        ).one_or_none()
        if task is None or task.current_run_id != claim.run_id:
            return False
        run = session.execute(
            text(
                "SELECT status,generation,resume_no,input_snapshot,graph_version,"
                "model_ledger_required,lease_until<=now()-interval '30 seconds' expired "
                "FROM research_runs WHERE workspace_id=:workspace AND id=:run FOR UPDATE"
            ),
            params,
        ).one_or_none()
        outbox = session.execute(
            text(
                "SELECT payload,delivery_no,resume_no,published_at,claim_owner,"
                "claim_until>now() valid FROM research_outbox_events "
                "WHERE workspace_id=:workspace AND id=:event AND task_id=:task "
                "AND run_id=:run AND event_type='research.run.delivery' FOR UPDATE"
            ),
            params,
        ).one_or_none()
        if (
            run is None
            or outbox is None
            or task.pause_requested
            or task.cancel_requested
            or task.model_ledger_required
            or run.model_ledger_required
            or run.graph_version != "research-v1"
            or run.resume_no != 0
            or task.status != run.status
            or not (run.status == "queued" or (run.status == "running" and run.expired))
            or outbox.published_at is not None
            or outbox.claim_owner != owner
            or not outbox.valid
        ):
            return False
        try:
            execution_plan(run.input_snapshot)
        except ValueError:
            return False
        expected = {
            "workspace_id": str(identity.workspace_id),
            "actor_id": str(identity.actor_id),
            "task_id": str(claim.task_id),
            "run_id": str(claim.run_id),
            "generation": run.generation,
            "delivery_no": outbox.delivery_no,
        }
        if (
            outbox.payload != expected
            or claim.payload != expected
            or claim.delivery_no != outbox.delivery_no
            or claim.resume_no != run.resume_no
            or outbox.resume_no != run.resume_no
        ):
            return False
        return session.execute(
            text(
                "SELECT NOT EXISTS (SELECT 1 FROM research_outbox_events "
                "WHERE workspace_id=:workspace AND run_id=:run AND delivery_no>:delivery) "
                "AND NOT EXISTS (SELECT 1 FROM tool_operations "
                "WHERE workspace_id=:workspace AND run_id=:run) "
                "AND EXISTS (SELECT 1 FROM research_task_events "
                "WHERE workspace_id=:workspace AND task_id=:task AND run_id=:run "
                "AND event_type IN ('research_delivery_scheduled','resumed') "
                "AND payload=jsonb_build_object('event_id',:event,'delivery_no',:delivery))"
            ),
            {**params, "delivery": outbox.delivery_no},
        ).scalar_one()


def dispatch_one(engine: Engine, identity: WorkspaceContext, send, *, owner: str) -> bool:
    claim = claim_outbox(engine, identity, owner)
    if claim is None:
        return False
    try:
        if claim.delivery_no and not _research_delivery_send_allowed(
            engine, identity, claim, owner
        ):
            release_outbox(engine, identity, claim.event_id, owner)
            return False
        send(claim.payload)
    except Exception:
        release_outbox(engine, identity, claim.event_id, owner)
        raise
    submit_outbox(engine, identity, claim.event_id, owner)
    return True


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
                r.graph_version,r.input_snapshot,r.status run_status,r.resume_no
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
        if task is None or task.resume_no != expected_resume_no:
            raise FencedRunError()
        latest_delivery_no = session.execute(
            text(
                "SELECT coalesce(max(delivery_no),0) FROM research_outbox_events "
                "WHERE workspace_id=:workspace AND run_id=:run "
                "AND event_type='research.run.delivery'"
            ),
            {"workspace": identity.workspace_id, "run": run_id},
        ).scalar_one()
        if latest_delivery_no != expected_delivery_no:
            raise FencedRunError()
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
                lease_until=now()+(CAST(:seconds AS integer) * interval '1 second'),fencing_token=r.fencing_token+1,
                started_at=coalesce(r.started_at,now())
            WHERE r.workspace_id=:workspace AND r.id=:run
              AND (CAST(:generation AS integer) IS NULL OR r.generation=CAST(:generation AS integer))
              AND r.resume_no=:resume_no
              AND (r.status IN ('queued','reconciling') OR (r.status='running' AND r.lease_until < now()))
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
        session.execute(
            text("""
            INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'running',
                   jsonb_build_object('owner',CAST(:owner AS text))
            FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
            """),
            {
                "workspace": identity.workspace_id,
                "task": row["task_id"],
                "run": run_id,
                "owner": owner,
            },
        )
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
    with workspace_session(engine, identity) as session:
        count = session.execute(
            text("""
            UPDATE research_runs SET lease_until=now()+(CAST(:seconds AS integer) * interval '1 second')
            WHERE workspace_id=:workspace AND id=:run AND status='running'
              AND lease_owner=:owner AND fencing_token=:token AND lease_until > now()
            """),
            {
                "workspace": identity.workspace_id,
                "run": lease.run_id,
                "owner": lease.owner,
                "token": lease.fencing_token,
                "seconds": lease_seconds,
            },
        ).rowcount
    if count != 1:
        raise FencedRunError()


def renew_model_lease(engine: Engine, identity: WorkspaceContext, lease: RunLease) -> None:
    """Renew just before sending, so the lease covers the model deadline from now."""
    with workspace_session(engine, identity, read_only=True) as session:
        seconds = _model_lease_seconds(session, identity, lease.run_id)
    renew_lease(engine, identity, lease, lease_seconds=seconds)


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
                    if not _model_unknown_denied(exc):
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
            SELECT cancel_requested,pause_requested,current_run_id FROM research_tasks
            WHERE workspace_id=:workspace AND id=:task FOR UPDATE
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
              AND lease_owner=:owner AND fencing_token=:token AND lease_until>now()
            """),
            {
                "workspace": identity.workspace_id,
                "run": lease.run_id,
                "status": status,
                "error": error_code,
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
        session.execute(
            text("""
            INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,:status,
                   jsonb_build_object('error_code',CAST(:error AS text))
                   || coalesce(CAST(:failure_detail AS jsonb),'{}'::jsonb)
            FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
            """),
            {
                "workspace": identity.workspace_id,
                "task": lease.task_id,
                "run": lease.run_id,
                "status": status,
                "error": error_code,
                "failure_detail": (
                    json.dumps(failure_detail, separators=(",", ":")) if failure_detail else None
                ),
            },
        )
    # Return the outcome chosen under the same task lock as the committed state.
    return error_code

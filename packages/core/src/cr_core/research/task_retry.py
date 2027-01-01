"""Immutable child runs, retry eligibility and receipt replay."""

from __future__ import annotations

import json
from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from cr_core.research.errors import ResearchTaskError
from cr_core.research.events import append_task_event
from cr_core.research.planning import execution_plan
from cr_core.tenancy import WorkspaceContext, workspace_session

MAX_MANUAL_RETRIES = 2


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
            or not confirmed_profile_plan(row.input_snapshot)
        ):
            raise ResearchTaskError("task_retry_not_allowed")

        unsafe_write = session.scalar(
            text("""
            SELECT EXISTS(SELECT 1 FROM research_reports
                WHERE workspace_id=:workspace AND task_id=:task AND run_id=:run)
                OR EXISTS(SELECT 1 FROM tool_operations WHERE workspace_id=:workspace AND run_id=:run)
                OR EXISTS(SELECT 1 FROM cr_current_research_outbox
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
        append_task_event(session, identity, task_id, run_id, "retry_scheduled", payload)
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
        or not confirmed_profile_plan(row.input_snapshot)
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


def confirmed_profile_plan(snapshot: dict) -> bool:
    if snapshot.get("schema_version") == "profile-plan-v2":
        return snapshot.get("plan", {}).get("status") == "confirmed"
    try:
        return execution_plan(snapshot) is not None
    except ValueError:
        return False

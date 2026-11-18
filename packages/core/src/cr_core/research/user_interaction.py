"""Atomic task-local question drafts and continuation, without model replay."""

from __future__ import annotations

import json
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.planning import execution_plan
from cr_core.research.preparation_context import load_preparation_context
from cr_core.research.tasks import FencedRunError, ResearchTaskError, _append_research_delivery
from cr_core.research.user_questions import (
    UserAnswer,
    UserQuestion,
    questions_for_focus,
    validate_answers,
)
from cr_core.tenancy import workspace_session


class SaveTaskAnswers(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    run_id: UUID = Field(strict=False)
    expected_version: int = Field(ge=1, le=2147483647)
    expected_revision: int = Field(ge=1, lt=100001)
    questions_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    answers: list[UserAnswer] = Field(max_length=8)


class SubmitTaskAnswers(SaveTaskAnswers):
    request_id: UUID = Field(strict=False)


def _task(session, identity, task_id, *, lock=False):
    row = session.execute(
        text(
            """SELECT t.owner_id,t.status,t.version,t.current_run_id,t.cancel_requested,
            t.pause_requested,t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
            r.status AS run_status,r.input_snapshot,r.graph_version,r.generation,
            r.lease_owner,r.fencing_token,r.lease_until>now() AS live_lease
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id AND r.task_id=t.id
            WHERE t.workspace_id=:w AND t.id=:t"""
            + (" FOR UPDATE OF t,r" if lock else "")
        ),
        {"w": identity.workspace_id, "t": task_id},
    ).one_or_none()
    if row is None or row.owner_id != identity.actor_id:
        raise ResearchTaskError("task_not_found")
    return row


def _questions(session, identity, run_id):
    return (
        session.execute(
            text("""SELECT * FROM task_user_questions WHERE workspace_id=:w
            AND owner_id=:a AND run_id=:r"""),
            {"w": identity.workspace_id, "a": identity.actor_id, "r": run_id},
        )
        .mappings()
        .one_or_none()
    )


def _projection(task_id, task, questions):
    return {
        "task_id": task_id,
        "run_id": task.current_run_id,
        "task_version": task.version,
        "available": questions is not None,
        "interaction": None
        if questions is None
        else {
            "revision": questions["revision"],
            "questions_digest": canonical_sha256(questions["questions_json"]),
            "questions": questions["questions_json"],
            "answers": questions["answers_json"],
            "submitted_at": questions["submitted_at"],
        },
    }


def get_task_interaction(engine, identity, task_id):
    with workspace_session(engine, identity, read_only=True) as session:
        task = _task(session, identity, task_id)
        return _projection(task_id, task, _questions(session, identity, task.current_run_id))


def _event(session, identity, task_id, run_id, kind, payload):
    session.execute(
        text("""INSERT INTO research_task_events(workspace_id,task_id,run_id,seq,event_type,payload)
            SELECT :w,:t,:r,coalesce(max(seq),0)+1,:kind,CAST(:payload AS jsonb)
            FROM research_task_events WHERE workspace_id=:w AND task_id=:t"""),
        {
            "w": identity.workspace_id,
            "t": task_id,
            "r": run_id,
            "kind": kind,
            "payload": json.dumps(payload),
        },
    )


def wait_for_preparation_answers(engine, identity, lease):
    """Worker safe point: persist questions and release lease in one transaction.

    Only frozen deterministic preparation tasks are admitted by this entrypoint.
    Model and other graph branches require their own explicit integration.
    """
    with workspace_session(engine, identity) as session:
        task = _task(session, identity, lease.task_id, lock=True)
        if (
            task.current_run_id != lease.run_id
            or task.generation != lease.generation
            or task.run_status != "running"
            or task.status != "running"
            or task.lease_owner != lease.owner
            or task.fencing_token != lease.fencing_token
            or not task.live_lease
        ):
            raise FencedRunError()
        if task.cancel_requested or task.pause_requested:
            raise ResearchTaskError("task_control_requested")
        if task.graph_version != "research-v1" or task.task_model or task.run_model:
            raise ResearchTaskError("interaction_graph_unsupported")
        plan = execution_plan(task.input_snapshot)
        if plan is None or plan.preparation is None:
            return None
        previous = _questions(session, identity, lease.run_id)
        if previous is not None:
            if previous["submitted_at"] is not None:
                return None
            raise ResearchTaskError("interaction_state_conflict")
        context = load_preparation_context(session, identity, plan)
        questions = questions_for_focus(list(context.focus))
        if not questions:
            return None
        params = {
            "w": identity.workspace_id,
            "a": identity.actor_id,
            "t": lease.task_id,
            "r": lease.run_id,
            "digest": plan.preparation.draft_digest,
            "questions": json.dumps([q.model_dump() for q in questions], ensure_ascii=False),
        }
        session.execute(
            text("""INSERT INTO task_user_questions
            (workspace_id,owner_id,task_id,run_id,plan_digest,questions_json)
            VALUES(:w,:a,:t,:r,:digest,CAST(:questions AS jsonb))"""),
            params,
        )
        session.execute(
            text("""UPDATE research_runs SET status='waiting_user',lease_owner=NULL,
            lease_until=NULL,finished_at=now(),error_code=NULL WHERE workspace_id=:w AND id=:r"""),
            params,
        )
        session.execute(
            text("""UPDATE research_tasks SET status='waiting_user',version=version+1,
            updated_at=now() WHERE workspace_id=:w AND id=:t"""),
            params,
        )
        _event(
            session,
            identity,
            lease.task_id,
            lease.run_id,
            "questions_pending",
            {"count": len(questions)},
        )
        return {"task_id": lease.task_id, "run_id": lease.run_id, "status": "waiting_user"}


def save_task_answers(engine, identity, task_id, request: SaveTaskAnswers, *, submit=False):
    if submit and not isinstance(request, SubmitTaskAnswers):
        raise ValueError("submission_request_required")
    with workspace_session(engine, identity) as session:
        task = _task(session, identity, task_id, lock=True)
        if task.current_run_id != request.run_id:
            raise ResearchTaskError("interaction_run_conflict")
        stored = _questions(session, identity, request.run_id)
        if stored is None:
            raise ResearchTaskError("interaction_not_found")
        questions = tuple(UserQuestion.model_validate(q) for q in stored["questions_json"])
        if canonical_sha256(stored["questions_json"]) != request.questions_digest:
            raise ResearchTaskError("interaction_questions_conflict")
        answers = [
            a.model_dump() for a in validate_answers(questions, request.answers, final=submit)
        ]
        if stored["submitted_at"] is not None:
            if (
                not submit
                or stored["submitted_request_id"] != request.request_id
                or stored["answers_json"] != answers
                or stored["revision"] != request.expected_revision + 1
            ):
                raise ResearchTaskError("interaction_already_submitted")
            receipt = session.scalar(
                text("""SELECT payload FROM research_task_events
                WHERE workspace_id=:w AND task_id=:t AND run_id=:r AND event_type='answers_submitted'
                AND payload->>'request_id'=:key"""),
                {
                    "w": identity.workspace_id,
                    "t": task_id,
                    "r": request.run_id,
                    "key": str(request.request_id),
                },
            )
            if receipt is None or receipt["expected_version"] != request.expected_version:
                raise ResearchTaskError("interaction_receipt_conflict")
            return receipt
        if (
            task.version != request.expected_version
            or stored["revision"] != request.expected_revision
        ):
            raise ResearchTaskError("interaction_version_conflict")
        if (
            task.status != "waiting_user"
            or task.run_status != "waiting_user"
            or task.cancel_requested
            or task.pause_requested
            or task.live_lease
        ):
            raise ResearchTaskError("interaction_not_waiting")
        if task.graph_version != "research-v1" or task.task_model or task.run_model:
            raise ResearchTaskError("interaction_graph_unsupported")
        params = {
            "w": identity.workspace_id,
            "r": request.run_id,
            "t": task_id,
            "answers": json.dumps(answers, ensure_ascii=False),
            "key": request.request_id if submit else None,
        }
        session.execute(
            text("""UPDATE task_user_questions SET answers_json=CAST(:answers AS jsonb),
            revision=revision+1,updated_at=now(),submitted_request_id=:key,
            submitted_at=CASE WHEN CAST(:key AS uuid) IS NULL THEN NULL ELSE now() END
            WHERE workspace_id=:w AND run_id=:r"""),
            params,
        )
        if not submit:
            return _projection(task_id, task, _questions(session, identity, request.run_id))
        session.execute(
            text("""UPDATE research_runs SET status='queued',finished_at=NULL,error_code=NULL
            WHERE workspace_id=:w AND id=:r"""),
            params,
        )
        session.execute(
            text("""UPDATE research_tasks SET status='queued',version=version+1,updated_at=now()
            WHERE workspace_id=:w AND id=:t"""),
            params,
        )
        event_id, delivery_no = _append_research_delivery(
            session, identity, task_id, request.run_id, task.generation
        )
        receipt = {
            "task_id": str(task_id),
            "run_id": str(request.run_id),
            "request_id": str(request.request_id),
            "revision": stored["revision"] + 1,
            "expected_version": request.expected_version,
            "task_version": task.version + 1,
            "event_id": str(event_id),
            "delivery_no": delivery_no,
        }
        _event(session, identity, task_id, request.run_id, "answers_submitted", receipt)
        return receipt

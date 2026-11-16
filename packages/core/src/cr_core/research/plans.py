"""Durable draft/decision operations using existing run JSONB and immutable events."""

from __future__ import annotations

import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from cr_core.research.planning import (
    PlanContent,
    PlanRevision,
    PlanSnapshot,
    ProfileInput,
    generate_plan,
    plan_digest,
)
from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import workspace_session


def _row(session, identity, task_id, *, lock=False):
    row = (
        session.execute(
            text(
                """
        SELECT t.owner_id,t.status task_status,r.id run_id,r.generation,r.input_snapshot
        FROM research_tasks t JOIN research_runs r
          ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
        WHERE t.workspace_id=:workspace AND t.id=:task
        """
                + (" FOR UPDATE OF t,r" if lock else "")
            ),
            {"workspace": identity.workspace_id, "task": task_id},
        )
        .mappings()
        .one_or_none()
    )
    if (
        row is None
        or row["owner_id"] != identity.actor_id
        or row["input_snapshot"].get("schema_version") != "profile-plan-v1"
    ):
        raise ResearchTaskError("plan_not_found")
    return row


def _event(session, identity, task_id, run_id, snapshot):
    session.execute(
        text("""
        INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
        SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,:event,CAST(:payload AS jsonb)
        FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
        """),
        {
            "workspace": identity.workspace_id,
            "task": task_id,
            "run": run_id,
            "event": "plan_" + snapshot.plan.status,
            "payload": snapshot.model_dump_json(),
        },
    )


def _view(row, snapshot):
    return {
        "task_id": str(row["task_id"]),
        "run_id": str(row["run_id"]),
        "generation": row["generation"],
        "task_status": row["task_status"],
        "snapshot": snapshot.model_dump(mode="json"),
        "digest": plan_digest(snapshot),
    }


def create_plan(engine, identity, task_id: UUID, request: ProfileInput) -> dict:
    request = ProfileInput.model_validate(request.model_dump())
    snapshot = PlanSnapshot(
        request=request,
        plan=PlanRevision(
            revision=1, status="pending_confirmation", content=generate_plan(request)
        ),
    )
    run_id = uuid4()
    try:
        with workspace_session(engine, identity) as session:
            return _create_plan_in_session(session, identity, task_id, snapshot, run_id=run_id)
    except IntegrityError:
        # Concurrent identical UUID creation: compare the immutable initial event.
        with workspace_session(engine, identity) as session:
            return _replay(session, identity, task_id, snapshot)


def _create_plan_in_session(session, identity, task_id, snapshot, *, run_id=None):
    """Join the caller's transaction so draft conversion cannot partially commit."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"plan:{identity.workspace_id}:{task_id}"},
    )
    exists = session.execute(
        text("SELECT 1 FROM research_tasks WHERE workspace_id=:w AND id=:t"),
        {"w": identity.workspace_id, "t": task_id},
    ).scalar_one_or_none()
    if exists:
        return _replay(session, identity, task_id, snapshot)
    run_id = run_id or uuid4()
    session.execute(
        text("""INSERT INTO research_tasks(workspace_id,id,owner_id,goal,status)
        VALUES (:w,:t,:a,:goal,'waiting_user')"""),
        {
            "w": identity.workspace_id,
            "t": task_id,
            "a": identity.actor_id,
            "goal": snapshot.request.goal,
        },
    )
    session.execute(
        text("""INSERT INTO research_runs(workspace_id,id,task_id,generation,status,
        graph_version,input_snapshot,budget) VALUES (:w,:r,:t,1,'waiting_user','research-v1',
        CAST(:input AS jsonb),CAST(:budget AS jsonb))"""),
        {
            "w": identity.workspace_id,
            "t": task_id,
            "r": run_id,
            "input": snapshot.model_dump_json(),
            "budget": snapshot.plan.content.budget.model_dump_json(),
        },
    )
    session.execute(
        text("UPDATE research_tasks SET current_run_id=:r WHERE workspace_id=:w AND id=:t"),
        {"w": identity.workspace_id, "t": task_id, "r": run_id},
    )
    _event(session, identity, task_id, run_id, snapshot)
    return _view(
        {"task_id": task_id, "run_id": run_id, "generation": 1, "task_status": "waiting_user"},
        snapshot,
    )


def _replay(session, identity, task_id, snapshot):
    try:
        row = _row(session, identity, task_id)
    except ResearchTaskError:
        raise ResearchTaskError("task_id_conflict") from None
    initial = session.execute(
        text(
            "SELECT payload FROM research_task_events WHERE workspace_id=:w AND task_id=:t AND seq=1"
        ),
        {"w": identity.workspace_id, "t": task_id},
    ).scalar_one()
    if initial != snapshot.model_dump(mode="json"):
        raise ResearchTaskError("task_id_conflict")
    return _view({**row, "task_id": task_id}, PlanSnapshot.model_validate(row["input_snapshot"]))


def get_plan(engine, identity, task_id: UUID) -> dict:
    with workspace_session(engine, identity) as session:
        row = _row(session, identity, task_id, lock=True)
        snapshot = PlanSnapshot.model_validate(row["input_snapshot"])
        history = (
            session.execute(
                text("""SELECT payload->'plan' FROM research_task_events
            WHERE workspace_id=:w AND task_id=:t AND event_type LIKE 'plan_%' ORDER BY seq"""),
                {"w": identity.workspace_id, "t": task_id},
            )
            .scalars()
            .all()
        )
        return {**_view({**row, "task_id": task_id}, snapshot), "history": history}


def revise_plan(engine, identity, task_id: UUID, revision: int, content: PlanContent) -> dict:
    content = PlanContent.model_validate(content.model_dump())
    return _change(engine, identity, task_id, revision, content=content)


def decide_plan(engine, identity, task_id: UUID, revision: int, digest: str, decision: str) -> dict:
    if decision not in {"confirmed", "rejected"}:
        raise ResearchTaskError("invalid_plan_decision")
    return _change(engine, identity, task_id, revision, digest=digest, decision=decision)


def _change(engine, identity, task_id, revision, *, content=None, digest=None, decision=None):
    with workspace_session(engine, identity) as session:
        row = _row(session, identity, task_id, lock=True)
        snap = PlanSnapshot.model_validate(row["input_snapshot"])
        if (
            decision
            and snap.plan.status == decision
            and snap.plan.revision == revision
            and plan_digest(snap) == digest
        ):
            return _view({**row, "task_id": task_id}, snap)
        if snap.plan.status != "pending_confirmation" or row["task_status"] != "waiting_user":
            raise ResearchTaskError("plan_not_editable")
        if (
            content is not None
            and snap.plan.content == content
            and snap.plan.revision in (revision, revision + 1)
        ):
            return _view({**row, "task_id": task_id}, snap)
        if snap.plan.revision != revision or (decision and plan_digest(snap) != digest):
            raise ResearchTaskError("plan_version_conflict")
        if content is not None:
            if snap.preparation is not None and (
                content.source_urls != snap.request.source_urls
                or content.budget != snap.request.budget
            ):
                raise ResearchTaskError("preparation_settings_immutable")
            if revision >= 20:
                raise ResearchTaskError("plan_revision_limit")
            snap.plan = PlanRevision(
                revision=revision + 1, status="pending_confirmation", content=content
            )
            status = "waiting_user"
        else:
            snap.plan.status = decision
            status = "queued" if decision == "confirmed" else "cancelled"
        session.execute(
            text("""UPDATE research_runs SET input_snapshot=CAST(:snapshot AS jsonb),
            budget=CAST(:budget AS jsonb),status=CAST(:status AS varchar),
            finished_at=CASE WHEN CAST(:status AS varchar)='cancelled' THEN now() ELSE NULL END
            WHERE workspace_id=:w AND id=:r"""),
            {
                "snapshot": snap.model_dump_json(),
                "budget": snap.plan.content.budget.model_dump_json(),
                "status": status,
                "w": identity.workspace_id,
                "r": row["run_id"],
            },
        )
        session.execute(
            text("""UPDATE research_tasks SET status=:status,version=version+1,updated_at=now()
            WHERE workspace_id=:w AND id=:t"""),
            {"status": status, "w": identity.workspace_id, "t": task_id},
        )
        _event(session, identity, task_id, row["run_id"], snap)
        if decision == "confirmed":
            session.execute(
                text("""INSERT INTO research_outbox_events(id,workspace_id,task_id,run_id,event_type,payload)
                VALUES (:id,:w,:t,:r,'research.run',CAST(:payload AS jsonb))"""),
                {
                    "id": uuid4(),
                    "w": identity.workspace_id,
                    "t": task_id,
                    "r": row["run_id"],
                    "payload": json.dumps(
                        {
                            "workspace_id": str(identity.workspace_id),
                            "actor_id": str(identity.actor_id),
                            "task_id": str(task_id),
                            "run_id": str(row["run_id"]),
                            "generation": row["generation"],
                        }
                    ),
                },
            )
        return _view({**row, "task_id": task_id, "task_status": status}, snap)

"""Owner-bound failed task retries create immutable, linked run generations."""

import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cr_core.research.answer_batches import freeze_answer_batch
from cr_core.research.model_planning import ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_plans import decide_model_plan
from cr_core.research.plans import decide_plan
from cr_core.research.tasks import claim_run, get_task, mark_run_finished
from cr_core.research.user_questions import UserAnswer, follow_up_questions
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_preparation_execution import convert, preparation, source
from test_roles import new_identity
from test_source_publication import artifact as artifact
from test_task_user_interaction import request

pytestmark = pytest.mark.integration


def failed_task(db, artifact, *, error_code="worker_lost", answered=False):
    identity = new_identity(db)
    identity, draft = preparation(db, identity, deliverables=["gap_report", "interview_checklist"])
    source(db, identity, artifact)
    pending = convert(db, identity, draft)
    task_id, run_id = UUID(pending["task_id"]), UUID(pending["run_id"])
    decide_plan(db.app, identity, task_id, 1, pending["digest"], "confirmed")
    lease = claim_run(db.app, identity, run_id, "retry-contract-test")
    if answered:
        from cr_core.research.user_interaction import (
            get_task_interaction,
            save_task_answers,
            wait_for_preparation_answers,
        )
        from cr_core.research.user_questions import UserAnswer

        wait_for_preparation_answers(db.app, identity, lease)
        for _ in range(3):
            view = get_task_interaction(db.app, identity, task_id)
            command = request(
                view,
                final=True,
                answers=[
                    UserAnswer(
                        question_id=question["id"],
                        status="has_experience",
                        detail="我在项目中实现了失败重试。",
                    )
                    for question in view["interaction"]["questions"]
                ],
            )
            receipt = save_task_answers(db.app, identity, task_id, command, submit=True)
            if "delivery_no" in receipt:
                break
        else:
            pytest.fail("answer submission did not create a run delivery")
        lease = claim_run(
            db.app,
            identity,
            run_id,
            "retry-answer-worker",
            expected_delivery_no=receipt["delivery_no"],
        )
    mark_run_finished(db.app, identity, lease, "failed", error_code)
    with db.owner.begin() as connection:
        connection.execute(
            text("""UPDATE research_outbox_events SET published_at=now()
                WHERE workspace_id=:w AND run_id=:r"""),
            {"w": identity.workspace_id, "r": run_id},
        )
    return identity, task_id, run_id


def persisted_answer_batches(db, identity, run_id):
    with db.owner.connect() as connection:
        rows = (
            connection.execute(
                text("""SELECT batch_no,revision,plan_digest,questions_json,answers_json,
                    submitted_request_id,submitted_at
                    FROM task_user_questions
                    WHERE workspace_id=:w AND owner_id=:a AND run_id=:r
                    ORDER BY batch_no"""),
                {"w": identity.workspace_id, "a": identity.actor_id, "r": run_id},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def test_retry_creates_new_generation_and_keeps_failed_run_unchanged(db, artifact):
    from cr_core.research.tasks import retry_failed_task

    identity, task_id, old_run_id = failed_task(db, artifact)
    old = get_task(db.app, identity, task_id)
    assert old["retry_available"] is True
    assert "retry_input_snapshot" not in old
    assert "input_snapshot" not in old
    request_id = uuid4()
    receipt = retry_failed_task(
        db.app,
        identity,
        task_id,
        expected_version=old["version"],
        expected_run_id=old_run_id,
        request_id=request_id,
    )

    assert receipt == {
        "task_id": str(task_id),
        "run_id": receipt["run_id"],
        "generation": 2,
        "version": old["version"] + 1,
    }
    assert UUID(receipt["run_id"]) != old_run_id
    current = get_task(db.app, identity, task_id)
    assert current["status"] == current["run_status"] == "queued"
    assert current["current_run_id"] == UUID(receipt["run_id"])
    assert current["generation"] == 2
    assert current["parent_run_id"] == old_run_id

    with db.owner.connect() as connection:
        previous = connection.execute(
            text("""SELECT generation,parent_run_id,status,error_code,input_snapshot,budget
                FROM research_runs WHERE workspace_id=:w AND id=:r"""),
            {"w": identity.workspace_id, "r": old_run_id},
        ).one()
        child = connection.execute(
            text("""SELECT generation,parent_run_id,status,input_snapshot,budget
                FROM research_runs WHERE workspace_id=:w AND id=:r"""),
            {"w": identity.workspace_id, "r": UUID(receipt["run_id"])},
        ).one()
        assert previous.generation == 1 and previous.parent_run_id is None
        assert previous.status == "failed" and previous.error_code == "worker_lost"
        assert child.generation == 2 and child.parent_run_id == old_run_id
        assert child.status == "queued"
        assert child.input_snapshot == previous.input_snapshot
        assert child.budget == previous.budget
        assert (
            connection.scalar(
                text("""SELECT count(*) FROM research_outbox_events
                WHERE workspace_id=:w AND run_id=:r AND event_type='research.run'"""),
                {"w": identity.workspace_id, "r": UUID(receipt["run_id"])},
            )
            == 1
        )
        assert (
            connection.scalar(
                text("""SELECT count(*) FROM research_reports
                WHERE workspace_id=:w AND task_id=:t AND run_id=:r"""),
                {"w": identity.workspace_id, "t": task_id, "r": old_run_id},
            )
            == 0
        )
        event = connection.execute(
            text("""SELECT event_type,payload FROM research_task_events
                WHERE workspace_id=:w AND task_id=:t AND run_id=:r
                ORDER BY seq DESC LIMIT 1"""),
            {"w": identity.workspace_id, "t": task_id, "r": UUID(receipt["run_id"])},
        ).one()
        assert event.event_type == "retry_scheduled"
        assert event.payload["request_id"] == str(request_id)
        assert event.payload["parent_run_id"] == str(old_run_id)


def test_retry_request_replay_returns_same_run_without_duplicate_outbox(db, artifact):
    from cr_core.research.tasks import retry_failed_task

    identity, task_id, old_run_id = failed_task(db, artifact)
    state = get_task(db.app, identity, task_id)
    request_id = uuid4()
    args = {
        "expected_version": state["version"],
        "expected_run_id": old_run_id,
        "request_id": request_id,
    }
    first = retry_failed_task(db.app, identity, task_id, **args)
    replay = retry_failed_task(db.app, identity, task_id, **args)

    assert replay == first
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_runs WHERE workspace_id=:w AND task_id=:t"),
                {"w": identity.workspace_id, "t": task_id},
            )
            == 2
        )
        assert (
            connection.scalar(
                text("""SELECT count(*) FROM research_outbox_events
                WHERE workspace_id=:w AND task_id=:t"""),
                {"w": identity.workspace_id, "t": task_id},
            )
            == 2
        )
        assert (
            connection.scalar(
                text("""SELECT count(*) FROM research_task_events
                WHERE workspace_id=:w AND task_id=:t AND event_type='retry_scheduled'"""),
                {"w": identity.workspace_id, "t": task_id},
            )
            == 1
        )


def test_retry_rejects_stale_task_version_without_writing(db, artifact):
    from cr_core.research.tasks import ResearchTaskError, retry_failed_task

    identity, task_id, old_run_id = failed_task(db, artifact)
    state = get_task(db.app, identity, task_id)
    with pytest.raises(ResearchTaskError, match="task_version_conflict"):
        retry_failed_task(
            db.app,
            identity,
            task_id,
            expected_version=state["version"] - 1,
            expected_run_id=old_run_id,
            request_id=uuid4(),
        )
    assert get_task(db.app, identity, task_id)["current_run_id"] == old_run_id


def test_retry_replays_submitted_answers_on_the_new_run(db, artifact):
    from cr_core.research.tasks import retry_failed_task
    from cr_core.research.user_interaction import get_task_interaction

    identity, task_id, old_run_id = failed_task(db, artifact, answered=True)
    original_batches = persisted_answer_batches(db, identity, old_run_id)
    assert [batch["batch_no"] for batch in original_batches] == [1, 2, 3]
    assert all(
        answer["detail"] == "我在项目中实现了失败重试。"
        for batch in original_batches
        for answer in batch["answers_json"]
    )
    old = get_task(db.app, identity, task_id)
    receipt = retry_failed_task(
        db.app,
        identity,
        task_id,
        expected_version=old["version"],
        expected_run_id=old_run_id,
        request_id=uuid4(),
    )
    view = get_task_interaction(db.app, identity, task_id)
    interaction = view["interaction"]

    assert view["run_id"] == UUID(receipt["run_id"])
    assert "run_id" not in interaction
    assert interaction["submitted_at"] is not None
    assert interaction["answers"][0]["detail"] == "我在项目中实现了失败重试。"
    assert persisted_answer_batches(db, identity, old_run_id) == original_batches
    replayed_batches = persisted_answer_batches(db, identity, UUID(receipt["run_id"]))
    assert len(replayed_batches) == len(original_batches)
    for original_batch, replayed_batch in zip(original_batches, replayed_batches, strict=True):
        assert replayed_batch.keys() == original_batch.keys()
        for field in original_batch:
            assert replayed_batch[field] == original_batch[field]


def test_retry_replays_v5_answer_batches_that_the_run_snapshot_references(db, artifact):
    from cr_core.research.model_plans import _event
    from cr_core.research.tasks import retry_failed_task
    from test_preparation_answer_schema import batch_config, pending_model

    identity, task, trusted, questions = pending_model(
        db, artifact, model_config_factory=batch_config
    )
    first_answers = [
        UserAnswer(question_id=q.id, status="has_experience", detail="完成对应技术实践")
        for q in questions
    ]
    follow_ups = follow_up_questions(questions, first_answers, batch_no=2)
    second_answers = [UserAnswer(question_id=q.id, status="unsure") for q in follow_ups]
    batches = [
        freeze_answer_batch(uuid4(), 1, questions, first_answers),
        freeze_answer_batch(uuid4(), 2, follow_ups, second_answers),
    ]
    snapshot = ModelPlanSnapshot.model_validate(
        {
            **task["snapshot"],
            "answer_batches": [batch.model_dump(mode="json") for batch in batches],
            "plan": {
                **task["snapshot"]["plan"],
                "revision": task["snapshot"]["plan"]["revision"] + 1,
            },
        }
    )
    digest = model_plan_digest(snapshot)
    batch_rows = [
        (questions, first_answers, batches[0]),
        (follow_ups, second_answers, batches[1]),
    ]
    with workspace_session(db.app, identity) as session:
        for batch_no, (batch_questions, batch_answers, batch) in enumerate(batch_rows, start=1):
            if batch_no > 1:
                session.execute(
                    text("""INSERT INTO task_user_questions
                        (workspace_id,task_id,run_id,owner_id,batch_no,plan_digest,questions_json)
                        VALUES(:w,:t,:r,:a,:n,:d,CAST(:q AS jsonb))"""),
                    {
                        "w": identity.workspace_id,
                        "t": task["task_id"],
                        "r": task["run_id"],
                        "a": identity.actor_id,
                        "n": batch_no,
                        "d": snapshot.preparation.draft_digest,
                        "q": json.dumps([q.model_dump(mode="json") for q in batch_questions]),
                    },
                )
            session.execute(
                text("""UPDATE task_user_questions SET revision=revision+1,
                    answers_json=CAST(:answers AS jsonb),submitted_request_id=:request,
                    submitted_at=now() WHERE workspace_id=:w AND run_id=:r AND batch_no=:n"""),
                {
                    "answers": json.dumps([a.model_dump() for a in batch_answers]),
                    "request": batch.round_id,
                    "w": identity.workspace_id,
                    "r": task["run_id"],
                    "n": batch_no,
                },
            )
        session.execute(
            text("""UPDATE research_runs SET input_snapshot=CAST(:s AS jsonb)
                WHERE workspace_id=:w AND id=:r"""),
            {"s": snapshot.model_dump_json(), "w": identity.workspace_id, "r": task["run_id"]},
        )
        session.execute(
            text("UPDATE research_tasks SET version=version+1 WHERE workspace_id=:w AND id=:t"),
            {"w": identity.workspace_id, "t": task["task_id"]},
        )
        _event(
            session,
            identity,
            UUID(task["task_id"]),
            UUID(task["run_id"]),
            snapshot.plan.revision,
            digest,
            "pending_confirmation",
        )
    decide_model_plan(
        db.app,
        identity,
        UUID(task["task_id"]),
        snapshot.plan.revision,
        digest,
        "confirmed",
        trusted,
    )
    lease = claim_run(db.app, identity, UUID(task["run_id"]), "v5-retry-contract")
    mark_run_finished(db.app, identity, lease, "failed", "model_output_rejected")
    with db.owner.begin() as connection:
        connection.execute(
            text("""UPDATE research_outbox_events SET published_at=now()
                WHERE workspace_id=:w AND run_id=:r"""),
            {"w": identity.workspace_id, "r": UUID(task["run_id"])},
        )

    state = get_task(db.app, identity, UUID(task["task_id"]))
    assert state["retry_available"] is True
    receipt = retry_failed_task(
        db.app,
        identity,
        UUID(task["task_id"]),
        expected_version=state["version"],
        expected_run_id=UUID(task["run_id"]),
        request_id=uuid4(),
    )
    replayed = persisted_answer_batches(db, identity, UUID(receipt["run_id"]))
    assert [batch["batch_no"] for batch in replayed] == [1, 2]
    assert [batch["submitted_at"] is not None for batch in replayed] == [True, True]
    with db.owner.connect() as connection:
        child = connection.execute(
            text("""SELECT count(*) FROM model_run_budgets b
                JOIN model_run_consents c ON c.run_id=b.run_id
                WHERE b.workspace_id=:w AND b.run_id=:r"""),
            {"w": identity.workspace_id, "r": UUID(receipt["run_id"])},
        ).scalar_one()
    assert child == 1


def test_retry_rejects_failures_with_unknown_or_nontransient_outcome(db, artifact):
    from cr_core.research.tasks import ResearchTaskError, retry_failed_task

    identity, task_id, run_id = failed_task(db, artifact, error_code="source_invalid_response")
    state = get_task(db.app, identity, task_id)
    with pytest.raises(ResearchTaskError, match="task_retry_not_allowed"):
        retry_failed_task(
            db.app,
            identity,
            task_id,
            expected_version=state["version"],
            expected_run_id=run_id,
            request_id=uuid4(),
        )
    assert get_task(db.app, identity, task_id)["current_run_id"] == run_id


def _failed_model_call(db, run, *, outcome="FAILED"):
    """Reproduce a real v2 failure: one charged, resultless operation."""
    from cr_core.research.ledger_coordinator import (
        fail_operation,
        start_operation,
        unknown_operation,
    )
    from cr_core.research.model_v2 import evidence_items, seal_evidence
    from test_model_graph_adapter import add_source, prepare

    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    _, items = evidence_items(db.app, db.a.context, source.refs)
    prepared = prepare(db, run, items)
    permit = start_operation(
        db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared
    )
    if outcome == "UNKNOWN":
        unknown_operation(db.app, db.a.context, run.lease, permit, "model_result_unknown")
    else:
        fail_operation(db.app, db.a.context, run.lease, permit, "model_output_rejected")
    return prepared.operation_id, source.refs


def test_retry_allows_charged_failed_operation_and_child_can_prepare(db):
    from cr_core.research.model_v2 import evidence_items, seal_evidence
    from cr_core.research.tasks import claim_run, mark_run_finished, retry_failed_task
    from test_model_graph_adapter import confirmed_run, prepare

    run = confirmed_run(db)
    _, refs = _failed_model_call(db, run)
    mark_run_finished(db.app, db.a.context, run.lease, "failed", "model_output_rejected")
    with db.owner.begin() as connection:
        connection.execute(
            text("""UPDATE research_outbox_events SET published_at=now()
                WHERE workspace_id=:w AND run_id=:r"""),
            {"w": db.a.w, "r": run.run_id},
        )

    state = get_task(db.app, db.a.context, run.task_id)
    assert state["retry_available"] is True
    receipt = retry_failed_task(
        db.app,
        db.a.context,
        run.task_id,
        expected_version=state["version"],
        expected_run_id=run.run_id,
        request_id=uuid4(),
    )
    child_run_id = UUID(receipt["run_id"])
    assert child_run_id != run.run_id

    with db.owner.connect() as connection:
        budget = connection.execute(
            text("""SELECT requests_committed,held_cost_micro FROM model_run_budgets
                WHERE workspace_id=:w AND run_id=:r"""),
            {"w": db.a.w, "r": child_run_id},
        ).one()
        parent = connection.execute(
            text("""SELECT requests_committed,held_cost_micro FROM model_run_budgets
                WHERE workspace_id=:w AND run_id=:r"""),
            {"w": db.a.w, "r": run.run_id},
        ).one()
    assert parent.requests_committed > 0 and parent.held_cost_micro > 0
    assert (budget.requests_committed, budget.held_cost_micro) == (0, 0)

    lease = claim_run(db.app, db.a.context, child_run_id, "retry-child-worker")
    seal_evidence(db.app, db.a.context, lease, refs)
    _, items = evidence_items(db.app, db.a.context, refs)
    child = SimpleNamespace(
        task_id=run.task_id,
        run_id=child_run_id,
        account_id=run.account_id,
        revision=run.revision,
        digest=run.digest,
        goal=run.goal,
        lease=lease,
    )
    prepared = prepare(db, child, items)
    assert prepared.operation_id is not None
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM tool_operations WHERE workspace_id=:w AND run_id=:r"),
                {"w": db.a.w, "r": child_run_id},
            )
            == 1
        )


def test_retry_rejects_unknown_operation_even_when_task_failed(db):
    from test_model_graph_adapter import confirmed_run

    run = confirmed_run(db)
    _failed_model_call(db, run, outcome="UNKNOWN")
    state = get_task(db.app, db.a.context, run.task_id)
    assert state["retry_available"] is False


def test_retry_function_rejects_failure_codes_outside_allowlist(db):
    """cr_app must not bypass the service allowlist by calling the function directly."""
    from test_model_graph_adapter import confirmed_run

    run = confirmed_run(db)
    mark_run_finished(db.app, db.a.context, run.lease, "failed", "model_unavailable")
    with db.owner.begin() as connection:
        connection.execute(
            text("""UPDATE research_outbox_events SET published_at=now()
                WHERE workspace_id=:w AND run_id=:r"""),
            {"w": db.a.w, "r": run.run_id},
        )
    state = get_task(db.app, db.a.context, run.task_id)

    with pytest.raises(DBAPIError) as caught, workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("SELECT public.cr_model_retry_task(:task,:version,:run,:request)"),
            {
                "task": run.task_id,
                "version": state["version"],
                "run": run.run_id,
                "request": uuid4(),
            },
        )
    assert getattr(caught.value.orig, "sqlstate", None) == "23514"
    assert "model retry outcome unknown" in str(caught.value.orig)
    assert get_task(db.app, db.a.context, run.task_id)["current_run_id"] == run.run_id


def test_retry_is_owner_bound_and_concurrent_versions_create_one_child(db, artifact):
    from concurrent.futures import ThreadPoolExecutor

    from cr_core.research.tasks import ResearchTaskError, retry_failed_task
    from test_roles import new_identity

    identity, task_id, old_run_id = failed_task(db, artifact)
    state = get_task(db.app, identity, task_id)
    other = new_identity(db)
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        retry_failed_task(
            db.app,
            other,
            task_id,
            expected_version=state["version"],
            expected_run_id=old_run_id,
            request_id=uuid4(),
        )

    def retry():
        try:
            return retry_failed_task(
                db.app,
                identity,
                task_id,
                expected_version=state["version"],
                expected_run_id=old_run_id,
                request_id=uuid4(),
            )
        except ResearchTaskError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: retry(), range(2)))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert results.count("task_version_conflict") == 1
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_runs WHERE workspace_id=:w AND task_id=:t"),
                {"w": identity.workspace_id, "t": task_id},
            )
            == 2
        )


def test_retry_stops_after_two_new_generations(db, artifact):
    from cr_core.research.tasks import (
        ResearchTaskError,
        claim_run,
        mark_run_finished,
        retry_failed_task,
    )

    identity, task_id, current_run_id = failed_task(db, artifact)
    for expected_generation in (2, 3):
        state = get_task(db.app, identity, task_id)
        receipt = retry_failed_task(
            db.app,
            identity,
            task_id,
            expected_version=state["version"],
            expected_run_id=current_run_id,
            request_id=uuid4(),
        )
        assert receipt["generation"] == expected_generation
        current_run_id = UUID(receipt["run_id"])
        lease = claim_run(
            db.app,
            identity,
            current_run_id,
            f"retry-limit-{expected_generation}",
            expected_generation=expected_generation,
        )
        mark_run_finished(db.app, identity, lease, "failed", "worker_lost")
        with db.owner.begin() as connection:
            connection.execute(
                text("UPDATE research_outbox_events SET published_at=now() WHERE run_id=:r"),
                {"r": current_run_id},
            )

    state = get_task(db.app, identity, task_id)
    assert state["retry_available"] is False
    with pytest.raises(ResearchTaskError, match="task_retry_limit"):
        retry_failed_task(
            db.app,
            identity,
            task_id,
            expected_version=state["version"],
            expected_run_id=current_run_id,
            request_id=uuid4(),
        )

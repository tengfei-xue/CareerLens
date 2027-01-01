"""Real PostgreSQL question drafts, fenced waiting and atomic continuation."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from cr_core.research import user_interaction
from cr_core.research.activity import list_task_activity
from cr_core.research.plans import decide_plan
from cr_core.research.tasks import FencedRunError, ResearchTaskError, claim_run, resume_task
from cr_core.research.user_interaction import (
    SaveTaskAnswers,
    SubmitTaskAnswers,
    get_task_interaction,
    save_task_answers,
    wait_for_preparation_answers,
)
from cr_core.research.user_questions import UserAnswer
from sqlalchemy import event, text
from test_database import db as db
from test_preparation_execution import convert, preparation, source
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_roles import new_identity
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


def running(db, artifact):
    identity, draft = preparation(db)
    source(db, identity, artifact)
    task = convert(db, identity, draft)
    task_id, run_id = UUID(task["task_id"]), UUID(task["run_id"])
    decide_plan(db.app, identity, task_id, 1, task["digest"], "confirmed")
    lease = claim_run(db.app, identity, run_id, "synthetic-questions")
    return identity, task_id, lease


def pending(db, artifact):
    identity, task_id, lease = running(db, artifact)
    assert wait_for_preparation_answers(db.app, identity, lease)["status"] == "waiting_user"
    view = get_task_interaction(db.app, identity, task_id)
    assert view["interaction"]["questions"]
    return identity, task_id, lease, view


def request(view, *, final=False, **changes):
    interaction = view["interaction"]
    fields = {
        "run_id": view["run_id"],
        "expected_version": view["task_version"],
        "expected_revision": interaction["revision"],
        "batch_no": interaction.get("batch_no", 1),
        "questions_digest": interaction["questions_digest"],
        "answers": [
            UserAnswer(
                question_id=q["id"], status="has_experience", detail="合成经历：实现检查点恢复"
            )
            for q in interaction["questions"]
        ],
    }
    if final:
        fields["request_id"] = uuid4()
    fields.update(changes)
    return (SubmitTaskAnswers if final else SaveTaskAnswers)(**fields)


def counts(db, task_id):
    with db.owner.connect() as connection:
        return connection.execute(
            text("""SELECT t.status,r.status AS run_status,r.lease_owner,
                (SELECT count(*) FROM research_outbox_events WHERE task_id=t.id) AS deliveries,
                (SELECT count(*) FROM research_task_events WHERE task_id=t.id
                    AND event_type='answers_submitted') AS submissions
                FROM research_tasks t JOIN research_runs r ON r.id=t.current_run_id
                WHERE t.id=:t"""),
            {"t": task_id},
        ).one()


def test_drafts_refresh_and_waiting_are_private_and_do_not_resume(db, artifact):
    identity, task_id, lease, view = pending(db, artifact)
    activity = list_task_activity(db.app, identity, task_id)
    assert activity["items"][0]["event_type"] == "questions_pending"
    assert set(activity["items"][0]) == {"seq", "run_id", "event_type", "created_at"}
    state = counts(db, task_id)
    assert (state.status, state.run_status, state.lease_owner, state.deliveries) == (
        "waiting_user",
        "waiting_user",
        None,
        1,
    )
    saved = save_task_answers(db.app, identity, task_id, request(view))
    assert saved["task_version"] == view["task_version"]
    assert saved["interaction"]["revision"] == 2
    assert saved == get_task_interaction(db.app, identity, task_id)
    assert counts(db, task_id).deliveries == 1
    for caller in (new_identity(db), db.b.context):
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            get_task_interaction(db.app, caller, task_id)
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            save_task_answers(db.app, caller, task_id, request(saved))
    with pytest.raises(FencedRunError):
        wait_for_preparation_answers(db.app, identity, lease)
    with pytest.raises(ResearchTaskError, match="interaction_answers_required"):
        resume_task(db.app, identity, task_id)


@pytest.mark.parametrize(
    "change,code",
    [
        ({"run_id": uuid4()}, "interaction_run_conflict"),
        ({"questions_digest": "0" * 64}, "interaction_questions_conflict"),
        ({"expected_version": 999}, "interaction_version_conflict"),
        ({"expected_revision": 99}, "interaction_version_conflict"),
        ({"answers": []}, "answers_incomplete"),
    ],
)
def test_stale_or_incomplete_submissions_do_not_change_state(db, artifact, change, code):
    identity, task_id, _, view = pending(db, artifact)
    with pytest.raises((ResearchTaskError, ValueError), match=code):
        save_task_answers(
            db.app, identity, task_id, request(view, final=True, **change), submit=True
        )
    assert get_task_interaction(db.app, identity, task_id) == view
    assert counts(db, task_id).deliveries == 1


def test_submit_once_replays_after_worker_claim_and_fences_old_delivery(db, artifact):
    identity, task_id, lease, view = pending(db, artifact)
    command = request(
        view,
        final=True,
        answers=[
            UserAnswer(question_id=q["id"], status="unsure")
            for q in view["interaction"]["questions"]
        ],
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(
            pool.map(
                lambda _: save_task_answers(db.app, identity, task_id, command, submit=True),
                range(2),
            )
        )
    assert receipts[0] == receipts[1]
    assert receipts[0]["delivery_no"] == 1
    assert counts(db, task_id).deliveries == 2
    assert counts(db, task_id).submissions == 1
    activity = list_task_activity(db.app, identity, task_id)
    assert [item["event_type"] for item in activity["items"]][:2] == [
        "answers_submitted",
        "questions_pending",
    ]
    assert all("payload" not in item and "answers" not in item for item in activity["items"])
    with pytest.raises(FencedRunError):
        claim_run(db.app, identity, lease.run_id, "stale-delivery")
    continued = claim_run(db.app, identity, lease.run_id, "continued", expected_delivery_no=1)
    assert save_task_answers(db.app, identity, task_id, command, submit=True) == receipts[0]
    assert wait_for_preparation_answers(db.app, identity, continued) is None
    for changed in (
        command.model_copy(update={"request_id": uuid4()}),
        command.model_copy(
            update={
                "answers": [
                    UserAnswer(question_id=a.question_id, status="no_experience")
                    for a in command.answers
                ]
            }
        ),
    ):
        with pytest.raises(ResearchTaskError, match="interaction_already_submitted"):
            save_task_answers(db.app, identity, task_id, changed, submit=True)


def test_failed_delivery_rolls_back_answers_and_task(db, artifact, monkeypatch):
    identity, task_id, _, view = pending(db, artifact)

    def fail(*args):
        raise RuntimeError("synthetic delivery failure")

    monkeypatch.setattr(user_interaction, "append_research_delivery", fail)
    with pytest.raises(RuntimeError, match="synthetic delivery failure"):
        save_task_answers(
            db.app,
            identity,
            task_id,
            request(
                view,
                final=True,
                answers=[
                    UserAnswer(question_id=q["id"], status="no_experience")
                    for q in view["interaction"]["questions"]
                ],
            ),
            submit=True,
        )
    assert get_task_interaction(db.app, identity, task_id) == view
    assert counts(db, task_id).deliveries == 1
    assert counts(db, task_id).status == "waiting_user"


def test_wait_requires_current_live_worker_fence(db, artifact):
    identity, task_id, lease = running(db, artifact)
    for changed in (
        replace(lease, owner="other"),
        replace(lease, fencing_token=lease.fencing_token + 1),
    ):
        with pytest.raises(FencedRunError):
            wait_for_preparation_answers(db.app, identity, changed)
    assert get_task_interaction(db.app, identity, task_id)["available"] is False
    assert counts(db, task_id).status == "running"


def test_expiry_while_writing_questions_rolls_back_pending_batch(db, artifact):
    identity, task_id, lease = running(db, artifact)

    def expire_before_release(conn, cursor, statement, parameters, context, many):
        if "INSERT INTO task_user_questions" in statement:
            conn.execute(
                text("UPDATE research_runs SET lease_until=clock_timestamp() WHERE id=:id"),
                {"id": lease.run_id},
            )

    event.listen(db.app, "before_cursor_execute", expire_before_release)
    try:
        with pytest.raises(FencedRunError):
            wait_for_preparation_answers(db.app, identity, lease)
    finally:
        event.remove(db.app, "before_cursor_execute", expire_before_release)
    assert counts(db, task_id).status == "running"
    assert wait_for_preparation_answers(db.app, identity, lease)["status"] == "waiting_user"

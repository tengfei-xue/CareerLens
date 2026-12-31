"""Real PostgreSQL question ownership, immutable submission and erasure."""

import json
from uuid import uuid4

import pytest
from cr_core.personal_deletion import erase_personal_data, preview_personal_deletion
from cr_core.personal_export import export_personal_data
from cr_core.research.answer_round import UserAnswer
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.tasks import claim_run, create_task, mark_run_finished
from cr_core.research.user_questions import follow_up_questions, questions_for_focus
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_roles import new_identity

pytestmark = pytest.mark.integration


def insert_questions(db, identity, *, task=None):
    task = task or create_task(db.app, identity, "合成补充经历任务")
    with workspace_session(db.app, identity) as session:
        session.execute(
            text("""INSERT INTO task_user_questions
                (workspace_id,owner_id,task_id,run_id,plan_digest,questions_json)
                VALUES(:w,:a,:t,:r,:d,CAST(:q AS jsonb))"""),
            {
                "w": identity.workspace_id,
                "a": identity.actor_id,
                "t": task.task_id,
                "r": task.run_id,
                "d": "a" * 64,
                "q": json.dumps([{"id": "a" * 24, "prompt": "合成问题"}]),
            },
        )
    return task


def test_question_rows_are_owner_bound_even_within_same_workspace(db):
    owner, other = new_identity(db), new_identity(db)
    task = insert_questions(db, owner)
    for identity in (other, db.b.context):
        with workspace_session(db.app, identity, read_only=True) as session:
            assert session.scalar(text("SELECT count(*) FROM task_user_questions")) == 0
    with pytest.raises(DBAPIError):
        insert_questions(db, other, task=task)
    with workspace_session(db.app, owner) as session:
        with pytest.raises(DBAPIError):
            with session.begin_nested():
                session.execute(text("DELETE FROM task_user_questions"))


def test_question_revision_and_submitted_answers_cannot_be_rewritten(db):
    owner = new_identity(db)
    insert_questions(db, owner)
    for change in ("revision=revision", "revision=revision+1,plan_digest=repeat('b',64)"):
        with pytest.raises(DBAPIError):
            with workspace_session(db.app, owner) as session:
                session.execute(text(f"UPDATE task_user_questions SET {change}"))
    with workspace_session(db.app, owner) as session:
        session.execute(
            text("""UPDATE task_user_questions SET revision=revision+1,
                submitted_request_id=:key,submitted_at=now()"""),
            {"key": uuid4()},
        )
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, owner) as session:
            session.execute(text("UPDATE task_user_questions SET revision=revision+1"))


def test_follow_up_batches_are_sequential_immutable_and_answer_triggered(db):
    owner = new_identity(db)
    task = create_task(db.app, owner, "合成多轮补充经历任务")
    questions = questions_for_focus(
        [
            PreparationFocus(
                line=1,
                role_requirement="PostgreSQL 查询优化",
                status="not_mentioned",
                related_background=[],
            )
        ]
    )
    answers = [
        UserAnswer(question_id=questions[0].id, status="has_experience", detail="做过慢查询优化")
    ]
    with workspace_session(db.app, owner) as session:
        session.execute(
            text("""INSERT INTO task_user_questions
                (workspace_id,task_id,run_id,owner_id,plan_digest,questions_json)
                VALUES(:w,:t,:r,:a,:d,CAST(:q AS jsonb))"""),
            {
                "w": owner.workspace_id,
                "t": task.task_id,
                "r": task.run_id,
                "a": owner.actor_id,
                "d": "a" * 64,
                "q": json.dumps([q.model_dump(mode="json") for q in questions]),
            },
        )
        session.execute(
            text("""UPDATE task_user_questions SET revision=2,
                answers_json=CAST(:answers AS jsonb),submitted_request_id=:request,
                submitted_at=now() WHERE workspace_id=:w AND run_id=:r AND batch_no=1"""),
            {
                "answers": json.dumps([a.model_dump() for a in answers]),
                "request": uuid4(),
                "w": owner.workspace_id,
                "r": task.run_id,
            },
        )
    follow_up = follow_up_questions(questions, answers, batch_no=2)
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, owner) as session:
            session.execute(
                text("""INSERT INTO task_user_questions
                    (workspace_id,task_id,run_id,owner_id,batch_no,plan_digest,questions_json)
                    VALUES(:w,:t,:r,:a,3,:d,CAST(:q AS jsonb))"""),
                {
                    "w": owner.workspace_id,
                    "t": task.task_id,
                    "r": task.run_id,
                    "a": owner.actor_id,
                    "d": "a" * 64,
                    "q": json.dumps([q.model_dump(mode="json") for q in follow_up]),
                },
            )
    with workspace_session(db.app, owner) as session:
        session.execute(
            text("""INSERT INTO task_user_questions
                (workspace_id,task_id,run_id,owner_id,batch_no,plan_digest,questions_json)
                VALUES(:w,:t,:r,:a,2,:d,CAST(:q AS jsonb))"""),
            {
                "w": owner.workspace_id,
                "t": task.task_id,
                "r": task.run_id,
                "a": owner.actor_id,
                "d": "a" * 64,
                "q": json.dumps([q.model_dump(mode="json") for q in follow_up]),
            },
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM task_user_questions WHERE run_id=:r"),
                {"r": task.run_id},
            )
            == 2
        )
    forged = follow_up[0].model_copy(update={"prompt": "伪造的追问"})
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, owner) as session:
            session.execute(
                text("""INSERT INTO task_user_questions
                    (workspace_id,task_id,run_id,owner_id,batch_no,plan_digest,questions_json)
                    VALUES(:w,:t,:r,:a,2,:d,CAST(:q AS jsonb))"""),
                {
                    "w": owner.workspace_id,
                    "t": task.task_id,
                    "r": task.run_id,
                    "a": owner.actor_id,
                    "d": "a" * 64,
                    "q": json.dumps([forged.model_dump(mode="json")]),
                },
            )
    invalid_task = create_task(db.app, owner, "合成无效答案批次任务")
    with workspace_session(db.app, owner) as session:
        session.execute(
            text("""INSERT INTO task_user_questions
                (workspace_id,task_id,run_id,owner_id,plan_digest,questions_json)
                VALUES(:w,:t,:r,:a,:d,CAST(:q AS jsonb))"""),
            {
                "w": owner.workspace_id,
                "t": invalid_task.task_id,
                "r": invalid_task.run_id,
                "a": owner.actor_id,
                "d": "a" * 64,
                "q": json.dumps([q.model_dump(mode="json") for q in questions]),
            },
        )
        session.execute(
            text("""UPDATE task_user_questions SET revision=2,
                answers_json=CAST(:answers AS jsonb),submitted_request_id=:request,
                submitted_at=now() WHERE workspace_id=:w AND run_id=:r AND batch_no=1"""),
            {
                "answers": json.dumps(
                    [{"question_id": questions[0].id, "status": "has_experience", "detail": ""}]
                ),
                "request": uuid4(),
                "w": owner.workspace_id,
                "r": invalid_task.run_id,
            },
        )
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, owner) as session:
            session.execute(
                text("""INSERT INTO task_user_questions
                    (workspace_id,task_id,run_id,owner_id,batch_no,plan_digest,questions_json)
                    VALUES(:w,:t,:r,:a,2,:d,CAST(:q AS jsonb))"""),
                {
                    "w": owner.workspace_id,
                    "t": invalid_task.task_id,
                    "r": invalid_task.run_id,
                    "a": owner.actor_id,
                    "d": "a" * 64,
                    "q": json.dumps([follow_up[0].model_dump(mode="json")]),
                },
            )


def test_question_export_and_erasure_follow_existing_personal_scope(db):
    owner, other = new_identity(db), new_identity(db)
    task = insert_questions(db, owner)
    insert_questions(db, other)
    assert preview_personal_deletion(db.app, owner)["counts"]["task_answers"] == 1
    exported = json.loads(export_personal_data(db.app, owner))
    assert len(exported["sections"]["task_answers"]) == 1
    assert exported["sections"]["task_answers"][0]["run_id"] == str(task.run_id)
    lease = claim_run(db.app, owner, task.run_id, "synthetic-questions")
    mark_run_finished(db.app, owner, lease, "failed", "synthetic_stop")
    assert erase_personal_data(db.app, owner, uuid4())["state"] == "completed"
    for identity, count in ((owner, 0), (other, 1)):
        assert preview_personal_deletion(db.app, identity)["counts"]["task_answers"] == count
        with workspace_session(db.app, identity, read_only=True) as session:
            assert session.scalar(text("SELECT count(*) FROM task_user_questions")) == count

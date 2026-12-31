"""Real PostgreSQL v4 answer contracts; synthetic accounts, no provider calls."""

import json
from uuid import UUID, uuid4

import pytest
from cr_core.preparation import get_role_preparation_context
from cr_core.preparation_plans import CreatePreparationPlan, create_preparation_plan
from cr_core.requirement_decisions import SaveRequirementDecision, save_requirement_decision
from cr_core.research.answer_batches import freeze_answer_batch
from cr_core.research.answer_round import freeze_answer_round
from cr_core.research.model_planning import ConsentConfig, ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_plans import ModelPlanError, create_model_plan, decide_model_plan
from cr_core.research.planning import PreparationBinding, ProfileInput
from cr_core.research.preparation_answer_adapter import (
    ADAPTER_VERSION,
    PAYLOAD_VERSION,
    answer_artifact_hashes,
)
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION as BATCH_ADAPTER_VERSION,
)
from cr_core.research.preparation_batch_adapter import (
    PAYLOAD_VERSION as BATCH_PAYLOAD_VERSION,
)
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.user_questions import (
    UserAnswer,
    follow_up_questions,
    questions_for_focus,
)
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_preparation_execution import (
    convert,
    preparation,
    source,
)
from test_preparation_execution import (
    isolated_workspace as isolated_workspace,
)
from test_preparation_model_conversion import config
from test_roles import new_identity
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


def pending_model(db, artifact, *, model_config_factory=config, resolved_self_report=False):
    owner = new_identity(db) if resolved_self_report else db.a.context
    identity, original = preparation(db, identity=owner)
    if resolved_self_report:
        role_id = UUID(original["snapshot"]["role"]["id"])
        context = get_role_preparation_context(db.app, identity, role_id)
        binding = {
            "role_revision": context["role"]["revision"],
            "role_sha256": context["role"]["content_sha256"],
            "profile_revision": context["profile"]["revision"],
            "profile_sha256": context["profile"]["content_sha256"],
        }
        for requirement in context["decisions"]:
            save_requirement_decision(
                db.app,
                identity,
                role_id,
                requirement["requirement_line"],
                SaveRequirementDecision(
                    **binding,
                    status="no_experience",
                    expected_revision=0,
                    request_id=uuid4(),
                    requirement_sha256=requirement["requirement_sha256"],
                ),
            )
        current = get_role_preparation_context(db.app, identity, role_id)
        original = create_preparation_plan(
            db.app,
            identity,
            CreatePreparationPlan(
                **binding,
                request_id=uuid4(),
                role_id=role_id,
                decisions_sha256=current["decisions_sha256"],
                deliverables=["gap_report"],
                time_budget_seconds=600,
            ),
        )
    source(db, identity, artifact)
    reviewed = convert(db, identity, original)["snapshot"]
    value = model_config_factory().model_dump()
    if model_config_factory is config:
        value.update(
            adapter_version=ADAPTER_VERSION,
            payload_version=PAYLOAD_VERSION,
            **answer_artifact_hashes(),
        )
    trusted = ConsentConfig.model_validate(value)
    task = create_model_plan(
        db.app,
        identity,
        uuid4(),
        ProfileInput.model_validate(reviewed["request"]),
        add_account(
            db,
            workspace_id=identity.workspace_id,
            owner_actor_id=identity.actor_id,
            authorized_by=identity.actor_id,
        ),
        trusted,
        quota(),
        preparation=PreparationBinding.model_validate(reviewed["preparation"]),
    )
    focus = tuple(
        PreparationFocus.model_validate(v) for v in original["snapshot"]["preparation_focus"]
    )
    questions = questions_for_focus(list(focus))
    return identity, task, trusted, questions


def batch_config():
    from cr_core.research.preparation_batch_adapter import (
        answer_batch_artifact_hashes,
    )

    value = config().model_dump()
    value.update(
        adapter_version=BATCH_ADAPTER_VERSION,
        payload_version=BATCH_PAYLOAD_VERSION,
        **answer_batch_artifact_hashes(),
    )
    return ConsentConfig.model_validate(value)


def test_resolved_job_self_reports_allow_v5_confirmation_without_repeating_questions(db, artifact):
    identity, task, trusted, questions = pending_model(
        db, artifact, model_config_factory=batch_config, resolved_self_report=True
    )
    assert not questions
    with workspace_session(db.app, identity, read_only=True) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM task_user_questions WHERE run_id=:run"),
                {"run": task["run_id"]},
            )
            == 0
        )
    confirmed = decide_model_plan(
        db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed", trusted
    )
    assert confirmed["task_status"] == "queued"
    assert "answer_batches" not in confirmed["snapshot"]


def test_confirmation_requires_completed_round_and_no_budget_or_delivery_on_failure(db, artifact):
    identity, task, trusted, questions = pending_model(db, artifact)
    assert questions
    # da0bf3d5 split an unfinished follow-up round out of MODEL_CONSENT_INVALID.
    with pytest.raises(ModelPlanError, match="interaction_answers_required"):
        decide_model_plan(
            db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed", trusted
        )
    with db.owner.connect() as c:
        for table in ("model_run_budgets", "model_run_consents", "research_outbox_events"):
            assert (
                c.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE run_id=:r"), {"r": task["run_id"]}
                )
                == 0
            )


def test_python_sql_digest_agree_and_snapshot_cannot_invent_unstored_answers(db, artifact):
    identity, task, _, questions = pending_model(db, artifact)
    frozen = freeze_answer_round(
        uuid4(), questions, [UserAnswer(question_id=q.id, status="skipped") for q in questions]
    )
    value = task["snapshot"]
    value["answer_round"] = frozen.model_dump(mode="json")
    value["plan"]["revision"] += 1
    snapshot = ModelPlanSnapshot.model_validate(value)
    with db.owner.connect() as c:
        assert (
            c.scalar(
                text("SELECT cr_preparation_answer_round_valid(CAST(:v AS jsonb))"),
                {"v": frozen.model_dump_json()},
            )
            is True
        )
        assert c.scalar(
            text("SELECT cr_model_plan_digest(CAST(:v AS jsonb))"),
            {"v": snapshot.model_dump_json()},
        ) == model_plan_digest(snapshot)
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, identity) as session:
            session.execute(
                text(
                    "UPDATE research_runs SET input_snapshot=CAST(:s AS jsonb) WHERE workspace_id=:w AND id=:r"
                ),
                {"s": snapshot.model_dump_json(), "w": identity.workspace_id, "r": task["run_id"]},
            )
    wrong = frozen.model_dump(mode="json")
    wrong["answers"][0]["status"] = "has_experience"
    with db.owner.connect() as c:
        assert (
            c.scalar(
                text("SELECT cr_preparation_answer_round_valid(CAST(:v AS jsonb))"),
                {"v": json.dumps(wrong)},
            )
            is False
        )


def test_v5_batch_snapshot_is_valid_and_digest_matches_python(db, artifact):
    from cr_core.research.model_plans import _event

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
    value = task["snapshot"]
    value["answer_batches"] = [batch.model_dump(mode="json") for batch in batches]
    value["plan"]["revision"] += 1
    snapshot = ModelPlanSnapshot.model_validate(value)
    digest = model_plan_digest(snapshot)
    batch_rows = [
        (questions, first_answers, batches[0]),
        (follow_ups, second_answers, batches[1]),
    ]
    with workspace_session(db.app, identity) as session:
        for batch_no, (batch_questions, batch_answers, batch) in enumerate(batch_rows, start=1):
            if batch_no == 1:
                assert session.scalar(
                    text("""SELECT questions_json FROM task_user_questions
                        WHERE workspace_id=:w AND run_id=:r AND batch_no=1"""),
                    {"w": identity.workspace_id, "r": task["run_id"]},
                ) == [q.model_dump(mode="json") for q in batch_questions]
            else:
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
    with workspace_session(db.app, identity, read_only=True) as session:
        assert (
            session.scalar(
                text("SELECT cr_model_plan_valid(CAST(:s AS jsonb))"),
                {"s": snapshot.model_dump_json()},
            )
            is True
        )
        assert session.scalar(
            text("SELECT cr_model_plan_digest(CAST(:s AS jsonb))"),
            {"s": snapshot.model_dump_json()},
        ) == model_plan_digest(snapshot)
        assert (
            session.scalar(
                text("""SELECT cr_preparation_item_answer_valid(
                CAST(:s AS jsonb),CAST(:focus AS jsonb),CAST(:item AS jsonb))"""),
                {
                    "s": snapshot.model_dump_json(),
                    "focus": json.dumps({"line": questions[0].requirement_line}),
                    "item": json.dumps(
                        {
                            "requirement_line": questions[0].requirement_line,
                            "answer_status": "has_experience",
                        }
                    ),
                },
            )
            is True
        )
        assert (
            session.scalar(
                text("""SELECT cr_preparation_item_answer_valid(
                CAST(:s AS jsonb),CAST(:focus AS jsonb),CAST(:item AS jsonb))"""),
                {
                    "s": snapshot.model_dump_json(),
                    "focus": json.dumps({"line": questions[0].requirement_line}),
                    "item": json.dumps(
                        {
                            "requirement_line": questions[0].requirement_line,
                            "answer_status": "unsure",
                        }
                    ),
                },
            )
            is False
        )
    for _ in range(2):
        confirmed = decide_model_plan(
            db.app,
            identity,
            UUID(task["task_id"]),
            snapshot.plan.revision,
            digest,
            "confirmed",
            trusted,
        )
        assert confirmed["task_status"] == "queued"
        assert confirmed["snapshot"]["answer_batches"] == [
            batch.model_dump(mode="json") for batch in batches
        ]
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_outbox_events WHERE run_id=:r"),
                {"r": task["run_id"]},
            )
            == 1
        )


def test_v5_empty_answer_metadata_requires_focus_without_missing_background(db):
    snapshot = {
        "plan": {"model_consent": {"processing": {"adapter_version": BATCH_ADAPTER_VERSION}}},
    }
    empty_batches = {
        **snapshot,
        "answer_batches": [],
    }
    related_focus = {"line": 1, "status": "related_background"}
    missing_focus = {"line": 1, "status": "not_mentioned"}
    legacy_focus = {**missing_focus, "self_report_status": "no_experience"}
    confirmed_focus = {**legacy_focus, "skip_background_question": True}
    uncertain_focus = {**missing_focus, "self_report_status": "unsure"}
    item_without_answer = {"requirement_line": 1}
    item_with_answer = {"requirement_line": 1, "answer_status": "has_experience"}
    # 0075: a confirmed self-report must be echoed as the item's answer status.
    item_with_self_report = {"requirement_line": 1, "answer_status": "no_experience"}

    with db.owner.connect() as connection:
        assert not connection.scalar(
            text("SELECT cr_preparation_answer_batches_valid('[]'::jsonb)")
        )
        assert connection.scalar(
            text(
                """SELECT cr_preparation_item_answer_valid(
                CAST(:snapshot AS jsonb),CAST(:focus AS jsonb),CAST(:item AS jsonb))"""
            ),
            {
                "snapshot": json.dumps(snapshot),
                "focus": json.dumps(related_focus),
                "item": json.dumps(item_without_answer),
            },
        )
        assert connection.scalar(
            text(
                """SELECT cr_preparation_item_answer_valid(
                CAST(:snapshot AS jsonb),CAST(:focus AS jsonb),CAST(:item AS jsonb))"""
            ),
            {
                "snapshot": json.dumps(snapshot),
                "focus": json.dumps(confirmed_focus),
                "item": json.dumps(item_with_self_report),
            },
        )
        for value, focus, item in (
            (snapshot, missing_focus, item_without_answer),
            (snapshot, uncertain_focus, item_without_answer),
            (snapshot, legacy_focus, item_without_answer),
            (snapshot, confirmed_focus, item_without_answer),
            (snapshot, confirmed_focus, item_with_answer),
            (snapshot, related_focus, item_with_answer),
            (empty_batches, related_focus, item_without_answer),
        ):
            assert not connection.scalar(
                text(
                    """SELECT cr_preparation_item_answer_valid(
                    CAST(:snapshot AS jsonb),CAST(:focus AS jsonb),CAST(:item AS jsonb))"""
                ),
                {
                    "snapshot": json.dumps(value),
                    "focus": json.dumps(focus),
                    "item": json.dumps(item),
                },
            )


def test_completed_round_can_be_reviewed_then_confirmed_exactly_once(db, artifact):
    identity, task, trusted, questions = pending_model(db, artifact)
    frozen = freeze_answer_round(
        uuid4(), questions, [UserAnswer(question_id=q.id, status="unsure") for q in questions]
    )
    snapshot = ModelPlanSnapshot.model_validate(task["snapshot"])
    snapshot.answer_round = frozen
    snapshot.plan.revision += 1
    digest = model_plan_digest(snapshot)
    from cr_core.research.model_plans import _event

    with workspace_session(db.app, identity) as session:
        params = {
            "w": identity.workspace_id,
            "a": identity.actor_id,
            "t": task["task_id"],
            "r": task["run_id"],
            "d": snapshot.preparation.draft_digest,
            "q": json.dumps([q.model_dump() for q in questions]),
            "answers": json.dumps([a.model_dump() for a in frozen.answers]),
            "key": frozen.round_id,
            "s": snapshot.model_dump_json(),
        }
        session.execute(
            text("""UPDATE task_user_questions SET answers_json=CAST(:answers AS jsonb),
                submitted_at=now(),submitted_request_id=:key,revision=revision+1
                WHERE workspace_id=:w AND run_id=:r"""),
            params,
        )
        session.execute(
            text(
                "UPDATE research_runs SET input_snapshot=CAST(:s AS jsonb) WHERE workspace_id=:w AND id=:r"
            ),
            params,
        )
        session.execute(
            text("UPDATE research_tasks SET version=version+1 WHERE workspace_id=:w AND id=:t"),
            params,
        )
        _event(
            session,
            identity,
            UUID(task["task_id"]),
            UUID(task["run_id"]),
            2,
            digest,
            "pending_confirmation",
        )
    for _ in range(2):
        confirmed = decide_model_plan(
            db.app, identity, UUID(task["task_id"]), 2, digest, "confirmed", trusted
        )
        assert confirmed["task_status"] == "queued"
        assert confirmed["snapshot"]["answer_round"] == frozen.model_dump(mode="json")
    with db.owner.connect() as c:
        assert (
            c.scalar(
                text("SELECT count(*) FROM research_outbox_events WHERE run_id=:r"),
                {"r": task["run_id"]},
            )
            == 1
        )

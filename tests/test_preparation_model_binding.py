"""Reviewed preparation choices survive model consent and revision, without a provider call."""

import json
from copy import deepcopy
from uuid import uuid4

import pytest
from cr_core.research.answer_batches import freeze_answer_batch
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import ModelPlanSnapshot, model_plan_digest, model_plan_payload
from cr_core.research.model_plans import create_model_plan, decide_model_plan, revise_model_plan
from cr_core.research.planning import PlanContent, PreparationBinding, ProfileInput
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.tasks import ResearchTaskError
from cr_core.research.user_questions import UserAnswer, follow_up_questions, questions_for_focus
from cr_core.tenancy import workspace_session
from pydantic import ValidationError
from sqlalchemy import text
from test_database import db as db
from test_model_plan_consent import add_account, quota, snapshot_document
from test_model_planning import synthetic_config, synthetic_snapshot
from test_research_planning import SOURCE, profile_input


def binding():
    return {
        "retrieval_strategy": "published-keyword-v1",
        "draft_id": str(uuid4()),
        "draft_digest": "a" * 64,
        "role_id": str(uuid4()),
        "role_revision": 1,
        "profile_version_id": str(uuid4()),
        "profile_revision": 1,
        "deliverables": ["gap_report", "interview_checklist"],
        "time_budget_seconds": 1200,
        "source_version_ids": [str(uuid4())],
        "background_fragments_total": 2,
    }


def test_absent_binding_preserves_historical_payload_and_json():
    snapshot = synthetic_snapshot()
    assert set(snapshot.model_dump()) == {"schema_version", "request", "plan"}
    original = {
        "schema_version": snapshot.schema_version,
        "request": snapshot.request.model_dump(mode="json"),
        "revision": snapshot.plan.revision,
        "content": snapshot.plan.content.model_dump(mode="json"),
        "model_consent": snapshot.plan.model_consent.model_dump(mode="json"),
    }
    assert model_plan_payload(snapshot) == original
    assert model_plan_digest(snapshot) == canonical_sha256(original)


def test_v5_answer_batches_are_ordered_and_included_in_plan_digest():
    focus = [
        PreparationFocus(
            line=1,
            role_requirement="PostgreSQL 查询优化",
            status="not_mentioned",
            related_background=[],
        )
    ]
    questions = questions_for_focus(focus)
    first_answers = [
        UserAnswer(question_id=questions[0].id, status="has_experience", detail="优化慢查询")
    ]
    follow_up = follow_up_questions(questions, first_answers, batch_no=2)
    batches = [
        freeze_answer_batch(uuid4(), 1, questions, first_answers),
        freeze_answer_batch(
            uuid4(), 2, follow_up, [UserAnswer(question_id=follow_up[0].id, status="unsure")]
        ),
    ]
    document = synthetic_snapshot().model_dump(mode="json")
    document["preparation"] = binding()
    document["plan"]["model_consent"]["processing"].update(
        adapter_version="deepseek-strict-preparation-report-v5",
        payload_version="preparation-report-payload-v5",
    )
    document["answer_batches"] = [batch.model_dump(mode="json") for batch in batches]

    snapshot = ModelPlanSnapshot.model_validate(document)
    payload = model_plan_payload(snapshot)

    assert payload["answer_batches"] == document["answer_batches"]
    assert model_plan_digest(snapshot) == canonical_sha256(payload)
    changed_document = snapshot.model_dump(mode="json")
    changed_document["answer_batches"][1]["round_id"] = str(uuid4())
    changed = ModelPlanSnapshot.model_validate(changed_document)
    assert model_plan_digest(changed) != model_plan_digest(snapshot)


def test_answer_batches_cannot_be_bound_to_a_legacy_or_v4_plan():
    document = synthetic_snapshot().model_dump(mode="json")
    document["answer_batches"] = []
    with pytest.raises(ValidationError):
        ModelPlanSnapshot.model_validate(document)


@pytest.mark.parametrize(
    "key,value",
    [
        ("draft_id", str(uuid4())),
        ("draft_digest", "b" * 64),
        ("role_id", str(uuid4())),
        ("role_revision", 2),
        ("profile_version_id", str(uuid4())),
        ("profile_revision", 2),
        ("deliverables", ["skill_recommendations"]),
        ("source_version_ids", [str(uuid4())]),
        ("background_fragments_total", 3),
    ],
)
def test_each_preparation_choice_is_in_reviewed_digest(key, value):
    document = synthetic_snapshot().model_dump(mode="json")
    document["preparation"] = binding()
    original = ModelPlanSnapshot.model_validate(document)
    assert model_plan_payload(original)["preparation"] == document["preparation"]
    document["preparation"][key] = value
    assert model_plan_digest(ModelPlanSnapshot.model_validate(document)) != model_plan_digest(
        original
    )
    original.plan.status = "confirmed"
    assert model_plan_digest(original) == canonical_sha256(model_plan_payload(original))


INVALID_CHANGES = [
    ((), None),
    (("extra",), True),
    (("draft_id",), "invalid"),
    (("draft_digest",), "g" * 64),
    (("role_revision",), True),
    (("profile_revision",), 100001),
    (("retrieval_strategy",), "fetch-latest"),
    (("deliverables",), []),
    (("deliverables",), ["gap_report", "gap_report"]),
    (("deliverables",), ["invented"]),
    (("source_version_ids",), []),
    (("source_version_ids",), [str(uuid4()), str(uuid4())]),
    (("source_version_ids",), ["invalid"]),
    (("time_budget_seconds",), 600),
    (("time_budget_seconds",), 1200.0),
    (("background_fragments_total",), 1),
    (("background_fragments_total",), None),
]


def change(document, path, value):
    if not path:
        document["preparation"] = value
    else:
        document["preparation"][path[0]] = value


@pytest.mark.parametrize("path,value", INVALID_CHANGES)
def test_python_rejects_invalid_binding(path, value):
    document = synthetic_snapshot().model_dump(mode="json")
    document["preparation"] = binding()
    change(document, path, value)
    # Optional metadata normalizes null to absence; persisted SQL snapshots must
    # use that normalized representation.
    if not path:
        assert "preparation" not in ModelPlanSnapshot.model_validate(document).model_dump()
        return
    if path == ("time_budget_seconds",) and type(value) is float:
        normalized = ModelPlanSnapshot.model_validate(document).model_dump(mode="json")
        assert type(normalized["preparation"]["time_budget_seconds"]) is int
        return
    if path == ("background_fragments_total",) and value is None:
        normalized = ModelPlanSnapshot.model_validate(document).model_dump(mode="json")
        assert "background_fragments_total" not in normalized["preparation"]
        return
    with pytest.raises(ValidationError):
        ModelPlanSnapshot.model_validate(document)


@pytest.mark.integration
def test_postgres_binding_validation_and_digest_match_python(db):
    document = snapshot_document(db, add_account(db))
    document["preparation"] = binding()
    variants = [
        document,
        {
            **document,
            "preparation": {
                key: value
                for key, value in document["preparation"].items()
                if key != "background_fragments_total"
            },
        },
    ]
    for valid in variants:
        snapshot = ModelPlanSnapshot.model_validate(valid)
        with workspace_session(db.app, db.a.context) as session:
            assert (
                session.scalar(
                    text("SELECT cr_model_plan_valid(CAST(:s AS jsonb))"), {"s": json.dumps(valid)}
                )
                is True
            )
            assert session.scalar(
                text("SELECT cr_model_plan_digest(CAST(:s AS jsonb))"), {"s": json.dumps(valid)}
            ) == model_plan_digest(snapshot)
    for path, value in INVALID_CHANGES:
        invalid = deepcopy(document)
        change(invalid, path, value)
        with workspace_session(db.app, db.a.context) as session:
            assert (
                session.scalar(
                    text("SELECT cr_model_plan_valid(CAST(:s AS jsonb))"),
                    {"s": json.dumps(invalid)},
                )
                is False
            ), (path, value)


@pytest.mark.integration
def test_model_plan_preserves_binding_on_revision_and_confirmation(db):
    account_id, task_id = add_account(db), uuid4()
    request = ProfileInput.model_validate(profile_input())
    preparation = PreparationBinding.model_validate(binding())
    args = (db.app, db.a.context, task_id, request, account_id, synthetic_config(), quota())
    draft = create_model_plan(*args, preparation=preparation)
    assert create_model_plan(*args, preparation=preparation)["run_id"] == draft["run_id"]
    with pytest.raises(ResearchTaskError, match="task_id_conflict"):
        create_model_plan(*args)
    changed = preparation.model_copy(update={"role_revision": 2})
    with pytest.raises(ResearchTaskError, match="task_id_conflict"):
        create_model_plan(*args, preparation=changed)
    content = PlanContent.model_validate(draft["snapshot"]["plan"]["content"])
    invalid = content.model_copy(deep=True)
    invalid.budget.timeout_seconds = 600
    with pytest.raises(ResearchTaskError, match="model_plan_invalid"):
        revise_model_plan(
            db.app, db.a.context, task_id, 1, invalid, account_id, synthetic_config(), quota()
        )
    invalid = content.model_copy(update={"source_urls": [SOURCE.replace("a" * 40, "b" * 40)]})
    with pytest.raises(ResearchTaskError, match="model_plan_invalid"):
        revise_model_plan(
            db.app, db.a.context, task_id, 1, invalid, account_id, synthetic_config(), quota()
        )
    content.gap_questions = ["确认岗位要求与个人背景的差距"]
    revised = revise_model_plan(
        db.app, db.a.context, task_id, 1, content, account_id, synthetic_config(), quota()
    )
    assert revised["revision"] == 2
    assert revised["snapshot"]["preparation"] == preparation.model_dump(mode="json")
    confirmed = decide_model_plan(
        db.app, db.a.context, task_id, 2, revised["digest"], "confirmed", synthetic_config()
    )
    assert confirmed["plan_status"] == "confirmed"
    assert confirmed["digest"] == revised["digest"]
    assert confirmed["snapshot"]["preparation"] == revised["snapshot"]["preparation"]

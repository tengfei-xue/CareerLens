"""Offline v4 contract; not live provider or integrated worker acceptance."""

import json
from uuid import uuid4

import pytest
from cr_core.research.answer_round import freeze_answer_round
from cr_core.research.generation import GenerationConfig, GenerationError
from cr_core.research.model_planning import (
    ConsentConfig,
    ModelPlanSnapshot,
    assemble_consent,
    model_plan_digest,
)
from cr_core.research.model_preparation import ModelPreparationReport
from cr_core.research.preparation_answer_adapter import (
    ADAPTER_VERSION,
    PAYLOAD_VERSION,
    answer_artifact_hashes,
    draft_answered_report,
    prepare_answered_report,
)
from cr_core.research.user_questions import UserAnswer, questions_for_focus
from pydantic import ValidationError
from test_model_planning import synthetic_account
from test_preparation_adapter import inputs
from test_report_generation import budget


def answered():
    snapshot, context, refs, result, config = inputs()
    config.update(
        adapter_version=ADAPTER_VERSION, payload_version=PAYLOAD_VERSION, **answer_artifact_hashes()
    )
    consent = assemble_consent(
        synthetic_account(), ConsentConfig.model_validate(config), snapshot.plan.model_consent.quota
    )
    questions = questions_for_focus(list(context.focus))
    frozen = freeze_answer_round(
        uuid4(),
        questions,
        [
            UserAnswer(question_id=q.id, status="has_experience", detail="做过双连接锁等待实验")
            for q in questions
        ],
    )
    value = snapshot.model_dump(mode="json")
    value["plan"]["model_consent"] = consent.model_dump(mode="json")
    value["answer_round"] = frozen.model_dump(mode="json")
    return ModelPlanSnapshot.model_validate(value), context, refs, result, config


def prepare(snapshot, context, refs, config, **changes):
    return prepare_answered_report(
        snapshot, refs, GenerationConfig(**changes), budget(), context, authorization_config=config
    )


def test_v4_approval_from_before_provider_change_requires_new_confirmation():
    snapshot, context, refs, _, config = answered()
    config["payload_builder_sha256"] = (
        "f46fa3a614d07766eefc788ac08d61a0ed66edb9be132aff3aee4c8316c5bdb9"
    )
    consent = assemble_consent(
        synthetic_account(), ConsentConfig.model_validate(config), snapshot.plan.model_consent.quota
    )
    value = snapshot.model_dump(mode="json")
    value["plan"]["model_consent"] = consent.model_dump(mode="json")
    historical_snapshot = ModelPlanSnapshot.model_validate(value)

    with pytest.raises(GenerationError, match="model_config_mismatch") as failure:
        prepare(historical_snapshot, context, refs, config)
    assert failure.value.outcome == "not_sent"


def test_only_confirmed_answers_enter_payload_and_server_restores_status():
    snapshot, context, refs, result, config = answered()
    prepared = prepare(snapshot, context, refs, config)
    wire = json.loads(prepared.payload)["messages"][1]["content"]
    requirements = json.loads(wire)["preparation"]["requirements"]
    assert "background_supplement" not in requirements[0]
    assert requirements[1]["background_supplement"] == {
        "answer_status": "has_experience",
        "detail": "做过双连接锁等待实验",
    }
    assert str(snapshot.answer_round.round_id) not in wire
    assert snapshot.answer_round.questions[0].id not in wire
    report = draft_answered_report(
        prepared, ModelPreparationReport.model_validate(result), lambda r: r.text
    )
    for section in report.body["preparation"]["sections"]:
        assert "answer_status" not in section["items"][0]
        assert section["items"][1]["answer_status"] == "has_experience"
        assert section["items"][1]["background_status"] == "not_mentioned"
    assert report.body["adapter"] == ADAPTER_VERSION


def test_answer_content_and_round_identity_are_in_plan_digest():
    snapshot, _, _, _, _ = answered()
    original = model_plan_digest(snapshot)
    questions = tuple(snapshot.answer_round.questions)
    for answer in [
        UserAnswer(question_id=questions[0].id, status="no_experience"),
        UserAnswer(question_id=questions[0].id, status="skipped"),
    ]:
        value = snapshot.model_dump(mode="json")
        value["answer_round"] = freeze_answer_round(uuid4(), questions, [answer]).model_dump(
            mode="json"
        )
        assert model_plan_digest(ModelPlanSnapshot.model_validate(value)) != original


@pytest.mark.parametrize(
    "change", ["missing", "wrong_focus", "pending", "old_adapter", "changed_builder"]
)
def test_unconfirmed_or_incompatible_input_is_never_sent(change):
    snapshot, context, refs, _, config = answered()
    if change == "missing":
        snapshot.answer_round = None
    elif change == "wrong_focus":
        context.focus[1].__dict__["role_requirement"] = "different role"
    elif change == "pending":
        snapshot.plan.status = "pending_confirmation"
    elif change == "old_adapter":
        config["adapter_version"] = "deepseek-strict-preparation-report-v3"
    else:
        config["payload_builder_sha256"] = "0" * 64
    with pytest.raises(GenerationError) as failure:
        prepare(snapshot, context, refs, config)
    assert failure.value.outcome == "not_sent"


def test_answers_cannot_attach_to_historical_adapter():
    snapshot, _, _, _, _ = answered()
    value = snapshot.model_dump(mode="json")
    value["plan"]["model_consent"]["processing"].update(
        adapter_version="deepseek-strict-preparation-report-v3",
        payload_version="preparation-report-payload-v3",
    )
    with pytest.raises(ValidationError, match="Answer round requires"):
        ModelPlanSnapshot.model_validate(value)


def test_request_size_includes_supplemental_text():
    snapshot, context, refs, _, config = answered()
    prepared = prepare(snapshot, context, refs, config)
    with pytest.raises(GenerationError, match="model_input_too_large"):
        prepare(snapshot, context, refs, config, max_request_bytes=len(prepared.payload) - 1)

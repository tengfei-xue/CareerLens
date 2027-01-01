"""Offline v5 batch adapter contract; no provider calls."""

import json
from dataclasses import replace
from uuid import uuid4

import pytest
from cr_core.research.answer_batches import freeze_answer_batch, validate_answer_batches
from cr_core.research.generation import GenerationConfig, GenerationError
from cr_core.research.model_planning import (
    ConsentConfig,
    ModelPlanSnapshot,
    assemble_consent,
)
from cr_core.research.model_preparation import ModelPreparationReport
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION,
    FOLLOWUP_ARTIFACTS,
    FOLLOWUP_SYSTEM_PROMPT,
    LEGACY_ARTIFACT_HASHES,
    PAYLOAD_VERSION,
    answer_batch_artifact_hashes,
    draft_batched_preparation_report,
    prepare_batched_preparation_report,
)
from cr_core.research.preparation_context import EXPERIENCE_ACTION
from cr_core.research.preparation_report import BackgroundLink
from cr_core.research.user_questions import UserAnswer, follow_up_questions, questions_for_focus
from test_model_planning import synthetic_account
from test_preparation_adapter import inputs
from test_report_generation import budget


def confirmed_v5():
    snapshot, context, refs, result, config = inputs()
    config.update(
        adapter_version=ADAPTER_VERSION,
        payload_version=PAYLOAD_VERSION,
        **answer_batch_artifact_hashes(),
    )
    consent = assemble_consent(
        synthetic_account(), ConsentConfig.model_validate(config), snapshot.plan.model_consent.quota
    )
    document = snapshot.model_dump(mode="json")
    document["plan"]["model_consent"] = consent.model_dump(mode="json")
    return ModelPlanSnapshot.model_validate(document), context, refs, result, config


def answered():
    snapshot, context, refs, result, config = confirmed_v5()
    questions = questions_for_focus(list(context.focus))
    first_answers = [
        UserAnswer(question_id=q.id, status="has_experience", detail="完成对应技术实践")
        for q in questions
    ]
    follow_ups = follow_up_questions(questions, first_answers, batch_no=2)
    batches = [
        freeze_answer_batch(uuid4(), 1, questions, first_answers),
        freeze_answer_batch(
            uuid4(),
            2,
            follow_ups,
            [
                UserAnswer(question_id=q.id, status="unsure", detail="暂时没有可量化结果")
                for q in follow_ups
            ],
        ),
    ]
    document = snapshot.model_dump(mode="json")
    document["answer_batches"] = [batch.model_dump(mode="json") for batch in batches]
    return ModelPlanSnapshot.model_validate(document), context, refs, result, config


def prepare(snapshot, context, refs, config, **changes):
    return prepare_batched_preparation_report(
        snapshot,
        refs,
        GenerationConfig(**changes),
        budget(),
        context,
        authorization_config=config,
    )


def test_v5_payload_merges_batches_in_order_without_exposing_batch_ids():
    snapshot, context, refs, result, config = answered()

    prepared = prepare(snapshot, context, refs, config)

    wire = json.loads(prepared.payload)
    wire_text = prepared.payload.decode("utf-8")
    document = json.loads(wire["messages"][1]["content"])
    supplements = [
        item["background_supplement"]
        for item in document["preparation"]["requirements"]
        if item.get("background_supplement")
    ]
    assert supplements
    assert "完成对应技术实践" in supplements[0]["detail"]
    assert "暂时没有可量化结果" in supplements[0]["detail"]
    assert all(str(batch.round_id) not in wire_text for batch in snapshot.answer_batches)
    assert all(
        question.id not in wire_text
        for batch in snapshot.answer_batches
        for question in batch.questions
    )

    report = draft_batched_preparation_report(
        prepared, ModelPreparationReport.model_validate(result), lambda ref: ref.text
    )
    assert report.body["adapter"] == ADAPTER_VERSION
    assert all(
        item["answer_status"] == "has_experience"
        for section in report.body["preparation"]["sections"]
        for item in section["items"]
        if item["requirement_line"]
        in {q.requirement_line for q in questions_for_focus(list(context.focus))}
    )


def test_v5_restores_requirement_order_without_moving_actions_or_citations():
    snapshot, context, refs, result, config = answered()
    prepared = prepare(snapshot, context, refs, config)
    expected = draft_batched_preparation_report(
        prepared, ModelPreparationReport.model_validate(result), lambda ref: ref.text
    )
    for section in result["sections"]:
        section["items"].reverse()
    reversed_result = ModelPreparationReport.model_validate(result)
    actual = draft_batched_preparation_report(prepared, reversed_result, lambda ref: ref.text)

    assert actual.body["preparation"] == expected.body["preparation"]
    assert [item.requirement_line for item in reversed_result.sections[0].items] == [2, 1]


@pytest.mark.parametrize("problem", ["missing", "duplicate", "unknown"])
def test_v5_rejects_unbound_requirement_numbers(problem):
    snapshot, context, refs, result, config = answered()
    prepared = prepare(snapshot, context, refs, config)
    items = result["sections"][0]["items"]
    if problem == "missing":
        items.pop()
    elif problem == "duplicate":
        items[1]["requirement_line"] = items[0]["requirement_line"]
    else:
        items[1]["requirement_line"] = 99

    with pytest.raises(GenerationError, match="model_output_rejected"):
        draft_batched_preparation_report(
            prepared, ModelPreparationReport.model_validate(result), lambda ref: ref.text
        )


def test_empty_batches_are_accepted_only_without_initial_questions():
    _, context, _, _, _ = confirmed_v5()
    questions = questions_for_focus(list(context.focus))
    assert questions

    with pytest.raises(ValueError, match="answer_batches_invalid"):
        validate_answer_batches(questions, ())
    validate_answer_batches((), ())


def test_v5_report_with_zero_questions_does_not_invent_answers():
    snapshot, context, refs, result, config = confirmed_v5()
    related_focus = tuple(
        item.model_copy(
            update={
                "status": "related_background",
                "related_background": [BackgroundLink(id=f"line-{item.line}", title="已有背景")],
            }
        )
        for item in context.focus
    )
    context = replace(context, focus=related_focus)
    assert questions_for_focus(list(context.focus)) == ()

    prepared = prepare(snapshot, context, refs, config)

    assert prepared.answer_batches == ()
    document = json.loads(json.loads(prepared.payload)["messages"][1]["content"])
    assert all(
        "background_supplement" not in item for item in document["preparation"]["requirements"]
    )
    report = draft_batched_preparation_report(
        prepared, ModelPreparationReport.model_validate(result), lambda ref: ref.text
    )
    assert all(
        "answer_status" not in item
        for section in report.body["preparation"]["sections"]
        for item in section["items"]
    )


def test_v5_report_requires_batches_when_focus_has_questions():
    snapshot, context, refs, _, config = confirmed_v5()
    assert questions_for_focus(list(context.focus))

    with pytest.raises(GenerationError, match="model_input_invalid"):
        prepare(snapshot, context, refs, config)


@pytest.mark.parametrize("change", ["pending", "wrong_hash", "legacy_round"])
def test_v5_adapter_rejects_unconfirmed_or_incompatible_input_before_send(change):
    snapshot, context, refs, _, config = answered()
    if change == "pending":
        snapshot.plan.status = "pending_confirmation"
    elif change == "wrong_hash":
        config["payload_builder_sha256"] = "0" * 64
    else:
        snapshot.answer_round = snapshot.answer_batches[0]

    with pytest.raises((GenerationError, ValueError)):
        prepare(snapshot, context, refs, config)


def test_v5_accepts_retained_enhanced_artifact_hashes():
    snapshot, context, refs, _, config = answered()
    config.update(LEGACY_ARTIFACT_HASHES[1])
    consent = assemble_consent(
        synthetic_account(),
        ConsentConfig.model_validate(config),
        snapshot.plan.model_consent.quota,
    )
    document = snapshot.model_dump(mode="json")
    document["plan"]["model_consent"] = consent.model_dump(mode="json")
    retained = ModelPlanSnapshot.model_validate(document)

    prepared = prepare(retained, context, refs, config)

    assert prepared.followups_enabled is False


def test_v5_followup_answer_on_related_background_publishes_instead_of_unknown():
    snapshot, context, refs, result, config = confirmed_v5()
    related_focus = tuple(
        item.model_copy(
            update={
                "status": "related_background",
                "related_background": [
                    BackgroundLink(id=f"line-{item.line}", title="交易链路项目")
                ],
            }
        )
        for item in context.focus
    )
    context = replace(
        context,
        focus=related_focus,
        self_reports={
            item.line: UserAnswer(
                question_id="a" * 24, status="has_experience", detail="负责交易链路压测"
            )
            for item in related_focus
        },
    )
    prepared = prepare(snapshot, context, refs, config)

    report = draft_batched_preparation_report(
        prepared, ModelPreparationReport.model_validate(result), lambda ref: ref.text
    )

    items = [
        item for section in report.body["preparation"]["sections"] for item in section["items"]
    ]
    assert all(item["background_status"] == "related_background" for item in items)
    assert all(item["related_background"] for item in items)
    assert all(item["answer_status"] == "has_experience" for item in items)


def test_v5_supplement_leads_only_the_self_check_section():
    snapshot, context, refs, result, config = answered()
    context = replace(
        context,
        self_reports={
            item.line: UserAnswer(
                question_id="a" * 24, status="has_experience", detail="负责交易链路压测"
            )
            for item in context.focus
        },
    )
    prepared = prepare(snapshot, context, refs, config)

    report = draft_batched_preparation_report(
        prepared, ModelPreparationReport.model_validate(result), lambda ref: ref.text
    )

    for section in report.body["preparation"]["sections"]:
        for item in section["items"]:
            supplement = next(
                action for action in item["actions"] if action.startswith(EXPERIENCE_ACTION)
            )
            assert "这段自述不等于能力已验证" not in supplement
            if section["kind"] == "gap_report":
                assert item["actions"][0] == supplement
            else:
                assert item["actions"][-1] == supplement
                assert not item["actions"][0].startswith(EXPERIENCE_ACTION)


def test_section_ids_are_the_single_source_of_claims_for_new_v5_plans():
    import hashlib

    snapshot, context, refs, _, config = answered()
    current = prepare(snapshot, context, refs, config)
    content = json.loads(current.payload)["messages"][0]["content"]
    assert '"claims": []' in content and "evidence_ids" in content
    assert current.followups_enabled
    config.update(FOLLOWUP_ARTIFACTS)
    consent = assemble_consent(
        synthetic_account(), ConsentConfig.model_validate(config), snapshot.plan.model_consent.quota
    )
    document = snapshot.model_dump(mode="json")
    document["plan"]["model_consent"] = consent.model_dump(mode="json")
    previous = prepare(ModelPlanSnapshot.model_validate(document), context, refs, config)
    old_prompt = json.loads(previous.payload)["messages"][0]["content"]
    assert old_prompt == FOLLOWUP_SYSTEM_PROMPT
    assert hashlib.sha256(old_prompt.encode()).hexdigest() == FOLLOWUP_ARTIFACTS["prompt_version"]
    assert previous.followups_enabled

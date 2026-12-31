"""Completed rounds cannot silently change the personal data being confirmed."""

from uuid import uuid4

import pytest
from cr_core.research.answer_batches import (
    answers_for_focus_batches,
    freeze_answer_batch,
    validate_answer_batches,
)
from cr_core.research.answer_round import PreparationAnswerRound, freeze_answer_round
from cr_core.research.user_questions import UserAnswer, follow_up_questions, questions_for_focus
from pydantic import ValidationError
from test_user_questions import missing


def completed():
    focus = (missing(), missing(2, "Redis"))
    questions = questions_for_focus(list(focus))
    answers = [
        UserAnswer(question_id=questions[0].id, status="has_experience", detail="做过慢查询优化"),
        UserAnswer(question_id=questions[1].id, status="skipped"),
    ]
    return focus, freeze_answer_round(uuid4(), questions, list(reversed(answers)))


def test_round_restores_original_order_and_preserves_skipped_as_unknown():
    focus, round_value = completed()
    restored = PreparationAnswerRound.model_validate_json(round_value.model_dump_json())
    answers = restored.answers_for_focus(focus)
    assert answers[1].detail == "做过慢查询优化"
    assert answers[2].status == "skipped"
    assert answers[2].detail == ""
    with pytest.raises(ValueError, match="interaction_questions_conflict"):
        restored.answers_for_focus((missing(text="changed role"), *focus[1:]))


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["answers"][0].update(detail="new private data"),
        lambda r: r["questions"][0].update(requirement="different requirement"),
        lambda r: r["answers"].reverse(),
        lambda r: r["answers"].pop(),
        lambda r: r["answers"].append(r["answers"][0]),
        lambda r: r.update(questions_digest="0" * 64),
        lambda r: r.update(answers_digest="0" * 64),
        lambda r: r.update(round_id="invalid"),
        lambda r: r.update(implicitly_verified=True),
    ],
)
def test_changed_or_incomplete_round_fails_closed(change):
    _, round_value = completed()
    value = round_value.model_dump(mode="json")
    change(value)
    with pytest.raises(ValidationError):
        PreparationAnswerRound.model_validate(value)


@pytest.mark.parametrize("detail", ["api_key=private", "password: private", "bad\x00text"])
def test_model_bound_answers_reject_credentials_and_invalid_json_text(detail):
    questions = questions_for_focus([missing()])
    with pytest.raises(ValueError):
        freeze_answer_round(
            uuid4(),
            questions,
            [UserAnswer(question_id=questions[0].id, status="has_experience", detail=detail)],
        )


def test_validation_message_does_not_expose_private_answers():
    _, round_value = completed()
    value = round_value.model_dump(mode="json")
    private = "private-supplement-must-not-appear"
    value["answers"][0]["detail"] = private
    with pytest.raises(ValidationError) as failure:
        PreparationAnswerRound.model_validate(value)
    assert private not in str(failure.value)


def test_answer_batches_are_sequentially_bound_and_merge_without_inventing_status():
    focus = (missing(),)
    initial = questions_for_focus(list(focus))
    initial_answers = [
        UserAnswer(question_id=initial[0].id, status="has_experience", detail="做过数据库优化")
    ]
    follow_up = follow_up_questions(initial, initial_answers, batch_no=2)
    follow_up_answers = [
        UserAnswer(question_id=follow_up[0].id, status="has_experience", detail="负责慢查询治理")
    ]
    result_questions = follow_up_questions(follow_up, follow_up_answers, batch_no=3)
    result_answers = [
        UserAnswer(
            question_id=result_questions[0].id, status="has_experience", detail="平均延迟下降"
        )
    ]
    batches = (
        freeze_answer_batch(uuid4(), 1, initial, initial_answers),
        freeze_answer_batch(uuid4(), 2, follow_up, follow_up_answers),
        freeze_answer_batch(uuid4(), 3, result_questions, result_answers),
    )

    validate_answer_batches(initial, batches)
    merged = answers_for_focus_batches(focus, batches)

    assert merged[1].status == "has_experience"
    assert "做过数据库优化" in merged[1].detail
    assert "负责慢查询治理" in merged[1].detail
    assert "平均延迟下降" in merged[1].detail


def test_answer_batches_reject_gaps_reordering_and_unearned_followups():
    initial = questions_for_focus([missing()])
    first_answer = [
        UserAnswer(question_id=initial[0].id, status="has_experience", detail="做过优化")
    ]
    follow_up = follow_up_questions(initial, first_answer, batch_no=2)
    first = freeze_answer_batch(uuid4(), 1, initial, first_answer)
    second = freeze_answer_batch(
        uuid4(),
        2,
        follow_up,
        [UserAnswer(question_id=follow_up[0].id, status="unsure")],
    )

    with pytest.raises(ValueError, match="answer_batches_invalid"):
        validate_answer_batches(initial, (second, first))
    with pytest.raises(ValueError, match="answer_batches_invalid"):
        validate_answer_batches(initial, (first,))

    no_experience = [UserAnswer(question_id=initial[0].id, status="unsure")]
    unrelated = freeze_answer_batch(uuid4(), 1, initial, no_experience)
    with pytest.raises(ValueError, match="answer_batches_invalid"):
        validate_answer_batches(initial, (unrelated, second))

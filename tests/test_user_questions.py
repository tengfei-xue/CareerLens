"""Self-reported experience must stay distinct from missing or skipped answers."""

import pytest
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.user_questions import (
    UserAnswer,
    follow_up_questions,
    questions_for_focus,
    validate_answers,
)
from pydantic import ValidationError


def missing(line=1, text="PostgreSQL 查询优化"):
    return PreparationFocus(
        line=line, role_requirement=text, status="not_mentioned", related_background=[]
    )


def test_questions_preserve_real_requirement_and_do_not_claim_user_lacks_skill():
    related = PreparationFocus(
        line=2,
        role_requirement="Python",
        status="related_background",
        related_background=[{"id": "p1", "title": "项目"}],
    )
    questions = questions_for_focus([missing(), related])
    assert len(questions) == 1
    assert questions[0].requirement == "PostgreSQL 查询优化"
    assert questions[0].reason == "background_not_mentioned"
    assert questions[0].can_skip
    assert "实际做过" in questions[0].prompt
    assert "缺乏" not in questions[0].prompt
    assert questions == questions_for_focus([missing(), related])
    assert questions[0].id != questions_for_focus([missing(text="Redis")])[0].id


def test_resolved_self_reports_do_not_consume_question_slots():
    focus = [
        missing(1).model_copy(
            update={"self_report_status": "has_experience", "skip_background_question": True}
        ),
        missing(2).model_copy(
            update={"self_report_status": "no_experience", "skip_background_question": True}
        ),
        missing(3).model_copy(update={"self_report_status": "unsure"}),
        missing(4),
        missing(5).model_copy(update={"self_report_status": "no_experience"}),
    ]
    assert [question.requirement_line for question in questions_for_focus(focus)] == [3, 4, 5]


def test_question_batch_is_bounded_and_keeps_original_line_identity():
    questions = questions_for_focus([missing(i, f"技术要求{i}") for i in range(1, 21)])
    assert [q.requirement_line for q in questions] == list(range(1, 9))
    assert len({q.id for q in questions}) == 8
    assert questions_for_focus([]) == ()
    with pytest.raises(ValueError, match="duplicate_requirement_line"):
        questions_for_focus([missing(), missing()])


@pytest.mark.parametrize("status", ["no_experience", "unsure", "skipped"])
def test_user_can_continue_without_inventing_experience(status):
    questions = questions_for_focus([missing()])
    answer = UserAnswer(question_id=questions[0].id, status=status)
    assert validate_answers(questions, [answer], final=True) == (answer,)
    assert answer.detail == ""


def test_draft_may_be_partial_but_final_must_resolve_displayed_questions():
    questions = questions_for_focus([missing(1), missing(2, "Redis")])
    answer = UserAnswer(
        question_id=questions[1].id, status="has_experience", detail="  做过缓存失效演练  "
    )
    assert answer.detail == "做过缓存失效演练"
    assert validate_answers(questions, [answer], final=False) == (answer,)
    with pytest.raises(ValueError, match="answers_incomplete"):
        validate_answers(questions, [answer], final=True)
    skipped = UserAnswer(question_id=questions[0].id, status="skipped")
    assert validate_answers(questions, [answer, skipped], final=True) == (skipped, answer)


def test_foreign_or_duplicate_answers_cannot_satisfy_questions():
    questions = questions_for_focus([missing()])
    answer = UserAnswer(question_id=questions[0].id, status="unsure")
    with pytest.raises(ValueError, match="duplicate_answer"):
        validate_answers(questions, [answer, answer], final=False)
    foreign = UserAnswer(question_id="a" * 24, status="unsure")
    with pytest.raises(ValueError, match="answer_question_mismatch"):
        validate_answers(questions, [foreign], final=False)


def test_follow_up_questions_advance_only_for_reported_experience_and_keep_batch_identity():
    questions = questions_for_focus([missing(), missing(2, "Redis")])
    answers = [
        UserAnswer(question_id=questions[0].id, status="has_experience", detail="做过优化"),
        UserAnswer(question_id=questions[1].id, status="no_experience"),
    ]

    follow_up = follow_up_questions(questions, answers, batch_no=2)

    assert len(follow_up) == 1
    assert follow_up[0].requirement_line == questions[0].requirement_line
    assert follow_up[0].reason == "background_follow_up"
    assert "职责" in follow_up[0].prompt
    assert follow_up[0].id != questions[0].id


def test_follow_up_questions_stop_for_unsure_skipped_and_after_three_batches():
    questions = questions_for_focus([missing()])
    follow_up = follow_up_questions(
        questions,
        [UserAnswer(question_id=questions[0].id, status="has_experience", detail="做过优化")],
        batch_no=2,
    )
    more = follow_up_questions(
        follow_up,
        [UserAnswer(question_id=follow_up[0].id, status="has_experience", detail="负责方案落地")],
        batch_no=3,
    )
    assert "结果" in more[0].prompt
    assert (
        follow_up_questions(
            more,
            [UserAnswer(question_id=more[0].id, status="has_experience", detail="延迟下降")],
            batch_no=4,
        )
        == ()
    )
    for status in ("unsure", "skipped", "no_experience"):
        assert (
            follow_up_questions(
                follow_up,
                [UserAnswer(question_id=follow_up[0].id, status=status)],
                batch_no=3,
            )
            == ()
        )


def test_follow_up_questions_reject_invalid_batch_number_or_incomplete_answers():
    questions = questions_for_focus([missing()])
    answer = UserAnswer(question_id=questions[0].id, status="unsure")
    with pytest.raises(ValueError, match="invalid_question_batch"):
        follow_up_questions(questions, [answer], batch_no=1)
    with pytest.raises(ValueError, match="answers_incomplete"):
        follow_up_questions(questions, [], batch_no=2)


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "has_experience", "detail": "  "},
        {"status": "skipped", "detail": "不应悄悄存储"},
        {"status": "mastered"},
        {"detail": "x" * 4001},
        {"detail": 123},
        {"save_to_profile": True},
    ],
)
def test_invalid_or_implicitly_promoted_answers_are_rejected(overrides):
    with pytest.raises(ValidationError):
        UserAnswer.model_validate({"question_id": "a" * 24, "status": "unsure", **overrides})

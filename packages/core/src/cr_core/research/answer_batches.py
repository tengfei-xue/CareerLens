"""Ordered answer batches for interview preparation follow-ups."""

from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.user_questions import (
    UserAnswer,
    UserQuestion,
    follow_up_questions,
    questions_for_focus,
    validate_answers,
)
from cr_core.sources.snapshot import Contract


class PreparationAnswerBatch(Contract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)
    schema_version: Literal["preparation-answer-batch-v1"] = "preparation-answer-batch-v1"
    batch_no: int = Field(ge=1, le=3)
    round_id: UUID = Field(strict=False)
    questions_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    answers_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    questions: list[UserQuestion] = Field(min_length=1, max_length=8)
    answers: list[UserAnswer] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def complete_and_bound(self):
        ordered = validate_answers(tuple(self.questions), self.answers, final=True)
        if (
            list(ordered) != self.answers
            or canonical_sha256([q.model_dump(mode="json") for q in self.questions])
            != self.questions_digest
            or canonical_sha256([a.model_dump(mode="json") for a in self.answers])
            != self.answers_digest
        ):
            raise ValueError("interaction_batch_binding_invalid")
        for answer in self.answers:
            if "\x00" in answer.detail or re.search(
                r"-----BEGIN .*PRIVATE KEY|\b(?:password|api_key|secret_key)\s*[:=]|\bsk-[A-Za-z0-9]{20,}",
                answer.detail,
                re.I,
            ):
                raise ValueError("interaction_answer_sensitive")
        return self


def freeze_answer_batch(
    round_id: UUID,
    batch_no: int,
    questions: tuple[UserQuestion, ...],
    answers: list[UserAnswer],
) -> PreparationAnswerBatch:
    ordered = validate_answers(questions, answers, final=True)
    return PreparationAnswerBatch(
        batch_no=batch_no,
        round_id=round_id,
        questions=list(questions),
        answers=list(ordered),
        questions_digest=canonical_sha256([q.model_dump(mode="json") for q in questions]),
        answers_digest=canonical_sha256([a.model_dump(mode="json") for a in ordered]),
    )


def validate_answer_batches(
    initial_questions: tuple[UserQuestion, ...], batches: tuple[PreparationAnswerBatch, ...]
) -> None:
    if len(batches) > 3 or bool(initial_questions) != bool(batches):
        raise ValueError("answer_batches_invalid")
    for index, batch in enumerate(batches):
        expected_no = index + 1
        if batch.batch_no != expected_no:
            raise ValueError("answer_batches_invalid")
        expected = (
            initial_questions
            if expected_no == 1
            else follow_up_questions(
                tuple(batches[index - 1].questions),
                list(batches[index - 1].answers),
                batch_no=expected_no,
            )
        )
        if not expected or tuple(batch.questions) != expected:
            raise ValueError("answer_batches_invalid")
    if not batches:
        return
    last = batches[-1]
    if last.batch_no < 3 and follow_up_questions(
        tuple(last.questions), list(last.answers), batch_no=last.batch_no + 1
    ):
        raise ValueError("answer_batches_invalid")


def answers_for_focus_batches(
    focus: tuple[PreparationFocus, ...], batches: tuple[PreparationAnswerBatch, ...]
) -> dict[int, UserAnswer]:
    initial_questions = questions_for_focus(list(focus))
    validate_answer_batches(initial_questions, batches)
    answers_by_line = {}
    for batch in batches:
        for question, answer in zip(batch.questions, batch.answers, strict=True):
            current = answers_by_line.setdefault(
                question.requirement_line, {"first": answer, "details": [answer.detail]}
            )
            if batch.batch_no > 1 and answer.detail:
                current["details"].append(f"{question.prompt} {answer.detail}")
    result = {}
    for question in initial_questions:
        record = answers_by_line[question.requirement_line]
        first = record["first"]
        detail = "\n".join(value for value in record["details"] if value)
        if len(detail) > 4000:
            raise ValueError("interaction_answer_too_long")
        result[question.requirement_line] = UserAnswer(
            question_id=question.id, status=first.status, detail=detail
        )
    return result

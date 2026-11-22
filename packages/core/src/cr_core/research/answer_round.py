"""One completed background round, frozen before model plan confirmation."""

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
    questions_for_focus,
    validate_answers,
)
from cr_core.sources.snapshot import Contract


class PreparationAnswerRound(Contract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)
    schema_version: Literal["preparation-answer-round-v1"] = "preparation-answer-round-v1"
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
            or len({q.requirement_line for q in self.questions}) != len(self.questions)
            or canonical_sha256([q.model_dump(mode="json") for q in self.questions])
            != self.questions_digest
            or canonical_sha256([a.model_dump(mode="json") for a in self.answers])
            != self.answers_digest
        ):
            raise ValueError("interaction_round_binding_invalid")
        for answer in self.answers:
            # Model-bound answers follow the same credential boundary as profile text.
            if "\x00" in answer.detail or re.search(
                r"-----BEGIN .*PRIVATE KEY|\b(?:password|api_key|secret_key)\s*[:=]|\bsk-[A-Za-z0-9]{20,}",
                answer.detail,
                re.I,
            ):
                raise ValueError("interaction_answer_sensitive")
        return self

    def answers_for_focus(self, focus: tuple[PreparationFocus, ...]) -> dict[int, UserAnswer]:
        if tuple(self.questions) != questions_for_focus(list(focus)):
            raise ValueError("interaction_questions_conflict")
        return {
            question.requirement_line: answer
            for question, answer in zip(self.questions, self.answers, strict=True)
        }


def freeze_answer_round(
    round_id: UUID, questions: tuple[UserQuestion, ...], answers: list[UserAnswer]
) -> PreparationAnswerRound:
    ordered = validate_answers(questions, answers, final=True)
    return PreparationAnswerRound(
        round_id=round_id,
        questions=list(questions),
        answers=list(ordered),
        questions_digest=canonical_sha256([q.model_dump(mode="json") for q in questions]),
        answers_digest=canonical_sha256([a.model_dump(mode="json") for a in ordered]),
    )

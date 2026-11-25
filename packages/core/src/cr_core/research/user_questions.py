"""Task-local questions and explicit self-reported answers, never inferred skills."""

from __future__ import annotations

import hashlib
from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from cr_core.research.preparation_report import PreparationFocus
from cr_core.sources.snapshot import Contract

MAX_QUESTIONS = 8


class UserQuestion(Contract):
    id: str = Field(pattern=r"^[0-9a-f]{24}$")
    requirement_line: int = Field(ge=1)
    requirement: str = Field(min_length=1, max_length=12000)
    prompt: str = Field(min_length=1, max_length=12500)
    reason: Literal["background_not_mentioned", "background_follow_up"] = "background_not_mentioned"
    can_skip: Literal[True] = True


class UserAnswer(Contract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)
    question_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    status: Literal["has_experience", "no_experience", "unsure", "skipped"]
    detail: str = Field(default="", max_length=4000)

    @field_validator("detail")
    @classmethod
    def trim_detail(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def require_real_description(self):
        if self.status == "has_experience" and not self.detail:
            raise ValueError("experience_description_required")
        if self.status == "skipped" and self.detail:
            raise ValueError("skipped_answer_must_be_empty")
        return self


def questions_for_focus(focus: list[PreparationFocus]) -> tuple[UserQuestion, ...]:
    """Ask about up to eight missing records; absence never means inability."""
    if len({item.line for item in focus}) != len(focus):
        raise ValueError("duplicate_requirement_line")
    questions = []
    for item in focus:
        if item.status != "not_mentioned" or item.skip_background_question:
            continue
        identity = f"background-question-v1:{item.line}:{item.role_requirement}"
        questions.append(
            UserQuestion(
                id=hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24],
                requirement_line=item.line,
                requirement=item.role_requirement,
                prompt=(
                    f"关于「{item.role_requirement}」，你是否有相关工作、项目或学习经历？"
                    "有的话，请描述你实际做过的事情；没有或暂不确定也可以直接选择。"
                ),
            )
        )
        if len(questions) == MAX_QUESTIONS:
            break
    return tuple(questions)


def follow_up_questions(
    questions: tuple[UserQuestion, ...], answers: list[UserAnswer], *, batch_no: int
) -> tuple[UserQuestion, ...]:
    """Ask bounded, progressively specific follow-ups for self-reported experience."""
    if batch_no < 2:
        raise ValueError("invalid_question_batch")
    if batch_no > 3:
        return ()
    ordered = validate_answers(questions, answers, final=True)
    prompts = {
        2: "你在这段经历中具体承担了哪些职责，又采取了哪些行动？",
        3: "这项工作带来了什么结果？如有数字或可展示成果，也请一并说明。",
    }
    result = []
    for question, answer in zip(questions, ordered, strict=True):
        if answer.status != "has_experience":
            continue
        identity = f"background-follow-up-v1:{batch_no}:{question.id}:{question.requirement}"
        result.append(
            UserQuestion(
                id=hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24],
                requirement_line=question.requirement_line,
                requirement=question.requirement,
                prompt=prompts[batch_no],
                reason="background_follow_up",
            )
        )
    return tuple(result)


def validate_answers(
    questions: tuple[UserQuestion, ...],
    answers: list[UserAnswer],
    *,
    final: bool,
) -> tuple[UserAnswer, ...]:
    """Drafts may be incomplete; submission must resolve each displayed question."""
    ids = [question.id for question in questions]
    answer_ids = [answer.question_id for answer in answers]
    if len(ids) != len(set(ids)) or len(ids) > MAX_QUESTIONS:
        raise ValueError("invalid_question_set")
    if len(answer_ids) != len(set(answer_ids)):
        raise ValueError("duplicate_answer")
    by_id = {answer.question_id: answer for answer in answers}
    if set(by_id) - set(ids):
        raise ValueError("answer_question_mismatch")
    if final and set(by_id) != set(ids):
        raise ValueError("answers_incomplete")
    for question in questions:
        answer = by_id.get(question.id)
        if answer and answer.status == "skipped" and not question.can_skip:
            raise ValueError("question_not_skippable")
    return tuple(by_id[key] for key in ids if key in by_id)

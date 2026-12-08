"""Bounded, deterministic planning. Input text is data, never executable instructions."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from cr_core.sources.acquire import normalize_public_markdown_urls
from cr_core.sources.snapshot import SourceError


def bounded_text(limit):
    def normalize(value):
        if not isinstance(value, str) or len(value) > limit or "\x00" in value:
            raise ValueError("Invalid text size or type")
        if re.search(
            r"-----BEGIN .*PRIVATE KEY|\b(?:password|api_key|secret_key)\s*[:=]|\bsk-[A-Za-z0-9]{20,}",
            value,
            re.I,
        ):
            raise ValueError("Remove credentials before submitting business text")
        value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not value:
            raise ValueError("Text is required")
        return value

    return BeforeValidator(normalize)


ShortText = Annotated[str, bounded_text(500)]
GoalText = Annotated[str, bounded_text(4000)]


class PlanningModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class PlanBudget(PlanningModel):
    max_rounds: int = Field(default=1, ge=1, le=1)
    max_results: int = Field(default=10, ge=1, le=10)
    timeout_seconds: int = Field(default=1200, ge=1, le=1800)


class ProfileFact(PlanningModel):
    statement: ShortText
    evidence_status: Literal["self_reported", "insufficient"]
    # A quoted user fragment is provenance, NOT independent proof of competence.
    excerpt: Annotated[str, bounded_text(1000)] | None = None

    @model_validator(mode="after")
    def check_excerpt(self):
        if self.excerpt is not None and self.statement not in self.excerpt:
            raise ValueError("Statement must be present in the original excerpt")
        return self


class JobInput(PlanningModel):
    title: Annotated[str, bounded_text(120)]
    text: Annotated[str, bounded_text(12000)]
    origin: Literal["user_pasted_text"] = "user_pasted_text"


def source_urls(value):
    try:
        return list(normalize_public_markdown_urls(value))
    except SourceError:
        raise ValueError("Use 1–3 allowed fixed-commit public Markdown sources") from None


Sources = Annotated[list[str], BeforeValidator(source_urls)]


class ProfileInput(PlanningModel):
    goal: GoalText
    profile: list[ProfileFact] = Field(min_length=1, max_length=12)
    job: JobInput
    source_urls: Sources
    budget: PlanBudget = Field(default_factory=PlanBudget)


class PlanContent(PlanningModel):
    research_questions: list[ShortText] = Field(min_length=1, max_length=8)
    gap_questions: list[ShortText] = Field(min_length=1, max_length=8)
    source_urls: Sources
    budget: PlanBudget


class PlanRevision(PlanningModel):
    revision: int = Field(ge=1, le=20)
    status: Literal["pending_confirmation", "confirmed", "rejected"]
    content: PlanContent


class PreparationBinding(PlanningModel):
    retrieval_strategy: Literal["published-keyword-v1"] = "published-keyword-v1"
    draft_id: UUID = Field(strict=False)
    draft_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    role_id: UUID = Field(strict=False)
    role_revision: int = Field(ge=1, le=100000)
    profile_version_id: UUID = Field(strict=False)
    profile_revision: int = Field(ge=1, le=100000)
    deliverables: list[Literal["gap_report", "skill_recommendations", "interview_checklist"]] = (
        Field(min_length=1, max_length=3)
    )
    time_budget_seconds: Literal[600, 1200, 1800]
    source_version_ids: list[Annotated[UUID, Field(strict=False)]] = Field(
        min_length=1, max_length=3
    )
    background_fragments_total: int | None = Field(
        default=None, ge=1, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def unique_choices(self):
        if len(set(self.deliverables)) != len(self.deliverables) or len(
            set(self.source_version_ids)
        ) != len(self.source_version_ids):
            raise ValueError("Duplicate preparation choices")
        return self


class PlanSnapshot(PlanningModel):
    schema_version: Literal["profile-plan-v1"] = "profile-plan-v1"
    # Initial normalized submission is immutable even when the draft is revised.
    request: ProfileInput
    plan: PlanRevision
    # Omit absent metadata byte-for-byte for historical snapshots, events and digests.
    preparation: PreparationBinding | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def bound_preparation(self):
        if self.preparation is not None and (
            self.request.budget != self.plan.content.budget
            or self.plan.content.budget.timeout_seconds != self.preparation.time_budget_seconds
            or self.request.source_urls != self.plan.content.source_urls
            or len(self.request.source_urls) != len(self.preparation.source_version_ids)
            or (
                self.preparation.background_fragments_total is not None
                and self.preparation.background_fragments_total < len(self.request.profile)
            )
        ):
            raise ValueError("Preparation choices must match the reviewed task")
        return self


def generate_plan(request: ProfileInput) -> PlanContent:
    lines = [
        (i, line.strip()) for i, line in enumerate(request.job.text.splitlines(), 1) if line.strip()
    ]
    questions = [
        f"岗位原文 job.text:L{i}「{line[:300]}」涉及哪些技术要求？请用选定来源核对，区分招聘原文与推断。"
        for i, line in lines[:8]
    ]
    gaps = [
        f"profile[{i}]「{fact.statement[:280]}」为{'个人自述' if fact.evidence_status == 'self_reported' else '证据不足'}；与岗位要求的关联还需要哪些材料？不判断已掌握或不会。"
        for i, fact in enumerate(request.profile[:7])
    ]
    gaps.append("未提供的经历与能力一律未知；需要用户补充什么证据才能评估岗位差距？")
    return PlanContent(
        research_questions=questions,
        gap_questions=gaps,
        source_urls=request.source_urls,
        budget=request.budget,
    )


def plan_digest(snapshot: PlanSnapshot) -> str:
    # Status is excluded: the exact reviewed version remains stable on confirmation.
    value = {
        "request": snapshot.request.model_dump(mode="json"),
        "revision": snapshot.plan.revision,
        "content": snapshot.plan.content.model_dump(mode="json"),
    }
    if snapshot.preparation is not None:
        value["preparation"] = snapshot.preparation.model_dump(mode="json")
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def execution_plan(snapshot: dict) -> PlanSnapshot | None:
    """Legacy public-source tasks remain supported; profile tasks fail closed."""
    if "schema_version" not in snapshot:
        return None
    result = PlanSnapshot.model_validate(snapshot)
    if result.plan.status != "confirmed":
        raise ValueError("plan_not_confirmed")
    return result

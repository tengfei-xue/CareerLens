"""Single-job diagnostic contracts only; no extraction, model calls or persistence.

Integrity checks establish provenance and coverage, not semantic correctness or
verified competence. Input text remains untrusted data.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from cr_core.research.planning import JobInput, ProfileFact, ShortText, bounded_text

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Quote = Annotated[str, Field(min_length=1, max_length=12000)]


class DiagnosticContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class DiagnosticJob(JobInput):
    model_config = ConfigDict(frozen=True)
    job_id: Identifier
    company: Annotated[str, bounded_text(120)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    location: Annotated[str, bounded_text(120)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class PersonalFact(ProfileFact):
    model_config = ConfigDict(frozen=True)
    fact_id: Identifier
    origin: Literal["user_entered", "memory_selected"] = "user_entered"


def _unique(values, code):
    if len(values) != len(set(values)):
        raise ValueError(code)


def _digest(value):
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class DiagnosticInput(DiagnosticContract):
    job: DiagnosticJob
    facts: tuple[PersonalFact, ...] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def unique_facts(self):
        _unique([fact.fact_id for fact in self.facts], "duplicate_fact_id")
        return self


class InputSnapshot(DiagnosticContract):
    schema_version: Literal["single-job-input-v1"] = "single-job-input-v1"
    request: DiagnosticInput
    snapshot_digest: Digest

    @model_validator(mode="after")
    def verify_digest(self):
        if self.snapshot_digest != _digest(self.request.model_dump(mode="json")):
            raise ValueError("input_snapshot_digest_mismatch")
        return self


def freeze_input(request: DiagnosticInput) -> InputSnapshot:
    # Revalidate even instances constructed through Pydantic's unchecked APIs.
    request = DiagnosticInput.model_validate_json(request.model_dump_json())
    return InputSnapshot(request=request, snapshot_digest=_digest(request.model_dump(mode="json")))


class JobTextEvidence(DiagnosticContract):
    type: Literal["job_text"] = "job_text"
    evidence_id: Identifier
    snapshot_digest: Digest
    field: Literal["job.text"] = "job.text"
    quote: Quote
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)

    def read_back(self, snapshot: InputSnapshot) -> str:
        text = snapshot.request.job.text
        if (
            self.snapshot_digest != snapshot.snapshot_digest
            or not 0 <= self.char_start < self.char_end <= len(text)
            or text[self.char_start : self.char_end] != self.quote
            or self.line_start != text.count("\n", 0, self.char_start) + 1
            or self.line_end != text.count("\n", 0, self.char_end - 1) + 1
        ):
            raise ValueError("job_evidence_mismatch")
        return self.quote


class PersonalFactEvidence(DiagnosticContract):
    type: Literal["personal_fact"] = "personal_fact"
    evidence_id: Identifier
    snapshot_digest: Digest
    fact_id: Identifier

    def read_back(self, snapshot: InputSnapshot) -> PersonalFact:
        if self.snapshot_digest == snapshot.snapshot_digest:
            for fact in snapshot.request.facts:
                if fact.fact_id == self.fact_id:
                    return fact
        raise ValueError("personal_evidence_mismatch")


InputEvidence = Annotated[JobTextEvidence | PersonalFactEvidence, Field(discriminator="type")]


class Requirement(DiagnosticContract):
    requirement_id: Identifier
    normalized_text: ShortText
    category: Literal[
        "skill", "responsibility", "experience", "domain_knowledge", "constraint", "other"
    ]
    priority: Literal["required", "preferred", "responsibility", "constraint", "unspecified"]
    extraction_status: Literal["extracted", "ambiguous", "unclassified"]
    job_evidence: JobTextEvidence
    unknowns: tuple[ShortText, ...] = Field(default=(), max_length=20)
    decision: Literal["accepted", "excluded"] = "accepted"
    exclusion_reason: ShortText | None = None

    @model_validator(mode="after")
    def review_semantics(self):
        if (self.decision == "excluded") != (self.exclusion_reason is not None):
            raise ValueError("exclusion_reason_required_only_for_exclusion")
        if self.extraction_status != "extracted" and not self.unknowns:
            raise ValueError("unclear_requirement_needs_unknown")
        return self


class RequirementReview(DiagnosticContract):
    snapshot_digest: Digest
    revision: int = Field(ge=1, le=1000)
    extraction_outcome: Literal["complete", "partial", "blocked"]
    coverage_note: ShortText
    requirements: tuple[Requirement, ...] = Field(max_length=40)
    confirmed_digest: Digest | None = None

    @model_validator(mode="after")
    def review_integrity(self):
        _unique([r.requirement_id for r in self.requirements], "duplicate_requirement_id")
        _unique([r.job_evidence.evidence_id for r in self.requirements], "duplicate_evidence_id")
        if self.extraction_outcome == "blocked" and self.requirements:
            raise ValueError("blocked_extraction_has_requirements")
        if self.extraction_outcome == "complete" and not self.requirements:
            raise ValueError("complete_extraction_needs_requirements")
        if self.confirmed_digest is not None and self.confirmed_digest != review_digest(self):
            raise ValueError("review_confirmation_mismatch")
        return self


def review_digest(review: RequirementReview) -> str:
    return _digest(review.model_dump(mode="json", exclude={"confirmed_digest"}))


class Assessment(DiagnosticContract):
    assessment_id: Identifier
    requirement_id: Identifier
    relation: Literal[
        "direct_practice_claim",
        "related_practice_claim",
        "learning_or_exposure_only",
        "unclear_user_claim",
        "no_relevant_fact",
        "conflicting_facts",
    ]
    support_level: Literal["self_reported", "insufficient", "absent", "conflicting"]
    personal_evidence_ids: tuple[Identifier, ...] = Field(max_length=12)
    explanation: ShortText
    unknowns: tuple[ShortText, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def relation_semantics(self):
        _unique(self.personal_evidence_ids, "duplicate_personal_evidence_id")
        relation = self.relation
        count = len(self.personal_evidence_ids)
        if relation == "no_relevant_fact":
            valid = count == 0 and self.support_level == "absent"
        elif relation == "conflicting_facts":
            valid = count >= 2 and self.support_level == "conflicting"
        elif relation == "unclear_user_claim":
            valid = count >= 1 and self.support_level == "insufficient"
        else:
            valid = count >= 1 and self.support_level in {"self_reported", "insufficient"}
        if not valid:
            raise ValueError("assessment_relation_support_mismatch")
        if relation in {"no_relevant_fact", "conflicting_facts", "unclear_user_claim"}:
            if not self.unknowns:
                raise ValueError("assessment_needs_unknown")
        return self


class ActionSuggestion(DiagnosticContract):
    action_id: Identifier
    title: ShortText
    action_type: Literal[
        "clarify_requirement",
        "collect_personal_evidence",
        "practice_targeted_skill",
        "explain_transferable_experience",
        "verify_technical_understanding",
    ]
    target_requirement_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=40)
    basis_evidence_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=40)
    why_now: ShortText
    action: ShortText
    completion_evidence: ShortText
    priority: Literal["high", "medium", "low"]

    @model_validator(mode="after")
    def unique_links(self):
        _unique(self.target_requirement_ids, "duplicate_action_requirement")
        _unique(self.basis_evidence_ids, "duplicate_action_evidence")
        return self


class DiagnosticReport(DiagnosticContract):
    schema_version: Literal["single-job-diagnostic-v1"] = "single-job-diagnostic-v1"
    grounding_version: Literal["v1", "v2"] = "v1"
    snapshot: InputSnapshot
    review: RequirementReview
    personal_evidence: tuple[PersonalFactEvidence, ...] = Field(max_length=12)
    assessments: tuple[Assessment, ...] = Field(max_length=40)
    headline: ShortText
    limitations: tuple[ShortText, ...] = Field(default=(), max_length=20)
    actions: tuple[ActionSuggestion, ...] = Field(default=(), max_length=40)
    no_actions_reason: ShortText | None = None

    @model_validator(mode="wrap")
    @classmethod
    def check_serialized_derivations(cls, value, handler):
        # Regular JSON output includes derived fields. Read them back, but never
        # trust a caller-supplied status, coverage counter or finding position.
        derived = {}
        if isinstance(value, dict):
            value = dict(value)
            derived = {
                key: value.pop(key) for key in ("outcome", "coverage", "findings") if key in value
            }
        result = handler(value)
        canonical = result.model_dump(mode="json")
        if any(canonical[key] != item for key, item in derived.items()):
            raise ValueError("derived_diagnostic_mismatch")
        return result

    @model_validator(mode="after")
    def report_integrity(self):
        if self.review.snapshot_digest != self.snapshot.snapshot_digest:
            raise ValueError("review_snapshot_mismatch")
        if self.review.confirmed_digest != review_digest(self.review):
            raise ValueError("review_not_confirmed")
        requirements = {}
        evidence = {}
        for req in self.review.requirements:
            req.job_evidence.read_back(self.snapshot)
            evidence[req.job_evidence.evidence_id] = req.job_evidence
            if req.decision == "accepted":
                requirements[req.requirement_id] = req
        _unique(
            [*evidence, *(e.evidence_id for e in self.personal_evidence)],
            "duplicate_evidence_id",
        )
        _unique([e.fact_id for e in self.personal_evidence], "duplicate_fact_evidence")
        for ref in self.personal_evidence:
            ref.read_back(self.snapshot)
            evidence[ref.evidence_id] = ref
        _unique([a.assessment_id for a in self.assessments], "duplicate_assessment_id")
        _unique([a.requirement_id for a in self.assessments], "duplicate_assessment_requirement")
        assessed = {}
        for assessment in self.assessments:
            if assessment.requirement_id not in requirements:
                raise ValueError("assessment_requirement_unavailable")
            facts = []
            for evidence_id in assessment.personal_evidence_ids:
                ref = evidence.get(evidence_id)
                if not isinstance(ref, PersonalFactEvidence):
                    raise ValueError("assessment_personal_evidence_unavailable")
                facts.append(ref.read_back(self.snapshot))
            if facts and assessment.support_level == "self_reported":
                if any(f.evidence_status != "self_reported" for f in facts):
                    raise ValueError("insufficient_fact_promoted")
            assessed[assessment.requirement_id] = assessment
        _unique([a.action_id for a in self.actions], "duplicate_action_id")
        for action in self.actions:
            allowed = set()
            for requirement_id in action.target_requirement_ids:
                if requirement_id not in assessed:
                    raise ValueError("action_requirement_unassessed")
                allowed.add(requirements[requirement_id].job_evidence.evidence_id)
                allowed.update(assessed[requirement_id].personal_evidence_ids)
                # Each target must contribute its JD or matched personal evidence.
                basis = {requirements[requirement_id].job_evidence.evidence_id}
                basis.update(assessed[requirement_id].personal_evidence_ids)
                if not basis.intersection(action.basis_evidence_ids):
                    raise ValueError("action_target_without_basis")
            if not set(action.basis_evidence_ids) <= allowed:
                raise ValueError("action_evidence_unrelated")
        if (not self.actions) != (self.no_actions_reason is not None):
            raise ValueError("no_actions_reason_required_only_when_empty")
        if self.outcome != "complete" and not self.limitations:
            raise ValueError("incomplete_diagnostic_needs_limitations")
        return self

    @computed_field
    @property
    def outcome(self) -> Literal["complete", "partial", "blocked"]:
        if not self.assessments:
            return "blocked"
        accepted = sum(r.decision == "accepted" for r in self.review.requirements)
        if self.review.extraction_outcome == "complete" and len(self.assessments) == accepted:
            return "complete"
        return "partial"

    @computed_field
    @property
    def coverage(self) -> dict[str, int]:
        accepted = sum(r.decision == "accepted" for r in self.review.requirements)
        return {
            "accepted": accepted,
            "assessed": len(self.assessments),
            "unassessed": accepted - len(self.assessments),
        }

    @computed_field
    @property
    def findings(self) -> tuple[dict[str, str], ...]:
        positions = {
            "direct_practice_claim": "relevant_practice_claim",
            "related_practice_claim": "related_practice_claim",
            "learning_or_exposure_only": "learning_only",
            "unclear_user_claim": "evidence_gap",
            "no_relevant_fact": "evidence_gap",
            "conflicting_facts": "evidence_conflict",
        }
        requirements = {r.requirement_id: r for r in self.review.requirements}
        return tuple(
            {
                "requirement_id": a.requirement_id,
                "position": (
                    "requirement_ambiguous"
                    if requirements.get(a.requirement_id) is None
                    or requirements[a.requirement_id].extraction_status != "extracted"
                    else positions[a.relation]
                ),
                "statement": a.explanation,
            }
            for a in self.assessments
        )

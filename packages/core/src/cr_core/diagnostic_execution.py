"""Deterministic execution for the minimum single-job diagnostic slice.

The implementation is deliberately conservative. It generates contract objects
from raw input and preserves cases that cannot be proved as Unknown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from cr_core.diagnostic import (
    ActionSuggestion,
    Assessment,
    DiagnosticInput,
    DiagnosticReport,
    InputSnapshot,
    JobTextEvidence,
    PersonalFactEvidence,
    Requirement,
    RequirementReview,
    freeze_input,
    review_digest,
)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#.-]{1,40}|[\u4e00-\u9fff]{2,}", re.I)
_BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s*")
_REQUIRED = re.compile(
    r"\b(required|must|mandatory|need to|minimum)\b|必须|要求|必备|任职资格", re.I
)
_PREFERRED = re.compile(r"\b(preferred|plus|bonus|nice to have|ideally)\b|优先|加分|最好", re.I)
_RESPONSIBILITY = re.compile(
    r"\b(build|develop|design|implement|maintain|operate|debug|own|lead|collaborate)\b|"
    r"负责|开发|设计|实现|维护|构建|协作|参与",
    re.I,
)
_CONSTRAINT = re.compile(
    r"\b(remote|onsite|hybrid|location|degree|language|visa)\b|地点|学历|语言|签证", re.I
)
_EXPERIENCE = re.compile(r"\b(experience|years?|year)\b|经验|年工作|年经历", re.I)
_SKILL = re.compile(
    r"\b(python|java|go|rust|sql|postgres(?:ql)?|javascript|typescript|react|fastapi|"
    r"docker|kubernetes|aws|gcp|azure|redis|langgraph|api|git|linux)\b|技术栈|技能",
    re.I,
)
_DOMAIN = re.compile(
    r"\b(distributed systems?|microservices?|machine learning|llm|rag|retrieval|"
    r"data pipeline|security|observability)\b|分布式|微服务|机器学习|检索|数据管道|安全|可观测性",
    re.I,
)
_LEARNING = re.compile(
    r"\b(read|reading|study|studied|learn|learning|course|tutorial|familiar with|exposure)\b|"
    r"阅读|读过|学习|学过|课程|教程|接触|了解|理论",
    re.I,
)
_PRACTICE = re.compile(
    r"\b(built|build|implemented|developed|deployed|operated|maintained|"
    r"worked on|used|shipped|led|owned|production)\b|"
    r"实践|实战|开发过|实现过|构建过|部署过|维护过|使用过|负责过|项目中|生产",
    re.I,
)
_DIRECT_DEPTH = re.compile(r"\b\d+\s*\+?\s*(?:years?|yrs?)\b|\d+年以上|多年经验", re.I)
_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "be",
    "for",
    "from",
    "in",
    "is",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
    "负责",
    "要求",
    "具有",
    "相关",
}


@dataclass(frozen=True)
class ExtractedReview:
    snapshot: InputSnapshot
    review: RequirementReview


def _tokens(text: str) -> set[str]:
    return {
        token.casefold() for token in _TOKEN_RE.findall(text) if token.casefold() not in _STOPWORDS
    }


def _category(line: str) -> tuple[str, str, str, tuple[str, ...]]:
    priority = (
        "required"
        if _REQUIRED.search(line)
        else "preferred"
        if _PREFERRED.search(line)
        else "unspecified"
    )
    if _CONSTRAINT.search(line):
        return (
            "constraint",
            "constraint" if priority == "unspecified" else priority,
            "extracted",
            (),
        )
    if _EXPERIENCE.search(line):
        return "experience", "required" if priority == "unspecified" else priority, "extracted", ()
    if _RESPONSIBILITY.search(line) and not _SKILL.search(line):
        return (
            "responsibility",
            "responsibility" if priority == "unspecified" else priority,
            "extracted",
            (),
        )
    if _SKILL.search(line):
        return "skill", "required" if priority == "unspecified" else priority, "extracted", ()
    if _DOMAIN.search(line):
        return (
            "domain_knowledge",
            "preferred" if priority == "unspecified" else priority,
            "extracted",
            (),
        )
    if not (_RESPONSIBILITY.search(line) or _SKILL.search(line) or _DOMAIN.search(line)):
        return "other", priority, "ambiguous", ("category_and_scope_unclear",)
    return "other", priority, "ambiguous", ("category_and_scope_unclear",)


def extract_requirements(snapshot: InputSnapshot) -> RequirementReview:
    """Generate one candidate per substantive non-empty JD line."""
    text = snapshot.request.job.text
    requirements: list[Requirement] = []
    cursor = 0
    for ordinal, raw_line in enumerate(text.splitlines(), 1):
        line_start = text.find(raw_line, cursor)
        cursor = line_start + len(raw_line)
        normalized = _BULLET_RE.sub("", raw_line).strip()
        if not normalized or (normalized.endswith(":") and len(normalized) < 80):
            continue
        leading = len(raw_line) - len(raw_line.lstrip())
        start = line_start + leading
        quote = raw_line.strip()
        category, priority, status, unknowns = _category(quote)
        number = len(requirements) + 1
        requirements.append(
            Requirement(
                requirement_id=f"req-{number}",
                normalized_text=normalized[:500],
                category=category,
                priority=priority,
                extraction_status=status,
                job_evidence=JobTextEvidence(
                    evidence_id=f"jd-{number}",
                    snapshot_digest=snapshot.snapshot_digest,
                    quote=quote,
                    char_start=start,
                    char_end=start + len(quote),
                    line_start=ordinal,
                    line_end=ordinal,
                ),
                unknowns=unknowns,
            )
        )
        if len(requirements) == 40:
            break
    outcome = "complete" if requirements else "blocked"
    note = (
        "每条非空 JD 要求行已保留原文定位；类别不明确的条目标记为 ambiguous。"
        if requirements
        else "JD 没有可供审查的非空要求行。"
    )
    return RequirementReview(
        snapshot_digest=snapshot.snapshot_digest,
        revision=1,
        extraction_outcome=outcome,
        coverage_note=note,
        requirements=tuple(requirements),
    )


def freeze_and_extract(request: DiagnosticInput) -> ExtractedReview:
    snapshot = freeze_input(request)
    return ExtractedReview(snapshot=snapshot, review=extract_requirements(snapshot))


def review_requirements(
    extracted: ExtractedReview, *, exclude_ids: Iterable[str] = ()
) -> RequirementReview:
    """Record the reviewed revision; confirmation is a separate transition."""
    exclusions = set(exclude_ids)
    known = {req.requirement_id for req in extracted.review.requirements}
    if not exclusions <= known:
        raise ValueError("review_unknown_requirement")
    requirements = tuple(
        req.model_copy(
            update={
                "decision": "excluded",
                "exclusion_reason": "用户在 Requirement Review 中排除该候选项。",
            }
        )
        if req.requirement_id in exclusions
        else req
        for req in extracted.review.requirements
    )
    return extracted.review.model_copy(update={"requirements": requirements})


def confirm_review(review: RequirementReview) -> RequirementReview:
    """Create the trusted confirmed state for the exact reviewed revision."""
    if review.confirmed_digest is not None:
        raise ValueError("review_already_confirmed")
    return review.model_copy(update={"confirmed_digest": review_digest(review)})


def _fact_relevance(req: Requirement, statement: str) -> int:
    return len(_tokens(req.normalized_text).intersection(_tokens(statement)))


def _assessment_for(req: Requirement, facts: tuple) -> Assessment:
    relevant = [(fact, _fact_relevance(req, fact.statement)) for fact in facts]
    relevant = [(fact, score) for fact, score in relevant if score > 0]
    evidence_ids = tuple(f"fact-{fact.fact_id}" for fact, _ in relevant)
    common = {
        "assessment_id": f"assessment-{req.requirement_id}",
        "requirement_id": req.requirement_id,
        "personal_evidence_ids": evidence_ids,
    }
    if not relevant:
        return Assessment(
            **common,
            relation="no_relevant_fact",
            support_level="absent",
            explanation="Personal Facts 没有包含与该要求直接对应的材料；这是 evidence gap，cannot infer inability。",
            unknowns=("用户是否具备该能力未知。",),
        )
    learning = [fact for fact, _ in relevant if _LEARNING.search(fact.statement)]
    practice = [
        fact
        for fact, _ in relevant
        if _PRACTICE.search(fact.statement) or _DIRECT_DEPTH.search(fact.statement)
    ]
    if learning and not practice:
        return Assessment(
            **common,
            relation="learning_or_exposure_only",
            support_level="insufficient",
            explanation="材料显示阅读、学习或接触，不能作为直接实践经历；实践深度仍未知。",
            unknowns=("是否完成过相关实践工作未知。",),
        )
    if any(fact.evidence_status != "self_reported" for fact, _ in relevant) or not practice:
        return Assessment(
            **common,
            relation="unclear_user_claim",
            support_level="insufficient",
            explanation="材料与要求有词项关联，但无法安全判断实践深度；保留为 Unknown。",
            unknowns=("实践深度、范围和结果未知。",),
        )
    return Assessment(
        **common,
        relation="direct_practice_claim",
        support_level="self_reported",
        explanation="用户材料包含相关技术词项和明确实践表述；该结论仍是 self-reported claim。",
    )


def _action_for(req: Requirement, assessment: Assessment) -> ActionSuggestion | None:
    if assessment.relation == "direct_practice_claim":
        return None
    basis = (req.job_evidence.evidence_id, *assessment.personal_evidence_ids)
    if assessment.relation == "learning_or_exposure_only":
        return ActionSuggestion(
            action_id=f"action-{req.requirement_id}",
            title=f"为「{req.normalized_text[:60]}」补一个可展示的实践样例",
            action_type="practice_targeted_skill",
            target_requirement_ids=(req.requirement_id,),
            basis_evidence_ids=basis,
            why_now="现有材料只有学习或接触记录，无法证明直接实践。",
            action="完成一个与该要求对应的最小实践任务，并记录你的具体决策、结果和边界。",
            completion_evidence="可回看的代码、实验记录或项目说明，包含个人负责部分和结果。",
            priority="high",
        )
    if assessment.relation == "no_relevant_fact":
        action_type = "collect_personal_evidence"
        title = f"补充「{req.normalized_text[:60]}」的相关事实"
        action = "先确认是否有相关经历；若有，补充项目、个人职责和结果，若没有则保持 Unknown。"
        basis = (req.job_evidence.evidence_id,)
    else:
        action_type = "collect_personal_evidence"
        title = f"澄清「{req.normalized_text[:60]}」的实践深度"
        action = "补充使用场景、个人负责部分、规模或结果，帮助判断材料能否支持该要求。"
    return ActionSuggestion(
        action_id=f"action-{req.requirement_id}",
        title=title,
        action_type=action_type,
        target_requirement_ids=(req.requirement_id,),
        basis_evidence_ids=basis,
        why_now=assessment.explanation,
        action=action,
        completion_evidence="新增一条与该 Requirement 直接相关、可回读的 Personal Fact 或澄清记录。",
        priority="high",
    )


def execute_diagnostic(snapshot: InputSnapshot, review: RequirementReview) -> DiagnosticReport:
    if review.snapshot_digest != snapshot.snapshot_digest:
        raise ValueError("review_snapshot_mismatch")
    if review.confirmed_digest != review_digest(review):
        raise ValueError("review_not_confirmed")
    facts = snapshot.request.facts
    personal_evidence = tuple(
        PersonalFactEvidence(
            evidence_id=f"fact-{fact.fact_id}",
            snapshot_digest=snapshot.snapshot_digest,
            fact_id=fact.fact_id,
        )
        for fact in facts
    )
    accepted = tuple(req for req in review.requirements if req.decision == "accepted")
    assessments = tuple(_assessment_for(req, facts) for req in accepted)
    by_requirement = {assessment.requirement_id: assessment for assessment in assessments}
    actions = tuple(
        action
        for req in accepted
        if (action := _action_for(req, by_requirement[req.requirement_id])) is not None
    )[:5]
    return DiagnosticReport(
        snapshot=snapshot,
        review=review,
        personal_evidence=personal_evidence,
        assessments=assessments,
        headline="已完成本次要求覆盖诊断。"
        if review.extraction_outcome == "complete"
        else "已生成可用但范围有限的诊断。",
        limitations=(
            ("部分 JD 要求未能安全分类，已保留为 requirement_ambiguous。",)
            if any(req.extraction_status != "extracted" for req in accepted)
            else ()
        ),
        actions=actions,
        no_actions_reason=(
            "所有已确认要求都有可回读的评估；没有发现需要新增行动的证据缺口。"
            if not actions
            else None
        ),
    )

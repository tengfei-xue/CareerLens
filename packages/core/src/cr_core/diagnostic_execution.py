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
from cr_core.diagnostic_grounding import grounded_relation

_BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s*")
_TITLE_LINE = re.compile(r"^\s*(?:岗位|职位|岗位名称|职位名称|job\s*title)\s*[:：]", re.I)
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


@dataclass(frozen=True)
class ExtractedReview:
    snapshot: InputSnapshot
    review: RequirementReview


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
        return "experience", priority, "extracted", ()
    if _RESPONSIBILITY.search(line) and not _SKILL.search(line):
        return (
            "responsibility",
            "responsibility" if priority == "unspecified" else priority,
            "extracted",
            (),
        )
    if _SKILL.search(line):
        return "skill", priority, "extracted", ()
    if _DOMAIN.search(line):
        return (
            "domain_knowledge",
            priority,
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
    truncated = False
    for ordinal, raw_line in enumerate(text.splitlines(), 1):
        line_start = text.find(raw_line, cursor)
        cursor = line_start + len(raw_line)
        normalized = _BULLET_RE.sub("", raw_line).strip()
        if not requirements and _TITLE_LINE.match(normalized):
            continue
        if not normalized or normalized.casefold().rstrip(":：") in {
            "requirements",
            "responsibilities",
            "qualifications",
            "任职要求",
            "岗位职责",
        }:
            continue
        leading = len(raw_line) - len(raw_line.lstrip())
        start = line_start + leading
        quote = raw_line.strip()
        category, priority, status, unknowns = _category(quote)
        if len(requirements) == 40:
            truncated = True
            break
        if len(normalized) > 500:
            status, unknowns = (
                "ambiguous",
                ("requirement_text_exceeds_display_bound_read_original_quote",),
            )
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
    outcome = ("partial" if truncated else "complete") if requirements else "blocked"
    note = (
        "每条非空 JD 要求行已保留原文定位；类别不明确的条目会标记为待确认。"
        if requirements
        else "JD 没有可供审查的非空要求行。"
    )
    return RequirementReview(
        snapshot_digest=snapshot.snapshot_digest,
        revision=1,
        extraction_outcome=outcome,
        coverage_note=note
        if outcome != "partial"
        else "仅抽取前 40 条；剩余 JD 未覆盖，请缩小输入范围。",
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


def _assessment_for(req: Requirement, facts: tuple) -> Assessment:
    relation, support, refs = grounded_relation(req, facts)
    explanations = {
        "no_relevant_fact": "个人经历里没有可确认的相关材料，这里只能记为材料不足，不能据此判断你不具备该能力。",
        "learning_or_exposure_only": "材料含学习或接触限定词，不能据此断言直接实践。",
        "unclear_user_claim": "材料或要求超出保守匹配语法；实践深度和完整要求支持情况未知。",
        "conflicting_facts": "材料存在相互冲突的实践陈述，需要用户澄清。",
        "direct_practice_claim": "原始事实包含同一主题的明确实践陈述；仅为 self-reported claim。",
    }
    return Assessment(
        assessment_id=f"assessment-{req.requirement_id}",
        requirement_id=req.requirement_id,
        relation=relation,
        support_level=support,
        personal_evidence_ids=refs,
        explanation=explanations[relation],
        unknowns=()
        if relation == "direct_practice_claim"
        else ("用户实践能力、范围及结果尚不能确定。",),
    )


def validate_grounding(report: DiagnosticReport) -> DiagnosticReport:
    """Recompute evidence relation from frozen text, beyond JSON/schema validity."""
    expected_evidence = tuple(
        PersonalFactEvidence(
            evidence_id=f"pf-{i}",
            snapshot_digest=report.snapshot.snapshot_digest,
            fact_id=fact.fact_id,
        )
        for i, fact in enumerate(report.snapshot.request.facts, 1)
    )
    if report.personal_evidence != expected_evidence:
        raise ValueError("personal_evidence_binding_mismatch")
    requirements = {r.requirement_id: r for r in report.review.requirements}
    for assessment in report.assessments:
        expected = _assessment_for(
            requirements[assessment.requirement_id], report.snapshot.request.facts
        )
        if assessment != expected:
            raise ValueError("evidence_grounding_mismatch")
    expected_actions = tuple(
        action
        for req in report.review.requirements
        if req.decision == "accepted"
        and (action := _action_for(req, _assessment_for(req, report.snapshot.request.facts)))
        is not None
    )[:5]
    if report.actions != expected_actions:
        raise ValueError("action_grounding_mismatch")
    return report


def _action_for(req: Requirement, assessment: Assessment) -> ActionSuggestion | None:
    if assessment.relation == "direct_practice_claim" and req.extraction_status == "extracted":
        return None
    basis = (req.job_evidence.evidence_id, *assessment.personal_evidence_ids)
    if req.extraction_status != "extracted":
        return ActionSuggestion(
            action_id=f"action-{req.requirement_id}",
            title=f"澄清 {req.requirement_id} 的要求范围",
            action_type="clarify_requirement",
            target_requirement_ids=(req.requirement_id,),
            basis_evidence_ids=(req.job_evidence.evidence_id,),
            why_now="JD 要求语义不明确，暂不能判断支持程度。",
            action=f"请向岗位方澄清 {req.requirement_id}「{req.normalized_text[:120]}」的实际职责与验收标准。",
            completion_evidence="记录岗位方对该要求的明确说明并重新审查输入。",
            priority="high",
        )
    if assessment.relation == "learning_or_exposure_only":
        return ActionSuggestion(
            action_id=f"action-{req.requirement_id}",
            title=f"为「{req.normalized_text[:60]}」补一个可展示的实践样例",
            action_type="practice_targeted_skill",
            target_requirement_ids=(req.requirement_id,),
            basis_evidence_ids=basis,
            why_now="现有材料只有学习或接触记录，无法证明直接实践。",
            action=f"针对 {req.requirement_id}「{req.normalized_text[:120]}」，完成可展示的最小实践，记录个人决策、结果和边界。",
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
        action=f"{req.requirement_id}「{req.normalized_text[:120]}」：{action}",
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
            evidence_id=f"pf-{index}",
            snapshot_digest=snapshot.snapshot_digest,
            fact_id=fact.fact_id,
        )
        for index, fact in enumerate(facts, 1)
    )
    accepted = tuple(req for req in review.requirements if req.decision == "accepted")
    assessments = tuple(_assessment_for(req, facts) for req in accepted)
    by_requirement = {assessment.requirement_id: assessment for assessment in assessments}
    actions = tuple(
        action
        for req in accepted
        if (action := _action_for(req, by_requirement[req.requirement_id])) is not None
    )[:5]
    limitations = []
    if review.extraction_outcome != "complete":
        limitations.append(review.coverage_note)
    if not accepted:
        limitations.append("没有已接受的要求，无法安全产出可用诊断。")
    if any(r.extraction_status != "extracted" for r in accepted):
        limitations.append("不明确要求保留为 requirement_ambiguous。")
    report = DiagnosticReport(
        snapshot=snapshot,
        review=review,
        personal_evidence=personal_evidence,
        assessments=assessments,
        headline="已完成本次要求覆盖诊断。"
        if review.extraction_outcome == "complete" and accepted
        else "没有可诊断要求，无法安全产出可用诊断。"
        if not accepted
        else "已生成可用但范围有限的诊断。",
        limitations=tuple(limitations),
        actions=actions,
        no_actions_reason=(
            (
                "所有已确认要求都有可回读的评估；没有发现需要新增行动的证据缺口。"
                if accepted
                else "无可诊断要求，无法安全建议行动。"
            )
            if not actions
            else None
        ),
    )

    return validate_grounding(report)

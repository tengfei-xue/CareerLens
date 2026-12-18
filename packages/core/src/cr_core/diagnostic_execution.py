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
from cr_core.diagnostic_grounding import grounded_relation, grounded_relation_v2, signals_v2

_BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s*")

# 早期版本保存的用户可见文案 → 当前文案。读取旧结果时按此映射刷新措辞，
# 证据绑定与哈希不变；映射之外的文本一律不动。
_LEGACY_EXPLANATIONS = {
    "Personal Facts 中没有可确认的相关材料，属于 evidence gap；cannot infer inability。": "no_relevant_fact",
    "Personal Facts 没有可确认的相关材料；这是 evidence gap，cannot infer inability。": "no_relevant_fact",
    "Personal Facts 没有包含与该要求直接对应的材料；这是 evidence gap，cannot infer inability。": "no_relevant_fact",
    "材料含学习或接触限定词，不能据此断言直接实践。": "learning_or_exposure_only",
    "材料显示阅读、学习或接触，不能作为直接实践经历；实践深度仍未知。": "learning_or_exposure_only",
    "材料或要求超出保守匹配语法；实践深度和完整要求支持情况未知。": "unclear_user_claim",
    "材料与要求有词项关联，但无法安全判断实践深度；保留为 Unknown。": "unclear_user_claim",
    "材料存在相互冲突的实践陈述，需要用户澄清。": "conflicting_facts",
    "原始事实包含同一主题的明确实践陈述；仅为 self-reported claim。": "direct_practice_claim",
    "用户材料包含相关技术词项和明确实践表述；该结论仍是 self-reported claim。": "direct_practice_claim",
}
_LEGACY_UNKNOWNS = {
    "用户实践能力、范围及结果尚不能确定。",
    "用户是否具备该能力未知。",
    "是否完成过相关实践工作未知。",
    "实践深度、范围和结果未知。",
}
_LEGACY_REVIEW_COPY = {
    "每条非空 JD 要求行已保留原文定位；类别不明确的条目会标记为待确认。": "每条岗位要求都保留了原文位置；类别不明确的条目会标记为待确认。",
    "JD 没有可供审查的非空要求行。": "岗位描述里没有可以审阅的要求条目。",
    "仅抽取前 40 条；剩余 JD 未覆盖，请缩小输入范围。": "仅抽取前 40 条要求；其余内容未覆盖，请缩小岗位描述范围后重试。",
    "用户在 Requirement Review 中排除该候选项。": "你在审阅要求时排除了这一条。",
}
_LEGACY_REPORT_COPY = {
    "已完成本次要求覆盖诊断。": "已完成本次岗位要求对照。",
    "没有可诊断要求，无法安全产出可用诊断。": "没有可分析的要求，这次无法给出结果。",
    "已生成可用但范围有限的诊断。": "已生成分析结果，但覆盖范围有限。",
    "没有已接受的要求，无法安全产出可用诊断。": "没有已确认的要求，这次无法给出可靠的分析结果。",
    "不明确要求保留为 requirement_ambiguous。": "含义不明确的要求已标记为待确认，未参与判断。",
    "所有已确认要求都有可回读的评估；没有发现需要新增行动的证据缺口。": "所有已确认要求都有可回看的评估；没有发现需要补充材料的地方。",
    "无可诊断要求，无法安全建议行动。": "没有可分析的要求，暂时无法给出行动建议。",
}
_LEGACY_ACTION_SUFFIXES = {
    "clarify_requirement": (
        ("请向岗位方澄清 ", "的实际职责与验收标准。"),
        "记录岗位方对该要求的明确说明并重新审查输入。",
    ),
    "collect_personal_evidence": (
        ("", "：先确认是否有相关经历；若有，补充项目、个人职责和结果，若没有则保持 Unknown。"),
        "新增一条与该 Requirement 直接相关、可回读的 Personal Fact 或澄清记录。",
    ),
}
_LEGACY_COLLECT_COMPLETION = (
    "新增一条与该 Requirement 直接相关、可回读的 Personal Fact 或澄清记录。"
)
_LEGACY_ACTION_WHY_NOW = {
    "clarify_requirement": "JD 要求语义不明确，暂不能判断支持程度。",
    "practice_targeted_skill": "现有材料只有学习或接触记录，无法证明直接实践。",
}
_LEGACY_PRACTICE_COMPLETION = "可回看的代码、实验记录或项目说明，包含个人负责部分和结果。"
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
    r"\b(remote|onsite|hybrid|location|degree|language|visa|bachelor|master|ph\.?\s*d|doctorate)\b"
    r"|地点|学历|语言|签证|本科|学士|硕士|博士|大专|专科",
    re.I,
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
    if _SKILL.search(line) or signals_v2(line):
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
        "每条岗位要求都保留了原文位置；类别不明确的条目会标记为待确认。"
        if requirements
        else "岗位描述里没有可以审阅的要求条目。"
    )
    return RequirementReview(
        snapshot_digest=snapshot.snapshot_digest,
        revision=1,
        extraction_outcome=outcome,
        coverage_note=note
        if outcome != "partial"
        else "仅抽取前 40 条要求；其余内容未覆盖，请缩小岗位描述范围后重试。",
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
                "exclusion_reason": "你在审阅要求时排除了这一条。",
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


def _assessment_for(req: Requirement, facts: tuple, *, grounding_version: str = "v1") -> Assessment:
    relation, support, refs = (
        grounded_relation_v2(req, facts)
        if grounding_version == "v2"
        else grounded_relation(req, facts)
    )
    explanations = {
        "no_relevant_fact": "个人经历里没有可确认的相关材料，这里只能记为材料不足，不能据此判断你不具备该能力。",
        "learning_or_exposure_only": (
            "你的记录只提到学习或接触过这项要求，还不能证明实际做过。"
            if grounding_version == "v2"
            else "你的记录只提到学习或接触过这项技术，还不能证明实际做过。"
        ),
        "unclear_user_claim": "现有描述还看不出你实际做到什么程度，这项要求的支持情况暂时无法判断。",
        "conflicting_facts": "你的几条经历描述互相矛盾，需要你确认哪条符合实际。",
        "direct_practice_claim": "你的经历里有与这项要求直接相关的实践描述；这是你的自述，未经核实。",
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
        else ("你实际做到什么程度、负责范围和结果，目前还无法确定。",),
    )


def refresh_legacy_wording(report: DiagnosticReport) -> DiagnosticReport:
    """把旧版本保存的用户可见措辞映射为当前文案；证据与哈希保持原样。

    仅当字段与已知旧文案完全一致（或可确定性地重建）时才替换；
    任何其它差异原样保留，交由 validate_grounding 判定。
    """
    requirements = {}
    for req in report.review.requirements:
        updates = {}
        mapped = _LEGACY_REVIEW_COPY.get(req.exclusion_reason)
        if req.decision == "excluded" and mapped is not None:
            updates["exclusion_reason"] = mapped
        requirements[req.requirement_id] = req.model_copy(update=updates) if updates else req
    review_updates = {}
    mapped = _LEGACY_REVIEW_COPY.get(report.review.coverage_note)
    if mapped is not None:
        review_updates["coverage_note"] = mapped
    if any(requirements[r.requirement_id] is not r for r in report.review.requirements):
        review_updates["requirements"] = tuple(
            requirements[r.requirement_id] for r in report.review.requirements
        )
    review = report.review.model_copy(update=review_updates) if review_updates else report.review

    assessments = []
    explanation_by_relation = {}
    version = report.grounding_version
    for assessment in report.assessments:
        updates = {}
        relation = _LEGACY_EXPLANATIONS.get(assessment.explanation)
        if relation == assessment.relation:
            expected = _assessment_for(
                requirements[assessment.requirement_id],
                report.snapshot.request.facts,
                grounding_version=version,
            )
            explanation_by_relation[assessment.relation] = expected.explanation
            if (
                assessment.model_copy(
                    update={"explanation": expected.explanation, "unknowns": expected.unknowns}
                )
                == expected
            ):
                updates = {"explanation": expected.explanation, "unknowns": expected.unknowns}
        elif assessment.unknowns and all(item in _LEGACY_UNKNOWNS for item in assessment.unknowns):
            expected = _assessment_for(
                requirements[assessment.requirement_id],
                report.snapshot.request.facts,
                grounding_version=version,
            )
            if assessment.model_copy(update={"unknowns": expected.unknowns}) == expected:
                updates = {"unknowns": expected.unknowns}
        assessments.append(assessment.model_copy(update=updates) if updates else assessment)
    by_requirement = {a.requirement_id: a for a in assessments}

    actions = []
    for action in report.actions:
        req = requirements.get(action.target_requirement_ids[0])
        assessment = by_requirement.get(action.target_requirement_ids[0])
        if req is None or assessment is None:
            actions.append(action)
            continue
        expected = _action_for(req, assessment, grounding_version=version)
        if expected is None or action == expected:
            actions.append(action)
            continue
        updates = {}
        prefix_suffix = _LEGACY_ACTION_SUFFIXES.get(action.action_type)
        if prefix_suffix is not None:
            (prefix, suffix), completion = prefix_suffix
            rebuilt = f"{prefix}{req.requirement_id}「{req.normalized_text[:120]}」{suffix}"
            if action.action == rebuilt:
                updates["action"] = expected.action
            if action.completion_evidence == completion:
                updates["completion_evidence"] = expected.completion_evidence
        if action.why_now == _LEGACY_ACTION_WHY_NOW.get(action.action_type):
            updates["why_now"] = expected.why_now
        legacy_relation = next(
            (relation for old, relation in _LEGACY_EXPLANATIONS.items() if action.why_now == old),
            None,
        )
        if legacy_relation == assessment.relation and legacy_relation in explanation_by_relation:
            updates["why_now"] = expected.why_now
        if (
            action.action_type == "practice_targeted_skill"
            and action.completion_evidence == _LEGACY_PRACTICE_COMPLETION
        ):
            updates["completion_evidence"] = expected.completion_evidence
        if (
            action.action_type == "collect_personal_evidence"
            and action.completion_evidence == _LEGACY_COLLECT_COMPLETION
        ):
            updates["completion_evidence"] = expected.completion_evidence
        candidate = action.model_copy(update=updates) if updates else action
        actions.append(candidate if candidate == expected else action)

    report_updates = {}
    mapped = _LEGACY_REPORT_COPY.get(report.headline)
    if mapped is not None:
        report_updates["headline"] = mapped
    if report.no_actions_reason in _LEGACY_REPORT_COPY:
        report_updates["no_actions_reason"] = _LEGACY_REPORT_COPY[report.no_actions_reason]
    limitations = tuple(
        _LEGACY_REPORT_COPY.get(item, _LEGACY_REVIEW_COPY.get(item, item))
        for item in report.limitations
    )
    if limitations != report.limitations:
        report_updates["limitations"] = limitations
    if review is not report.review:
        report_updates["review"] = review
    if tuple(assessments) != report.assessments:
        report_updates["assessments"] = tuple(assessments)
    if tuple(actions) != report.actions:
        report_updates["actions"] = tuple(actions)
    return report.model_copy(update=report_updates) if report_updates else report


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
            requirements[assessment.requirement_id],
            report.snapshot.request.facts,
            grounding_version=report.grounding_version,
        )
        if assessment != expected:
            raise ValueError("evidence_grounding_mismatch")
    expected_actions = tuple(
        action
        for req in report.review.requirements
        if req.decision == "accepted"
        and (
            action := _action_for(
                req,
                _assessment_for(
                    req,
                    report.snapshot.request.facts,
                    grounding_version=report.grounding_version,
                ),
                grounding_version=report.grounding_version,
            )
        )
        is not None
    )
    if report.grounding_version == "v1":
        expected_actions = expected_actions[:5]
    if report.actions != expected_actions:
        raise ValueError("action_grounding_mismatch")
    return report


def _action_for(
    req: Requirement,
    assessment: Assessment,
    *,
    grounding_version: str = "v1",
) -> ActionSuggestion | None:
    if assessment.relation == "direct_practice_claim" and req.extraction_status == "extracted":
        return None
    basis = (req.job_evidence.evidence_id, *assessment.personal_evidence_ids)
    if grounding_version == "v2":
        if req.extraction_status != "extracted":
            return ActionSuggestion(
                action_id=f"action-{req.requirement_id}",
                title="确认这项要求的实际范围",
                action_type="clarify_requirement",
                target_requirement_ids=(req.requirement_id,),
                basis_evidence_ids=(req.job_evidence.evidence_id,),
                why_now="岗位描述里的含义还不够明确，目前无法可靠判断。",
                action="向招聘方确认这项要求对应的职责边界、工作场景和完成标准，再把明确后的信息重新分析。",
                completion_evidence="记录招聘方给出的明确说明，并据此重新分析。",
                priority="high",
            )
        if assessment.relation == "learning_or_exposure_only":
            return ActionSuggestion(
                action_id=f"action-{req.requirement_id}",
                title="补一个可展示的实践样例",
                action_type="practice_targeted_skill",
                target_requirement_ids=(req.requirement_id,),
                basis_evidence_ids=basis,
                why_now="目前只有学习或接触记录，实践证据还不够。",
                action="围绕这项要求完成一个最小但可展示的实践，记录你的具体动作、产出和结果。",
                completion_evidence="可回看的作品、实验记录或案例说明，能看出你实际完成了什么。",
                priority="high",
            )
        if assessment.relation == "no_relevant_fact":
            return ActionSuggestion(
                action_id=f"action-{req.requirement_id}",
                title="补充相关经历证据",
                action_type="collect_personal_evidence",
                target_requirement_ids=(req.requirement_id,),
                basis_evidence_ids=(req.job_evidence.evidence_id,),
                why_now="目前没有找到能支持这项要求的经历记录。",
                action="先确认是否有相关经历；有的话补充具体场景、你负责的部分和结果，没有就保持未确认，不需要编造。",
                completion_evidence="一条能对应这项要求的真实经历，写明你的具体动作和结果。",
                priority="high",
            )
        return ActionSuggestion(
            action_id=f"action-{req.requirement_id}",
            title="补充实践细节",
            action_type="collect_personal_evidence",
            target_requirement_ids=(req.requirement_id,),
            basis_evidence_ids=basis,
            why_now="现有描述还不足以判断实践深度和覆盖范围。",
            action="补充你实际负责的动作、使用场景、规模和结果，让这段经历能支持更明确的判断。",
            completion_evidence="补充后的经历说明，写清个人职责、场景和可验证结果。",
            priority="high",
        )
    if req.extraction_status != "extracted":
        return ActionSuggestion(
            action_id=f"action-{req.requirement_id}",
            title=f"澄清 {req.requirement_id} 的要求范围",
            action_type="clarify_requirement",
            target_requirement_ids=(req.requirement_id,),
            basis_evidence_ids=(req.job_evidence.evidence_id,),
            why_now="这条岗位要求的含义还不明确，暂时无法判断你的经历能否支持。",
            action=f"请向招聘方确认 {req.requirement_id}「{req.normalized_text[:120]}」的实际职责与验收标准。",
            completion_evidence="记录招聘方对这条要求的明确说明，然后重新分析。",
            priority="high",
        )
    if assessment.relation == "learning_or_exposure_only":
        return ActionSuggestion(
            action_id=f"action-{req.requirement_id}",
            title=f"为「{req.normalized_text[:60]}」补一个可展示的实践样例",
            action_type="practice_targeted_skill",
            target_requirement_ids=(req.requirement_id,),
            basis_evidence_ids=basis,
            why_now="现有记录只有学习或接触，还证明不了实际做过。",
            action=f"针对 {req.requirement_id}「{req.normalized_text[:120]}」，完成可展示的最小实践，记录个人决策、结果和边界。",
            completion_evidence="可回看的代码、实验记录或项目说明，包含个人负责部分和结果。",
            priority="high",
        )
    if assessment.relation == "no_relevant_fact":
        action_type = "collect_personal_evidence"
        title = f"补充「{req.normalized_text[:60]}」的相关事实"
        action = "先确认是否有相关经历；若有，补充项目、个人职责和结果；若没有，就标记为待确认。"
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
        completion_evidence="新增一条与这项岗位要求直接相关、可回看的个人经历或澄清记录。",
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
    assessments = tuple(_assessment_for(req, facts, grounding_version="v2") for req in accepted)
    by_requirement = {assessment.requirement_id: assessment for assessment in assessments}
    actions = tuple(
        action
        for req in accepted
        if (
            action := _action_for(
                req,
                by_requirement[req.requirement_id],
                grounding_version="v2",
            )
        )
        is not None
    )
    limitations = []
    if review.extraction_outcome != "complete":
        limitations.append(review.coverage_note)
    if not accepted:
        limitations.append("没有已确认的要求，这次无法给出可靠的分析结果。")
    if any(r.extraction_status != "extracted" for r in accepted):
        limitations.append("含义不明确的要求已标记为待确认，未参与判断。")
    report = DiagnosticReport(
        grounding_version="v2",
        snapshot=snapshot,
        review=review,
        personal_evidence=personal_evidence,
        assessments=assessments,
        headline="已完成本次岗位要求对照。"
        if review.extraction_outcome == "complete" and accepted
        else "没有可分析的要求，这次无法给出结果。"
        if not accepted
        else "已生成分析结果，但覆盖范围有限。",
        limitations=tuple(limitations),
        actions=actions,
        no_actions_reason=(
            (
                "所有已确认要求都有可回看的评估；没有发现需要补充材料的地方。"
                if accepted
                else "没有可分析的要求，暂时无法给出行动建议。"
            )
            if not actions
            else None
        ),
    )

    return validate_grounding(report)

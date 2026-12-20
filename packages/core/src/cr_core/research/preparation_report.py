"""Local preparation outlines from frozen requirements, not skill assessments."""

from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from cr_core.research.experience_followups import FOLLOWUP_PREFIX
from cr_core.sources.keywords import tokenize
from cr_core.sources.snapshot import Contract

DeliverableKind = Literal["gap_report", "skill_recommendations", "interview_checklist"]


class BackgroundLink(Contract):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)


class PreparationFocus(Contract):
    self_report_status: Literal["has_experience", "no_experience", "unsure"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    skip_background_question: bool = Field(default=False, exclude_if=lambda value: not value)
    line: int = Field(ge=1)
    role_requirement: str = Field(min_length=1, max_length=12000)
    status: Literal["related_background", "not_mentioned"]
    related_background: list[BackgroundLink]

    @model_validator(mode="after")
    def consistent_background(self):
        if self.skip_background_question and self.self_report_status not in {
            "has_experience",
            "no_experience",
        }:
            raise ValueError("skipping a background question requires a resolved self-report")
        if bool(self.related_background) != (self.status == "related_background"):
            raise ValueError("inconsistent background links")
        return self

    def self_report_action(self) -> str | None:
        match self.self_report_status:
            case "has_experience":
                return "你表示做过相关工作。整理一个真实案例，写下自己的职责、做法和结果。"
            case "no_experience":
                return "你表示暂未做过。先做一次小练习，记录过程和结果，再用它准备面试回答。"
            case "unsure":
                return "你暂不确定是否有相关经历。先回顾做过的项目，再决定用案例还是做练习。"
        return None


class PreparationItem(Contract):
    requirement_line: int = Field(ge=1)
    requirement: str = Field(min_length=1)
    background_status: Literal["related_background", "not_mentioned"]
    related_background: list[BackgroundLink]
    actions: list[str] = Field(min_length=1)
    answer_status: Literal["has_experience", "no_experience", "unsure", "skipped"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    citation_ids: list[UUID]
    material_status: Literal["keyword_related", "model_referenced", "not_found"]

    @model_validator(mode="after")
    def consistent_materials(self):
        # A follow-up answer may supplement a requirement that already has
        # related background: the profile can change between the report that
        # asked the question and the draft that records the answer. Both
        # signals stay visible instead of forcing one to be dropped.
        if bool(self.citation_ids) != (self.material_status != "not_found"):
            raise ValueError("inconsistent material links")
        if len(self.citation_ids) != len(set(self.citation_ids)):
            raise ValueError("duplicate material links")
        return self


class PreparationSection(Contract):
    kind: DeliverableKind
    items: list[PreparationItem] = Field(min_length=1)


class PreparationReport(Contract):
    schema_version: Literal["interview-preparation-report-v1"] = "interview-preparation-report-v1"
    method: Literal["local-requirement-outline-v1", "model-requirement-actions-v1"] = (
        "local-requirement-outline-v1"
    )
    draft_id: UUID
    draft_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    sections: list[PreparationSection] = Field(min_length=1, max_length=3)
    limitations: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_sections(self):
        kinds = [section.kind for section in self.sections]
        if len(kinds) != len(set(kinds)):
            raise ValueError("duplicate deliverables")
        lines = [[item.requirement_line for item in section.items] for section in self.sections]
        if len(lines[0]) != len(set(lines[0])) or any(value != lines[0] for value in lines):
            raise ValueError("inconsistent requirement coverage")
        expected = (
            "keyword_related"
            if self.method == "local-requirement-outline-v1"
            else "model_referenced"
        )
        if any(
            item.material_status not in {expected, "not_found"}
            for section in self.sections
            for item in section.items
        ):
            raise ValueError("inconsistent preparation method")
        return self


_QUESTION_TAG = re.compile(
    r"^(?:练习题|练习回答|练习|演练问题|演练题|演练|排练题|彩排问题|自问自答|自问|rehearsal\s*问题)"
    r"\s*[：:]\s*",
    re.IGNORECASE,
)
_CRITERIA_TAG = re.compile(
    r"(?:完成标准总检|完成检查|完成标准|完成标志|检验|检查方式|检查结果)\s*(?:是|[：:])\s*"
)


def canonical_action(action: str) -> str:
    """Normalize provider label variants to one server vocabulary.

    Only the leading question label and completion label are rewritten; the
    sentence body stays verbatim. The reserved follow-up label is untouched
    because it is a separate interaction kind, not a practice question.
    """
    text = action.strip()
    if not text or text.startswith(FOLLOWUP_PREFIX):
        return text
    text = _QUESTION_TAG.sub("演练题：", text, count=1)
    return _CRITERIA_TAG.sub("完成标准：", text)


def _terms(value: str) -> set[str]:
    return {term for term in tokenize(value) if len(term) >= 2}


def outline_actions(
    kind: DeliverableKind,
    requirement: str,
    *,
    related: bool,
    materials: bool = False,
    self_report_action: str | None = None,
) -> list[str]:
    """One deterministic action list per deliverable kind, shared by every caller."""
    background_action = self_report_action or (
        "整理关联经历中自己的职责、技术选择和结果，准备具体例子；文本相关不代表已掌握。"
        if related
        else "个人背景尚未提到此项：补充已有经历；若没有相关经历，再安排学习与实践。"
    )
    if kind == "gap_report":
        return [
            background_action,
            f"对照岗位原文「{requirement}」，自查适用场景与需要补充的细节。",
        ]
    if kind == "skill_recommendations":
        actions = [
            f"以「{requirement}」为主题，梳理概念、使用场景及常见限制。",
            "用一个最小实践验证理解，记录步骤、结果与遇到的问题。",
            "阅读下列关键词相关资料并核对适用性。"
            if materials
            else "本次未检索到相关资料，需补充可靠的学习来源。",
        ]
        if self_report_action:
            actions.insert(0, self_report_action)
        return actions
    if kind == "interview_checklist":
        return [
            f"练习回答：你会如何在实际工作中处理「{requirement}」？",
            background_action,
            "按问题背景、个人行动、结果与复盘组织回答；不把练习描述成真实工作经历。",
            "自查能否解释方案取舍、失败场景和验证方法，记录仍需练习的内容。",
        ]
    raise ValueError("unsupported deliverable")


def build_preparation_report(
    *,
    draft_id: UUID,
    draft_digest: str,
    focus: list[PreparationFocus],
    deliverables: list[DeliverableKind],
    verified_materials: dict[UUID, str],
) -> PreparationReport:
    """Caller supplies restored quotes only; text is never treated as instructions.

    Keyword overlap is a navigation aid, not verification that a source teaches
    a requirement. No mastery scores, invented experience, or source conclusions.
    """
    if not focus or len({item.line for item in focus}) != len(focus):
        raise ValueError("invalid preparation requirements")
    materials = [(key, _terms(value)) for key, value in verified_materials.items()]
    sections = []
    for kind in deliverables:
        items = []
        for item in focus:
            requirement = item.role_requirement
            terms = _terms(requirement)
            citations = [
                key
                for key, material_terms in materials
                if terms and len(terms & material_terms) >= min(2, len(terms))
            ]
            actions = outline_actions(
                kind,
                requirement,
                related=item.status == "related_background",
                materials=bool(citations),
                self_report_action=item.self_report_action(),
            )
            items.append(
                PreparationItem(
                    requirement_line=item.line,
                    requirement=requirement,
                    background_status=item.status,
                    related_background=item.related_background,
                    actions=actions,
                    citation_ids=citations,
                    material_status="keyword_related" if citations else "not_found",
                )
            )
        sections.append(PreparationSection(kind=kind, items=items))
    return PreparationReport(
        draft_id=draft_id,
        draft_digest=draft_digest,
        sections=sections,
        limitations=[
            "依据确认时保存的岗位要求和个人背景生成准备提纲，未进行模型分析或能力测评。",
            "未提到不代表不会；关联经历不代表满足岗位要求。",
            "资料仅按关键词关联，引用保留原文；建议与练习题是准备提示，不是来源中的结论。",
        ],
    )

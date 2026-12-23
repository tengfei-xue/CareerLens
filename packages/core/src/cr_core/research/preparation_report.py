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
    excerpt: str | None = Field(
        default=None, max_length=160, exclude_if=lambda value: value is None
    )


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
    # Display labels cut from the requirement itself, so a reader never has to
    # guess which part of the role text a section is about.
    short_title: str | None = Field(default=None, exclude_if=lambda value: value is None)
    category: str | None = Field(default=None, exclude_if=lambda value: value is None)
    # Answer points for the rehearsal questions of this requirement. Only the
    # interview checklist carries them; other sections stay without an outline.
    answer_outline: list[str] = Field(
        default_factory=list, max_length=3, exclude_if=lambda value: not value
    )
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


class PreparationOverview(Contract):
    verdict: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=240)
    strengths: list[str] = Field(default_factory=list, max_length=4)
    risks: list[str] = Field(default_factory=list, max_length=4)


class PreparationFollowUp(Contract):
    question: str = Field(min_length=1, max_length=240)
    answer_outline: list[str] = Field(min_length=1, max_length=3)
    rubric: str = Field(min_length=1, max_length=240)


class PreparationFocusPoint(Contract):
    key: str = Field(min_length=1, max_length=60)
    category: str = Field(min_length=1, max_length=24)
    short_title: str = Field(min_length=1, max_length=120)
    requirement_lines: list[int] = Field(min_length=1, max_length=20)
    background_status: Literal["related_background", "not_mentioned"]
    related_background: list[BackgroundLink] = Field(default_factory=list)
    action_steps: list[str] = Field(min_length=1, max_length=6)
    follow_ups: list[PreparationFollowUp] = Field(min_length=1, max_length=4)
    citation_ids: list[UUID] = Field(default_factory=list)
    material_status: Literal["keyword_related", "model_referenced", "not_found"]

    @model_validator(mode="after")
    def consistent_focus_point(self):
        if len(self.requirement_lines) != len(set(self.requirement_lines)):
            raise ValueError("duplicate focus point requirement lines")
        if bool(self.citation_ids) != (self.material_status != "not_found"):
            raise ValueError("inconsistent focus point material links")
        if len(self.citation_ids) != len(set(self.citation_ids)):
            raise ValueError("duplicate focus point material links")
        return self


class SuggestedAction(Contract):
    focus_key: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=120)
    kind: Literal["gap_check", "interview_practice"]
    estimated_minutes: Literal[15, 20, 30]


class PreparationReport(Contract):
    schema_version: Literal["interview-preparation-report-v1"] = "interview-preparation-report-v1"
    method: Literal["local-requirement-outline-v1", "model-requirement-actions-v1"] = (
        "local-requirement-outline-v1"
    )
    draft_id: UUID
    draft_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    sections: list[PreparationSection] = Field(min_length=1, max_length=3)
    limitations: list[str] = Field(min_length=1)
    overview: PreparationOverview | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    focus_points: list[PreparationFocusPoint] = Field(
        default_factory=list, max_length=8, exclude_if=lambda value: not value
    )
    suggested_actions: list[SuggestedAction] = Field(
        default_factory=list, max_length=12, exclude_if=lambda value: not value
    )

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
        focus_keys = [point.key for point in self.focus_points]
        if len(focus_keys) != len(set(focus_keys)):
            raise ValueError("duplicate focus point keys")
        if any(action.focus_key not in focus_keys for action in self.suggested_actions):
            raise ValueError("suggested action references an unknown focus point")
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


# Wording that states a qualification bar rather than a capability. These lines
# are labelled as they are instead of being filed under a knowledge dimension.
_CONSTRAINT_RE = re.compile(
    r"(?:本科|硕士|博士|大专|学历|学位|工作年限|年(?:以上|及以上)|应届|届|证书|资格|年龄|"
    r"政治|户口|性别|四六级)"
)

# Knowledge dimensions a reader can group requirements by, most specific first:
# the first dimension whose keywords appear in the requirement wins, so a
# requirement about transaction boundaries is not filed under the broader
# database bucket. ASCII keywords match on word boundaries only, otherwise
# "Go" would match inside "Golang" and "AI" inside "Tailwind".
_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("事务边界", ("事务", "隔离级别", "回滚", "一致性", "事务边界", "acid")),
    (
        "缓存与并发",
        (
            "缓存",
            "redis",
            "memcached",
            "并发",
            "多线程",
            "线程安全",
            "线程池",
            "死锁",
            "锁",
            "限流",
            "熔断",
            "降级",
            "协程",
            "高并发",
            "qps",
        ),
    ),
    (
        "数据库",
        (
            "数据库",
            "mysql",
            "postgresql",
            "oracle",
            "sql",
            "索引",
            "慢查询",
            "分库分表",
            "读写分离",
            "mongodb",
            "elasticsearch",
            "hbase",
            "nosql",
            "存储引擎",
            "查询优化",
        ),
    ),
    (
        "消息与异步",
        (
            "kafka",
            "rocketmq",
            "rabbitmq",
            "celery",
            "消息队列",
            "消息",
            "削峰",
            "死信",
            "延迟队列",
            "流处理",
            "flink",
        ),
    ),
    (
        "网络与协议",
        (
            "网络",
            "http",
            "https",
            "tcp",
            "udp",
            "协议",
            "rpc",
            "网关",
            "dns",
            "负载均衡",
            "restful",
            "websocket",
            "计算机网络",
        ),
    ),
    (
        "前端与交互",
        (
            "前端",
            "react",
            "vue",
            "javascript",
            "typescript",
            "css",
            "html",
            "组件",
            "页面",
            "浏览器",
            "node",
            "小程序",
            "可视化",
        ),
    ),
    (
        "后端语言与框架",
        (
            "java",
            "golang",
            "go",
            "python",
            "c++",
            "c#",
            "rust",
            "php",
            "后端",
            "服务端",
            "spring",
            "mybatis",
            "fastapi",
            "django",
            "gin",
        ),
    ),
    (
        "AI 与智能体",
        (
            "ai",
            "llm",
            "agent",
            "rag",
            "langchain",
            "langgraph",
            "大模型",
            "人工智能",
            "机器学习",
            "深度学习",
            "智能体",
            "向量",
            "提示词",
            "多模态",
            "pytorch",
            "tensorflow",
        ),
    ),
    (
        "系统设计与架构",
        (
            "架构",
            "微服务",
            "分布式",
            "系统设计",
            "高可用",
            "可扩展",
            "设计模式",
            "重构",
            "容量",
            "可观测",
            "性能",
            "调优",
            "排查",
            "故障",
            "压测",
            "操作系统",
        ),
    ),
    (
        "工程与质量",
        (
            "测试",
            "部署",
            "运维",
            "监控",
            "日志",
            "告警",
            "版本控制",
            "git",
            "敏捷",
            "文档",
            "devops",
            "代码规范",
        ),
    ),
    ("数据结构与算法", ("数据结构", "算法", "复杂度", "排序", "动态规划")),
)
_OTHER_CATEGORY = "其他要求"

_SHORT_TITLE_MAX = 12
_SHORT_TITLE_MIN = 6
_SHORT_TITLE_SEPARATORS = "、，,/和与及 \t"
# Requirement-level wording that says how well a skill is wanted, not what the
# skill is; it carries no information in a short label.
_LEADING_FILLER = re.compile(
    r"^(?:熟悉|掌握|了解|精通|熟练|具备|具有|能够|可以|善于|要求|负责|参与|从事|做过|"
    r"使用|运用|优先|良好|一定|有|会|能)\s*"
)
_TRAILING_FILLER = re.compile(r"(?:经验者优先|者优先|及以上|以上)$")


def _keyword_matches(text: str, keyword: str) -> bool:
    if keyword.isascii():
        return re.search(rf"(?<![A-Za-z0-9]){re.escape(keyword)}(?![A-Za-z0-9])", text) is not None
    return keyword in text


def short_title_for(requirement: str) -> str | None:
    """Core knowledge point of one requirement as a short display label.

    The label is cut from the requirement itself: requirement-level wording is
    dropped and an over-long phrase is cut at a phrase boundary. Nothing is
    invented, and a short phrase is returned as it is rather than padded.
    """
    text = re.sub(r"\s+", " ", requirement).strip()
    for _ in range(3):
        stripped = _LEADING_FILLER.sub("", text).strip()
        if stripped == text:
            break
        text = stripped
    # Stripping a requirement-level word can leave a dangling particle behind.
    text = re.sub(r"^的\s*", "", text)
    text = _TRAILING_FILLER.sub("", text).strip()
    if not text:
        return None
    if len(text) <= _SHORT_TITLE_MAX:
        return text
    boundaries = [
        index
        for index, char in enumerate(text[: _SHORT_TITLE_MAX + 1])
        if char in _SHORT_TITLE_SEPARATORS
    ]
    # Prefer a phrase boundary that still carries the point and does not leave a
    # stray numeral behind; only a phrase with no usable boundary is cut flat,
    # and that cut is marked as incomplete.
    for boundary in sorted(boundaries, reverse=True):
        label = text[:boundary].rstrip(_SHORT_TITLE_SEPARATORS).strip()
        if len(label) >= _SHORT_TITLE_MIN and not label[-1].isdigit():
            return label
    if boundaries:
        return text[: boundaries[-1]].rstrip(_SHORT_TITLE_SEPARATORS).strip()
    return f"{text[:_SHORT_TITLE_MAX].rstrip(_SHORT_TITLE_SEPARATORS).strip()}…"


def category_for(requirement: str) -> str:
    """Knowledge dimension of one requirement.

    A qualification bar such as education or years of experience is not a
    capability, so it is labelled as-is instead of being filed under a
    knowledge dimension.
    """
    if _CONSTRAINT_RE.search(requirement):
        return _OTHER_CATEGORY
    lowered = requirement.lower()
    for label, keywords in _CATEGORY_RULES:
        if any(_keyword_matches(lowered, keyword) for keyword in keywords):
            return label
    return _OTHER_CATEGORY


def answer_outline_for(requirement: str, *, related: bool) -> list[str]:
    """Two to three answer points for the rehearsal questions of one requirement.

    The outline is a skeleton of how to answer, derived from the requirement and
    the background verdict; it never states an experience the reader does not
    have.
    """
    title = short_title_for(requirement) or requirement
    return [
        f"先说明「{title}」要解决的问题与适用场景，再给出自己的处理思路。",
        (
            "结合背景里已有的经历或刚完成的练习，讲清做法、技术选择与结果，用一个具体例子支撑。"
            if related
            else "背景里还没有对应经历：先讲学习与练习得到的做法，再说明它与真实经历的差距。"
        ),
        "最后说明方案取舍、适用边界与验证方式：什么情况下不适用，以及如何确认效果。",
    ]


def fill_missing_labels(item: dict, section_kind: str) -> dict:
    """Return an item with any absent display label derived from its requirement.

    Reports persisted before these labels existed carry them in neither the
    stored body nor the read view. Instead of regenerating those reports, the
    labels are derived on read with the same functions used at build time, so
    every report — old or new — presents the structured fields identically.
    """
    requirement = item.get("requirement") or ""
    filled = dict(item)
    if not filled.get("short_title"):
        filled["short_title"] = short_title_for(requirement)
    if not filled.get("category"):
        filled["category"] = category_for(requirement)
    if section_kind == "interview_checklist" and not filled.get("answer_outline"):
        filled["answer_outline"] = answer_outline_for(
            requirement, related=filled.get("background_status") == "related_background"
        )
    return filled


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
                    short_title=short_title_for(requirement),
                    category=category_for(requirement),
                    answer_outline=(
                        answer_outline_for(requirement, related=item.status == "related_background")
                        if kind == "interview_checklist"
                        else []
                    ),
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

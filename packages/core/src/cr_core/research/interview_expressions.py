"""Deterministic interview outlines from confirmed profile and answer text."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

from cr_core.preparation import _profile_entries
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.user_questions import UserAnswer

_EXCERPT_LIMIT = 500


def _source(entry: dict[str, str]) -> dict[str, str]:
    return {
        "origin": "profile",
        "label": entry["title"][:160],
        "excerpt": entry["text"][:_EXCERPT_LIMIT],
    }


def _confirmed_answer(
    focus: Sequence[PreparationFocus], answers: Mapping[int, UserAnswer]
) -> tuple[PreparationFocus, UserAnswer] | None:
    for item in focus:
        answer = answers.get(item.line)
        if answer is not None and answer.status == "has_experience":
            return item, answer
    return None


def build_interview_expressions(
    role_title: str,
    focus: Sequence[PreparationFocus],
    content: dict,
    answers: Mapping[int, UserAnswer],
) -> dict[str, object]:
    """Build three neutral practice outlines without assessing competence."""
    relevance = Counter(link.id for item in focus for link in item.related_background)
    summary = _profile_entries({"basics": content.get("basics")})
    projects = _profile_entries({"projects": content.get("projects"), "work": content.get("work")})
    learning = _profile_entries({"learning": content.get("learning")})

    def best(entries: list[dict[str, str]]) -> dict[str, str] | None:
        return max(entries, key=lambda entry: relevance[entry["id"]], default=None)

    introduction = summary[0] if summary else best([*projects, *learning])
    project = best(projects)
    confirmed = _confirmed_answer(focus, answers)
    behavioral = confirmed[0] if confirmed is not None else (focus[0] if focus else None)

    introduction_outline: dict[str, object] = {
        "kind": "self_introduction",
        "prompts": [
            f"用约 60 秒说明你的相关背景、一至两个代表性经历，以及你为何申请「{role_title}」。",
            "仅使用已确认的事实；需要核对的数字、职责和成果请明确标注为待核对。",
        ],
    }
    if introduction is not None:
        introduction_outline["source"] = _source(introduction)

    project_prompts = [
        "从自己的工作或项目经历中选择最相关的一项，按背景、任务、行动、结果和复盘准备。",
        "明确区分个人行动与团队成果，并标出仍需核对的日期、指标和职责。",
    ]
    project_outline: dict[str, object] = {
        "kind": "project_story",
        "prompts": project_prompts,
    }
    if project is not None:
        project_outline["prompts"] = [
            f"围绕你记录的「{project['title']}」，按背景、任务、行动、结果和复盘梳理一个项目故事。",
            "明确区分个人行动与团队成果，并标出仍需核对的日期、指标和职责。",
        ]
        project_outline["source"] = _source(project)

    if behavioral is not None:
        behavioral_prompts = [
            "围绕下方岗位要求准备回应。说明具体情境、你亲自采取的行动、结果和复盘。",
            "只基于可核对的经历；不确定的细节保留为待确认，不推断或夸大。",
        ]
    else:
        behavioral_prompts = [
            "准备一个与岗位相关的行为事例，说明具体情境、你亲自采取的行动、结果和复盘。",
            "只基于可核对的经历；不确定的细节保留为待确认，不推断或夸大。",
        ]
    if confirmed is not None:
        behavioral_prompts[1] = "用本次补充的经历选取例子，并核对准备讲述的细节。"

    behavioral_outline: dict[str, object] = {
        "kind": "behavioral_answer",
        "prompts": behavioral_prompts,
    }
    if behavioral is not None:
        behavioral_outline["requirement"] = {
            "line": behavioral.line,
            "text": behavioral.role_requirement,
        }
    if confirmed is not None:
        behavioral_outline["source"] = {
            "origin": "answer",
            "label": "本次补充",
            "excerpt": confirmed[1].detail[:_EXCERPT_LIMIT],
        }

    return {
        "schema_version": "interview-expression-outlines-v1",
        "role_title": role_title,
        "outlines": [introduction_outline, project_outline, behavioral_outline],
    }

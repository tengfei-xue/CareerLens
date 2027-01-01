"""Owner-scoped original preparation context and reproducible report binding."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import text

from cr_core.preparation_plans import _digest
from cr_core.research.planning import PlanSnapshot, PreparationBinding
from cr_core.research.preparation_report import PreparationFocus, build_preparation_report
from cr_core.research.tasks import ResearchTaskError
from cr_core.research.user_questions import (
    UserAnswer,
    UserQuestion,
    follow_up_questions,
    questions_for_focus,
    validate_answers,
)

# 用户补充过经历时，行动文案的统一开头。差距自查以它开头，练习类章节把它放在后面，
# 避免同一段自述在三个练习类型里都顶着同一个标题。
EXPERIENCE_ACTION = "围绕你补充的经历整理回答："
EXPERIENCE_ACTION_CLOSE = "，按自己的职责、技术选择与实际结果讲清，只讲真实做过的事。"


@dataclass(frozen=True)
class PreparationContext:
    binding: PreparationBinding
    focus: tuple[PreparationFocus, ...]
    self_reports: dict[int, UserAnswer] = field(default_factory=dict)
    focus_note: str | None = None
    interview_date: str | None = None


def load_preparation_context(session, identity, plan: PlanSnapshot) -> PreparationContext:
    binding = plan.preparation
    if binding is None:
        raise ResearchTaskError("preparation_binding_invalid")
    row = (
        session.execute(
            text("""
        SELECT snapshot_json,snapshot_sha256 FROM interview_preparation_plans
        WHERE workspace_id=:w AND owner_id=:a AND id=:p
        """),
            {"w": identity.workspace_id, "a": identity.actor_id, "p": binding.draft_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ResearchTaskError("preparation_context_unavailable")
    saved = row["snapshot_json"]
    try:
        valid = (
            _digest(saved) == row["snapshot_sha256"] == binding.draft_digest
            and saved["schema_version"]
            in {"interview-preparation-plan-v1", "interview-preparation-plan-v2"}
            and saved["role"]["id"] == str(binding.role_id)
            and saved["role"]["revision"] == binding.role_revision
            and saved["profile"]["version_id"] == str(binding.profile_version_id)
            and saved["profile"]["revision"] == binding.profile_revision
            and saved["deliverables"] == binding.deliverables
            and saved["time_budget_seconds"] == binding.time_budget_seconds
            and saved["role"]["title"].strip() == plan.request.job.title
            and saved["role"]["description"].replace("\r\n", "\n").replace("\r", "\n").strip()
            == plan.request.job.text
        )
        items = saved["preparation_focus"]
        if saved.get("privacy", {}).get("use_personal_background") is False:
            # Older drafts cleared the links but kept the match from the original comparison.
            items = [dict(item, status="not_mentioned", related_background=[]) for item in items]
        focus = tuple(PreparationFocus.model_validate(item) for item in items)
        focus_note = saved.get("focus")
        interview_date = saved.get("interview_date")
        if focus_note is not None and (
            not isinstance(focus_note, str) or not focus_note.strip() or len(focus_note) > 1000
        ):
            raise ValueError("invalid preparation focus")
        if interview_date is not None:
            if not isinstance(interview_date, str):
                raise ValueError("invalid interview date")
            date.fromisoformat(interview_date)
    except (KeyError, TypeError, ValueError):
        raise ResearchTaskError("preparation_binding_invalid") from None
    if not valid or not focus:
        raise ResearchTaskError("preparation_binding_invalid")
    reports: dict[int, UserAnswer] = {}
    try:
        for answer, question in zip(
            saved.get("followup_answers", []),
            saved.get("followup_questions", []),
            strict=True,
        ):
            reports[question["line"]] = UserAnswer(
                question_id=hashlib.sha256(
                    f"followup-answer-v1:{question['line']}:{question['prompt']}".encode()
                ).hexdigest()[:24],
                status="has_experience",
                detail=answer["answer"],
            )
    except (KeyError, TypeError, ValueError):
        raise ResearchTaskError("preparation_binding_invalid") from None
    return PreparationContext(binding, focus, reports, focus_note, interview_date)


def load_preparation_answers(
    session, identity, run_id, context: PreparationContext
) -> dict[int, list[UserAnswer]]:
    rows = session.execute(
        text("""SELECT batch_no,plan_digest,questions_json,answers_json,submitted_at
            FROM task_user_questions WHERE workspace_id=:w AND owner_id=:a AND run_id=:r
            ORDER BY batch_no"""),
        {"w": identity.workspace_id, "a": identity.actor_id, "r": run_id},
    ).all()
    questions = questions_for_focus(list(context.focus))
    result: dict[int, list[UserAnswer]] = {}
    for number, row in enumerate(rows, 1):
        if row.submitted_at is None:
            raise ResearchTaskError("interaction_answers_required")
        if (
            row.batch_no != number
            or not questions
            or row.plan_digest != context.binding.draft_digest
            or tuple(UserQuestion.model_validate(q) for q in row.questions_json) != questions
        ):
            raise ResearchTaskError("interaction_questions_conflict")
        answers = [UserAnswer.model_validate(a) for a in row.answers_json]
        ordered = validate_answers(questions, answers, final=True)
        for question, answer in zip(questions, ordered, strict=True):
            result.setdefault(question.requirement_line, []).append(answer)
        questions = follow_up_questions(questions, answers, batch_no=number + 1)
    # A single historical submitted batch is a complete pre-upgrade interaction.
    if len(rows) > 1 and questions:
        raise ResearchTaskError("interaction_answers_required")
    return result


def preparation_body(context: PreparationContext, claims, *, answers=None) -> dict:
    materials = {}
    for claim in claims:
        if claim.claim_type != "fact" or claim.review_status != "verified":
            continue
        for ref in claim.citations:
            if ref.source_version_id not in context.binding.source_version_ids:
                raise ResearchTaskError("preparation_citation_unbound")
            if ref.chunk_id in materials and materials[ref.chunk_id] != ref.text:
                raise ResearchTaskError("preparation_citation_conflict")
            materials[ref.chunk_id] = ref.text
    body = build_preparation_report(
        draft_id=context.binding.draft_id,
        draft_digest=context.binding.draft_digest,
        focus=[
            item.model_copy(update={"self_report_status": None})
            if (answers or {}).get(item.line)
            else item
            for item in context.focus
        ],
        deliverables=context.binding.deliverables,
        verified_materials=materials,
    ).model_dump(mode="json")
    for section in body["sections"]:
        for item in section["items"]:
            recorded = (answers or {}).get(item["requirement_line"])
            if not recorded:
                continue
            answer, *followups = recorded
            item["answer_status"] = answer.status
            if answer.status == "has_experience":
                detail = answer.detail.rstrip("。")
                action = f"{EXPERIENCE_ACTION}{detail}{EXPERIENCE_ACTION_CLOSE}"
            elif answer.status == "no_experience":
                action = "你表示暂无相关经历：先安排学习与最小实践，再用真实练习过程准备回答。"
            elif answer.status == "unsure":
                action = "你暂不确定相关经历：先回顾实际做过的工作或项目，再决定需要练习的内容。"
            else:
                action = "你选择暂时跳过此项：保留为待确认内容，不判断为缺少能力。"
            if answer.detail and answer.status in {"no_experience", "unsure"}:
                action += f" 你的补充：{answer.detail}"
            # Replace the request for background already answered by the user.
            item["actions"] = [
                action if value.startswith("个人背景尚未提到此项：") else value
                for value in item["actions"]
            ]
            if section["kind"] == "skill_recommendations":
                item["actions"].append(action)
            for number, followup in enumerate(followups, 2):
                if followup.detail:
                    label = "职责与行动" if number == 2 else "实际结果"
                    item["actions"].append(f"你补充的{label}：{followup.detail}")
    return body

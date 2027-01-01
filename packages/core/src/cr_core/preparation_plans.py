"""Version-bound interview preparation drafts; generation is deterministic and local."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from cr_core.memory.service import FactReference, select_fact_copies
from cr_core.preferences import preparation_context_privacy
from cr_core.preparation import compare_role_to_profile
from cr_core.requirement_decisions import decision_overlay
from cr_core.research.experience_followups import followup_prompt
from cr_core.tenancy import WorkspaceContext, workspace_session


class PreparationPlanError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class ExperienceFollowupAnswer(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True, str_strip_whitespace=True
    )
    line: StrictInt = Field(ge=1)
    answer: str = Field(min_length=1, max_length=400)

    @field_validator("answer")
    @classmethod
    def require_safe_answer(cls, value: str) -> str:
        import re

        if re.search(
            r"\x00|-----BEGIN .*PRIVATE KEY|\b(?:password|api_key|secret_key)\s*[:=]|\bsk-[A-Za-z0-9]{20,}",
            value,
            re.I,
        ):
            raise ValueError("invalid experience followup answer")
        return value


class CreatePreparationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    role_id: UUID = Field(strict=False)
    role_revision: StrictInt = Field(ge=1, le=100000)
    role_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile_revision: StrictInt = Field(ge=1, le=100000)
    profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decisions_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    deliverables: list[Literal["gap_report", "skill_recommendations", "interview_checklist"]] = (
        Field(min_length=1, max_length=3)
    )
    time_budget_seconds: StrictInt = Field(ge=600, le=1800)
    memory_references: list[FactReference] = Field(default_factory=list, max_length=5)
    followup_task_id: UUID | None = Field(default=None, strict=False)
    followup_answers: list[ExperienceFollowupAnswer] = Field(default_factory=list, max_length=2)
    focus: str | None = Field(default=None, max_length=1000)
    interview_date: date | None = Field(default=None, strict=False)

    @field_validator("focus", mode="before")
    @classmethod
    def normalize_focus(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("interview_date", mode="before")
    @classmethod
    def normalize_interview_date(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_choices(self):
        if self.time_budget_seconds not in (600, 1200, 1800):
            raise ValueError("unsupported preparation time budget")
        if len(self.deliverables) != len(set(self.deliverables)):
            raise ValueError("duplicate deliverables")
        if len({ref.id for ref in self.memory_references}) != len(self.memory_references):
            raise ValueError("duplicate memory references")
        if bool(self.followup_task_id) != bool(self.followup_answers) or len(
            {answer.line for answer in self.followup_answers}
        ) != len(self.followup_answers):
            raise ValueError("invalid followup answers")
        return self

    @classmethod
    def validate_request(cls, value):
        result = cls.model_validate(value)
        return result


def _digest(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def require_current_decisions(expected: str | None, overlay: dict) -> None:
    if expected is None:
        matches = not any(item["is_current"] for item in overlay["items"])
    else:
        matches = expected == overlay["sha256"]
    if not matches:
        raise PreparationPlanError("preparation_context_stale")


def _snapshot(
    role,
    profile,
    deliverables: list[str],
    time_budget_seconds: int,
    *,
    comparison: dict,
    decisions: dict | None,
    focus: str | None = None,
    interview_date: date | None = None,
    privacy: dict[str, bool] | None = None,
) -> dict:
    preparation_focus_items = [
        {
            "line": item["line"],
            "role_requirement": item["text"],
            "status": item["status"],
            "related_background": [
                {
                    "id": entry["id"],
                    "title": entry["title"],
                    **({"excerpt": entry["excerpt"]} if entry.get("excerpt") else {}),
                }
                for entry in item["profile_entries"]
            ],
        }
        for item in comparison["requirements"]
    ]
    snapshot = {
        "schema_version": "interview-preparation-plan-v1",
        "role": {
            "id": str(role["id"]),
            "revision": role["revision"],
            "sha256": role["content_sha256"],
            "title": role["title"],
            "company": role["company"],
            "description": role["description"],
        },
        "profile": {
            "version_id": str(profile["id"]),
            "revision": profile["revision"],
            "sha256": profile["content_sha256"],
        },
        "preparation_focus": preparation_focus_items,
        "deliverables": deliverables,
        "time_budget_seconds": time_budget_seconds,
        "generation": {
            "kind": "deterministic_saved_text_comparison",
            "external_processing": False,
            "interpretation": comparison["interpretation"],
        },
    }
    if focus is not None:
        snapshot["focus"] = focus
    if interview_date is not None:
        snapshot["interview_date"] = interview_date.isoformat()
    snapshot["privacy"] = privacy or {
        "use_personal_background": True,
        "use_saved_sources": True,
    }
    if decisions is not None:
        snapshot["schema_version"] = "interview-preparation-plan-v2"
        snapshot["decisions_sha256"] = decisions["sha256"]
        for item, decision in zip(preparation_focus_items, decisions["items"], strict=True):
            if decision["is_current"]:
                item["self_report_status"] = decision["status"]
                if decision["status"] in {"has_experience", "no_experience"}:
                    item["skip_background_question"] = True
    snapshot["preparation_focus"] = preparation_focus(snapshot)
    return snapshot


def preparation_focus(snapshot: dict) -> list[dict]:
    """Apply draft privacy without modifying historical data covered by its digest."""
    items = snapshot["preparation_focus"]
    if snapshot.get("privacy", {}).get("use_personal_background") is not False:
        return items
    # Old v2 drafts retained decisions even after clearing profile links. Only
    # answers explicitly supplied for this draft can suppress new questions.
    answered = {answer["line"] for answer in snapshot.get("followup_answers", [])}
    visible = []
    for item in items:
        entry = dict(item, status="not_mentioned", related_background=[])
        entry.pop("self_report_status", None)
        entry.pop("skip_background_question", None)
        if entry["line"] in answered:
            entry.update(self_report_status="has_experience", skip_background_question=True)
        visible.append(entry)
    return visible


def _view(row, snapshot: dict) -> dict:
    digest = _digest(snapshot)
    if digest != row["snapshot_sha256"]:
        raise PreparationPlanError("preparation_snapshot_corrupt")
    return {
        "id": str(row["id"]),
        "created_at": row["created_at"].isoformat(),
        "snapshot": snapshot,
        "digest": digest,
    }


def preparation_memory_references(snapshot: dict) -> list[FactReference]:
    return [
        FactReference(id=item["id"], revision=item["revision"])
        for item in snapshot.get("memory_selection", [])
    ]


def get_preparation_plan(engine, identity: WorkspaceContext, plan_id: UUID) -> dict:
    """Recover the exact owner-scoped draft, never recompute it from newer inputs."""
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text("""
                SELECT id,created_at,snapshot_json,snapshot_sha256
                FROM interview_preparation_plans
                WHERE workspace_id=:workspace AND owner_id=:actor AND id=:plan
                """),
                {"workspace": identity.workspace_id, "actor": identity.actor_id, "plan": plan_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise PreparationPlanError("preparation_plan_not_found")
        return _view(row, dict(row["snapshot_json"]))


class PreparationDraftSummary(BaseModel):
    model_config = ConfigDict(strict=True)
    id: UUID
    role_id: UUID
    role_title: str = Field(min_length=1, max_length=120)
    role_company: str | None = Field(max_length=120)
    created_at: str


def list_preparation_drafts(engine, identity: WorkspaceContext) -> list[dict]:
    """List recent unconverted drafts without exposing their saved profile snapshot."""
    with workspace_session(engine, identity, read_only=True) as session:
        rows = (
            session.execute(
                text("""
                SELECT p.id,p.role_id,p.created_at,p.snapshot_json,p.snapshot_sha256
                FROM interview_preparation_plans p
                WHERE p.workspace_id=:workspace AND p.owner_id=:actor
                  AND NOT EXISTS (
                    SELECT 1
                    FROM research_tasks t
                    JOIN research_runs r
                      ON r.workspace_id=t.workspace_id
                     AND r.task_id=t.id
                     AND r.id=t.current_run_id
                    WHERE t.workspace_id=p.workspace_id
                      AND t.owner_id=p.owner_id
                      AND r.input_snapshot#>>'{preparation,draft_id}'=p.id::text
                  )
                ORDER BY p.created_at DESC,p.id DESC
                LIMIT 12
                """),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
            .mappings()
            .all()
        )
        summaries = []
        for row in rows:
            snapshot = dict(row["snapshot_json"])
            _view(row, snapshot)
            role = snapshot.get("role")
            if not isinstance(role, dict) or role.get("id") != str(row["role_id"]):
                raise PreparationPlanError("preparation_snapshot_corrupt")
            title = role.get("title")
            if not isinstance(title, str) or not title.strip() or len(title) > 120:
                raise PreparationPlanError("preparation_snapshot_corrupt")
            summaries.append(
                PreparationDraftSummary(
                    id=row["id"],
                    role_id=row["role_id"],
                    role_title=title,
                    role_company=role.get("company"),
                    created_at=row["created_at"].isoformat(),
                ).model_dump()
            )
        return summaries


def _followup_questions(session, identity, request: CreatePreparationPlan) -> dict[int, str]:
    report = session.scalar(
        text("""
        SELECT rep.body_json FROM research_reports rep
        JOIN research_tasks task ON task.workspace_id=rep.workspace_id AND task.id=rep.task_id
        JOIN research_runs run ON run.workspace_id=rep.workspace_id AND run.id=rep.run_id
        WHERE rep.workspace_id=:workspace AND task.owner_id=:actor AND rep.task_id=:task
          AND run.input_snapshot#>>'{preparation,role_id}'=:role
          AND run.input_snapshot#>>'{preparation,role_revision}'=:revision
        ORDER BY rep.revision DESC LIMIT 1
        """),
        {
            "workspace": identity.workspace_id,
            "actor": identity.actor_id,
            "task": request.followup_task_id,
            "role": str(request.role_id),
            "revision": str(request.role_revision),
        },
    )
    questions = {}
    if report and report.get("adapter") == "deepseek-strict-preparation-report-v5":
        sections = report.get("preparation", {}).get("sections", [])
        for item in sections[0]["items"] if sections else []:
            if item.get("answer_status") == "has_experience":
                prompt = next(
                    (prompt for action in item["actions"] if (prompt := followup_prompt(action))),
                    None,
                )
                if prompt:
                    questions[item["requirement_line"]] = prompt
    if any(answer.line not in questions for answer in request.followup_answers):
        raise PreparationPlanError("preparation_context_stale")
    return questions


def create_preparation_plan(
    engine, identity: WorkspaceContext, request: CreatePreparationPlan
) -> dict:
    try:
        request = CreatePreparationPlan.validate_request(request.model_dump())
    except ValueError as exc:
        raise PreparationPlanError("preparation_plan_invalid") from exc

    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        existing = (
            session.execute(
                text("""
                SELECT id,created_at,snapshot_json,snapshot_sha256
                FROM interview_preparation_plans
                WHERE workspace_id=:workspace AND owner_id=:actor AND request_id=:request
                """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "request": request.request_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            snapshot = dict(existing["snapshot_json"])
            if (
                snapshot["role"]["id"] != str(request.role_id)
                or snapshot["role"]["revision"] != request.role_revision
                or snapshot["role"]["sha256"] != request.role_sha256
                or snapshot["profile"]["revision"] != request.profile_revision
                or snapshot["profile"]["sha256"] != request.profile_sha256
                or snapshot.get("decisions_sha256") != request.decisions_sha256
                or snapshot["deliverables"] != request.deliverables
                or snapshot["time_budget_seconds"] != request.time_budget_seconds
                or preparation_memory_references(snapshot)
                != (
                    []
                    if snapshot.get("privacy", {}).get("use_personal_background", True) is False
                    else request.memory_references
                )
                or snapshot.get("followup_task_id")
                != (str(request.followup_task_id) if request.followup_task_id else None)
                or snapshot.get("followup_answers", [])
                != [answer.model_dump() for answer in request.followup_answers]
                or snapshot.get("focus") != request.focus
                or snapshot.get("interview_date")
                != (request.interview_date.isoformat() if request.interview_date else None)
            ):
                raise PreparationPlanError("preparation_request_id_conflict")
            return _view(existing, snapshot)

        role = (
            session.execute(
                text("""
                SELECT role_id AS id,revision,title,company,description,content_sha256,archived
                FROM role_versions WHERE workspace_id=:workspace AND owner_id=:actor AND role_id=:role
                ORDER BY revision DESC LIMIT 1
                """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "role": request.role_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if role is None or role["archived"]:
            raise PreparationPlanError("role_not_found")
        profile = (
            session.execute(
                text("""
                SELECT id,revision,content_json AS content,content_sha256
                FROM profile_versions WHERE workspace_id=:workspace AND owner_id=:actor
                ORDER BY revision DESC LIMIT 1
                """),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
            .mappings()
            .one_or_none()
        )
        if profile is None:
            raise PreparationPlanError("profile_not_found")
        if (
            role["revision"] != request.role_revision
            or role["content_sha256"] != request.role_sha256
            or profile["revision"] != request.profile_revision
            or profile["content_sha256"] != request.profile_sha256
        ):
            raise PreparationPlanError("preparation_context_stale")

        comparison = compare_role_to_profile(dict(profile), dict(role), include_details=True)
        overlay = decision_overlay(session, identity, comparison)
        require_current_decisions(request.decisions_sha256, overlay)
        privacy = preparation_context_privacy(session, identity)
        snapshot = _snapshot(
            role,
            profile,
            request.deliverables,
            request.time_budget_seconds,
            comparison=comparison,
            decisions=overlay if request.decisions_sha256 is not None else None,
            focus=request.focus,
            interview_date=request.interview_date,
            privacy=privacy,
        )
        if request.followup_task_id is not None:
            questions = _followup_questions(session, identity, request)
            snapshot["followup_task_id"] = str(request.followup_task_id)
            snapshot["followup_answers"] = [
                answer.model_dump() for answer in request.followup_answers
            ]
            snapshot["followup_questions"] = [
                {"line": answer.line, "prompt": questions[answer.line]}
                for answer in request.followup_answers
            ]
            answered = {answer.line for answer in request.followup_answers}
            for item in snapshot["preparation_focus"]:
                if item["line"] in answered:
                    item["self_report_status"] = "has_experience"
                    item["skip_background_question"] = True
        if request.memory_references and privacy["use_personal_background"]:
            copies = select_fact_copies(session, identity, request.memory_references, lock=True)
            snapshot["memory_selection"] = [
                {**reference.model_dump(mode="json"), **copy}
                for reference, copy in zip(request.memory_references, copies, strict=True)
            ]
        row = {
            "id": uuid4(),
            "workspace_id": identity.workspace_id,
            "owner_id": identity.actor_id,
            "request_id": request.request_id,
            "role_id": request.role_id,
            "role_revision": request.role_revision,
            "role_sha256": request.role_sha256,
            "profile_version_id": profile["id"],
            "profile_revision": request.profile_revision,
            "profile_sha256": request.profile_sha256,
            "deliverables_json": json.dumps(request.deliverables),
            "time_budget_seconds": request.time_budget_seconds,
            "snapshot_json": json.dumps(snapshot, ensure_ascii=False),
            "snapshot_sha256": _digest(snapshot),
        }
        try:
            saved = (
                session.execute(
                    text("""
                INSERT INTO interview_preparation_plans(
                    id,workspace_id,owner_id,request_id,role_id,role_revision,role_sha256,
                    profile_version_id,profile_revision,profile_sha256,deliverables_json,
                    time_budget_seconds,snapshot_json,snapshot_sha256)
                VALUES (:id,:workspace_id,:owner_id,:request_id,:role_id,:role_revision,:role_sha256,
                    :profile_version_id,:profile_revision,:profile_sha256,CAST(:deliverables_json AS jsonb),
                    :time_budget_seconds,CAST(:snapshot_json AS jsonb),:snapshot_sha256)
                RETURNING id,created_at,snapshot_json,snapshot_sha256
                """),
                    row,
                )
                .mappings()
                .one()
            )
        except IntegrityError as exc:
            raise PreparationPlanError("preparation_plan_conflict") from exc
        return _view(saved, snapshot)

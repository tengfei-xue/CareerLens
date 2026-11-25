"""Version-bound interview preparation drafts; generation is deterministic and local."""

from __future__ import annotations

import hashlib
import json
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from cr_core.memory.service import FactReference, select_fact_copies
from cr_core.preparation import compare_role_to_profile
from cr_core.requirement_decisions import decision_overlay
from cr_core.tenancy import WorkspaceContext, workspace_session


class PreparationPlanError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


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
    time_budget_seconds: StrictInt = Field(ge=600, le=1200)
    memory_references: list[FactReference] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def validate_choices(self):
        if self.time_budget_seconds not in (600, 1200):
            raise ValueError("unsupported preparation time budget")
        if len(self.deliverables) != len(set(self.deliverables)):
            raise ValueError("duplicate deliverables")
        if len({ref.id for ref in self.memory_references}) != len(self.memory_references):
            raise ValueError("duplicate memory references")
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
) -> dict:
    focus = [
        {
            "line": item["line"],
            "role_requirement": item["text"],
            "status": item["status"],
            "related_background": [
                {"id": entry["id"], "title": entry["title"]} for entry in item["profile_entries"]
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
        "preparation_focus": focus,
        "deliverables": deliverables,
        "time_budget_seconds": time_budget_seconds,
        "generation": {
            "kind": "deterministic_saved_text_comparison",
            "external_processing": False,
            "interpretation": comparison["interpretation"],
        },
    }

    if decisions is not None:
        snapshot["schema_version"] = "interview-preparation-plan-v2"
        snapshot["decisions_sha256"] = decisions["sha256"]
        for item, decision in zip(focus, decisions["items"], strict=True):
            if decision["is_current"]:
                item["self_report_status"] = decision["status"]
                if decision["status"] in {"has_experience", "no_experience"}:
                    item["skip_background_question"] = True
    return snapshot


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
    role_title: str = Field(min_length=1, max_length=120)
    created_at: str


def list_preparation_drafts(engine, identity: WorkspaceContext) -> list[dict]:
    """List recent unconverted drafts without exposing their saved profile snapshot."""
    with workspace_session(engine, identity, read_only=True) as session:
        rows = (
            session.execute(
                text("""
                SELECT p.id,p.created_at,p.snapshot_json,p.snapshot_sha256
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
            title = role.get("title") if isinstance(role, dict) else None
            if not isinstance(title, str) or not title.strip() or len(title) > 120:
                raise PreparationPlanError("preparation_snapshot_corrupt")
            summaries.append(
                PreparationDraftSummary(
                    id=row["id"],
                    role_title=title,
                    created_at=row["created_at"].isoformat(),
                ).model_dump()
            )
        return summaries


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
                or preparation_memory_references(snapshot) != request.memory_references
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
        snapshot = _snapshot(
            role,
            profile,
            request.deliverables,
            request.time_budget_seconds,
            comparison=comparison,
            decisions=overlay if request.decisions_sha256 is not None else None,
        )
        if request.memory_references:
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

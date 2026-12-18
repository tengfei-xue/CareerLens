"""Version-bound, explicitly self-reported decisions about role requirements."""

from __future__ import annotations

import hashlib
import json
from typing import Literal
from uuid import UUID, uuid4

from pydantic import ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import Engine, text

from cr_core.sources.snapshot import Contract
from cr_core.tenancy import WorkspaceContext, workspace_session


class RequirementDecision(Contract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    status: Literal["has_experience", "no_experience", "unsure"] | None
    detail: str = Field(default="", max_length=4000)

    @field_validator("detail")
    @classmethod
    def trim_detail(cls, value: str) -> str:
        if any(char == "\x00" or 0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise ValueError("decision_detail_invalid")
        return value.strip()

    @model_validator(mode="after")
    def require_real_description(self):
        if self.status == "has_experience" and not self.detail:
            raise ValueError("experience_description_required")
        if self.status is None and self.detail:
            raise ValueError("cleared_decision_must_not_include_detail")
        return self


class SaveRequirementDecision(RequirementDecision):
    request_id: UUID = Field(strict=False)
    expected_revision: StrictInt = Field(ge=0, lt=100000)
    role_revision: StrictInt = Field(ge=1, le=100000)
    role_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    profile_revision: StrictInt = Field(ge=1, le=100000)
    profile_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    requirement_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class RequirementDecisionError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def requirement_sha256(context: dict, requirement: dict) -> str:
    """Bind a decision to exact role/profile revisions and requirement wording."""
    value = {
        "schema_version": "role-requirement-decision-binding-v1",
        "role_id": str(context["role_id"]),
        "role_revision": context["role_revision"],
        "role_sha256": context["role_sha256"],
        "profile_revision": context["profile_revision"],
        "profile_sha256": context["profile_sha256"],
        "line": requirement["line"],
        "source_line": requirement["source_line"],
        "text": requirement["text"],
        "priority": requirement["priority"],
    }
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def current_decision(row: dict | None, context: dict, requirement: dict) -> dict | None:
    """Return the stored self-report only when all version bindings still match."""
    if row is None:
        return None
    bindings = (
        "role_revision",
        "role_sha256",
        "profile_revision",
        "profile_sha256",
    )
    if any(row[key] != context[key] for key in bindings):
        return None
    if row["requirement_sha256"] != requirement_sha256(context, requirement):
        return None
    if row["status"] == "cleared":
        return None
    decision = RequirementDecision.model_validate(
        {"status": row["status"], "detail": row["detail"]}
    )
    return {
        "status": decision.status,
        "detail": decision.detail,
        "origin": "user_self_report",
        "revision": row["revision"],
    }


def decision_overlay(session, identity: WorkspaceContext, context: dict) -> dict:
    """Build a current-version overlay without changing the immutable comparison."""
    rows = (
        session.execute(
            text("""SELECT DISTINCT ON (requirement_line) requirement_line,revision,
            role_revision,role_sha256,profile_revision,profile_sha256,
            requirement_sha256,status,detail
            FROM role_requirement_decisions
            WHERE workspace_id=:w AND owner_id=:a AND role_id=:role
            ORDER BY requirement_line,revision DESC"""),
            {
                "w": identity.workspace_id,
                "a": identity.actor_id,
                "role": UUID(context["role_id"]),
            },
        )
        .mappings()
        .all()
    )
    by_line = {row["requirement_line"]: row for row in rows}
    decisions = []
    for item in context["requirements"]:
        row = by_line.get(item["line"])
        decision = current_decision(row, context, item)
        decisions.append(
            {
                "requirement_line": item["line"],
                "requirement_sha256": requirement_sha256(context, item),
                "revision": row["revision"] if row is not None else 0,
                "is_current": decision is not None,
                "status": decision["status"] if decision is not None else None,
                "detail": decision["detail"] if decision is not None else None,
                "origin": decision["origin"] if decision is not None else None,
            }
        )
    encoded = json.dumps(
        decisions, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return {"items": decisions, "sha256": hashlib.sha256(encoded).hexdigest()}


def _request_sha256(request: SaveRequirementDecision) -> str:
    value = request.model_dump(mode="json", exclude={"request_id", "expected_revision"})
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def save_requirement_decision(
    engine: Engine,
    identity: WorkspaceContext,
    role_id: UUID,
    line: int,
    request: SaveRequirementDecision,
) -> dict:
    """Save one self-report under the current role/profile/requirement revisions."""
    from cr_core.preparation import compare_role_to_profile, load_current_role_profile

    request_sha256 = _request_sha256(request)
    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        replay = (
            session.execute(
                text("""SELECT role_id,requirement_line,revision,request_id,request_sha256,
                role_revision,role_sha256,
                profile_revision,profile_sha256,requirement_sha256,status,detail,created_at
                FROM role_requirement_decisions
                WHERE workspace_id=:w AND owner_id=:a AND request_id=:request_id"""),
                {
                    "w": identity.workspace_id,
                    "a": identity.actor_id,
                    "request_id": request.request_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if replay is not None:
            if (
                replay["request_sha256"] != request_sha256
                or replay["revision"] != request.expected_revision + 1
                or replay["requirement_line"] != line
                or replay["role_id"] != role_id
            ):
                raise RequirementDecisionError("requirement_decision_request_conflict")
            return _decision_receipt(replay, role_id, line)
        saved = (
            session.execute(
                text("""SELECT revision FROM role_requirement_decisions
                WHERE workspace_id=:w AND owner_id=:a AND role_id=:role AND requirement_line=:line
                ORDER BY revision DESC LIMIT 1"""),
                {"w": identity.workspace_id, "a": identity.actor_id, "role": role_id, "line": line},
            )
            .mappings()
            .one_or_none()
        )
        current_revision = saved["revision"] if saved is not None else 0
        if request.expected_revision != current_revision:
            raise RequirementDecisionError("requirement_decision_revision_conflict")

        role, profile = load_current_role_profile(session, identity, role_id)
        context = compare_role_to_profile(profile, role, include_details=True)
        requirement = next((item for item in context["requirements"] if item["line"] == line), None)
        if requirement is None:
            raise RequirementDecisionError("requirement_not_found")
        if (
            context["role_revision"] != request.role_revision
            or context["role_sha256"] != request.role_sha256
            or context["profile_revision"] != request.profile_revision
            or context["profile_sha256"] != request.profile_sha256
            or requirement_sha256(context, requirement) != request.requirement_sha256
        ):
            raise RequirementDecisionError("requirement_decision_context_stale")

        values = {
            "id": uuid4(),
            "w": identity.workspace_id,
            "a": identity.actor_id,
            "role": role_id,
            "line": line,
            "revision": current_revision + 1,
            "request_id": request.request_id,
            "request_sha256": request_sha256,
            "role_revision": request.role_revision,
            "role_sha256": request.role_sha256,
            "profile_version_id": profile["id"],
            "profile_revision": request.profile_revision,
            "profile_sha256": request.profile_sha256,
            "requirement_sha256": request.requirement_sha256,
            "status": request.status or "cleared",
            "detail": request.detail if request.status is not None else "",
        }
        result = (
            session.execute(
                text("""INSERT INTO role_requirement_decisions
                (id,workspace_id,owner_id,role_id,requirement_line,revision,request_id,
                 request_sha256,role_revision,role_sha256,profile_version_id,
                 profile_revision,profile_sha256,requirement_sha256,status,detail)
                VALUES(:id,:w,:a,:role,:line,:revision,:request_id,:request_sha256,
                 :role_revision,:role_sha256,:profile_version_id,:profile_revision,
                 :profile_sha256,:requirement_sha256,:status,:detail)
                RETURNING revision,request_id,request_sha256,role_revision,role_sha256,
                 profile_revision,profile_sha256,requirement_sha256,status,detail,created_at"""),
                values,
            )
            .mappings()
            .one()
        )
        return _decision_receipt(result, role_id, line)


def _decision_receipt(row: dict, role_id: UUID, line: int) -> dict:
    return {
        "role_id": str(role_id),
        "requirement_line": line,
        "revision": row["revision"],
        "requirement_sha256": row["requirement_sha256"],
        "role_revision": row["role_revision"],
        "role_sha256": row["role_sha256"],
        "profile_revision": row["profile_revision"],
        "profile_sha256": row["profile_sha256"],
        "status": None if row["status"] == "cleared" else row["status"],
        "detail": row["detail"],
        "origin": "user_self_report",
        "created_at": row["created_at"].isoformat(),
    }

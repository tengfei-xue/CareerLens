"""Private application stages and interview history, independent of JD edits."""

import re
from datetime import date
from typing import Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import distinct_on

from cr_core.models import InterviewReview, RoleProgress, RoleVersion
from cr_core.preparation_schedule_service import active_manual_practice_ids, ensure_manual_practice
from cr_core.roles import RoleError, lock_role_writes
from cr_core.tenancy import WorkspaceContext, workspace_session


class ProgressInput(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True, str_strip_whitespace=True
    )


class StageChange(ProgressInput):
    role_id: UUID = Field(strict=False)
    stage: Literal["watching", "preparing", "applied"]
    expected_revision: int = Field(ge=0)


class BoardChanges(ProgressInput):
    items: list[StageChange] = Field(min_length=1, max_length=500)

    @field_validator("items")
    @classmethod
    def unique_roles(cls, items):
        if len({item.role_id for item in items}) != len(items):
            raise ValueError("Duplicate role")
        return items


class SaveReview(ProgressInput):
    expected_revision: int = Field(ge=0)
    interview_date: date
    round_name: str = Field(min_length=1, max_length=60)
    outcome: Literal["pending", "passed", "rejected", "offer"]
    rejection_reason: (
        Literal["technical", "experience", "communication", "role_fit", "hiring_change", "other"]
        | None
    ) = None
    notes: str = Field(default="", max_length=4000)
    next_practice: str = Field(default="", max_length=240)

    @model_validator(mode="after")
    def validate_reason(self):
        if self.rejection_reason is not None and self.outcome != "rejected":
            raise ValueError("Only rejected rounds have a rejection reason")
        return self

    @field_validator("interview_date", mode="before")
    @classmethod
    def calendar_date(cls, value):
        if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return date.fromisoformat(value)
        return value

    @field_validator("round_name", "notes", "next_practice")
    @classmethod
    def storable(cls, value: str):
        if any(char == "\x00" or 0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise ValueError("Unsupported character")
        return value


def _active_versions(session, identity, role_ids: set[UUID]) -> dict[UUID, int]:
    rows = session.execute(
        select(RoleVersion.role_id, RoleVersion.revision, RoleVersion.archived)
        .where(
            RoleVersion.workspace_id == identity.workspace_id,
            RoleVersion.owner_id == identity.actor_id,
            RoleVersion.role_id.in_(role_ids),
        )
        .ext(distinct_on(RoleVersion.role_id))
        .order_by(RoleVersion.role_id, RoleVersion.revision.desc())
    )
    versions = {row.role_id: row.revision for row in rows if not row.archived}
    if versions.keys() != role_ids:
        raise RoleError("active_role_not_found")
    return versions


def _board(identity):
    return select(RoleProgress).where(
        RoleProgress.workspace_id == identity.workspace_id,
        RoleProgress.owner_id == identity.actor_id,
    )


def _stage(row):
    return {"role_id": row.role_id, "stage": row.stage, "revision": row.revision}


def get_board(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        return {
            "items": [
                _stage(row)
                for row in session.scalars(_board(identity).order_by(RoleProgress.role_id))
            ]
        }


def save_board(engine: Engine, identity: WorkspaceContext, changes: BoardChanges) -> dict:
    with workspace_session(engine, identity) as session:
        lock_role_writes(session, identity)
        role_ids = {change.role_id for change in changes.items}
        versions = _active_versions(session, identity, role_ids)
        current = {
            row.role_id: row
            for row in session.scalars(_board(identity).where(RoleProgress.role_id.in_(role_ids)))
        }
        saved = []
        for change in changes.items:
            row = current.get(change.role_id)
            if row and row.stage == change.stage:
                saved.append(_stage(row))
                continue
            if (row.revision if row else 0) != change.expected_revision:
                raise RoleError("progress_conflict")
            if row is None:
                row = RoleProgress(
                    workspace_id=identity.workspace_id,
                    owner_id=identity.actor_id,
                    role_id=change.role_id,
                    revision=0,
                )
                session.add(row)
            row.stage = change.stage
            row.revision += 1
            row.role_revision = versions[change.role_id]
            row.updated_at = func.now()
            saved.append(_stage(row))
        return {"items": saved}


def _review(row):
    return {
        "id": row.id,
        "revision": row.revision,
        "interview_date": row.interview_date,
        "round_name": row.round_name,
        "outcome": row.outcome,
        "rejection_reason": row.rejection_reason,
        "notes": row.notes,
        "next_practice": row.next_practice,
    }


def review_practice_id(review_id: UUID, role_id: UUID, title: str) -> UUID:
    # Editing notes keeps the existing exercise. Changing the suggestion creates a new one.
    return uuid5(review_id, f"{role_id}:{title}")


def list_reviews(
    engine: Engine, identity: WorkspaceContext, role_id: UUID, offset: int = 0
) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        _active_versions(session, identity, {role_id})
        rows = session.scalars(
            select(InterviewReview)
            .where(
                InterviewReview.workspace_id == identity.workspace_id,
                InterviewReview.owner_id == identity.actor_id,
                InterviewReview.role_id == role_id,
            )
            .order_by(InterviewReview.interview_date.desc(), InterviewReview.id.desc())
            .offset(offset)
            .limit(21)
        ).all()
        page = rows[:20]
        active = (
            active_manual_practice_ids(session, identity, role_id)
            if any(row.next_practice for row in page)
            else set()
        )
        return {
            "items": [
                {
                    **_review(row),
                    "practice_added": str(
                        review_practice_id(row.id, row.role_id, row.next_practice)
                    )
                    in active,
                }
                for row in page
            ],
            "has_more": len(rows) > 20,
        }


def save_review(
    engine: Engine, identity: WorkspaceContext, role_id: UUID, review_id: UUID, payload: SaveReview
) -> dict:
    with workspace_session(engine, identity) as session:
        lock_role_writes(session, identity)
        version = _active_versions(session, identity, {role_id})[role_id]
        row = session.get(InterviewReview, (identity.workspace_id, identity.actor_id, review_id))
        content = payload.model_dump(exclude={"expected_revision"})
        if row is None:
            if payload.expected_revision:
                raise RoleError("review_not_found")
            row = InterviewReview(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                id=review_id,
                role_id=role_id,
                role_revision=version,
                revision=1,
                **content,
            )
            session.add(row)
        else:
            if row.role_id != role_id:
                raise RoleError("review_conflict")
            if all(getattr(row, key) == value for key, value in content.items()):
                return _review(row)
            if row.revision != payload.expected_revision:
                raise RoleError("review_conflict")
            for key, value in content.items():
                setattr(row, key, value)
            row.revision += 1
            row.updated_at = func.now()
        return _review(row)


def _current_review(session, identity, role_id, review_id, expected_revision):
    lock_role_writes(session, identity)
    _active_versions(session, identity, {role_id})
    row = session.get(InterviewReview, (identity.workspace_id, identity.actor_id, review_id))
    if row is None or row.role_id != role_id:
        raise RoleError("review_not_found")
    if row.revision != expected_revision:
        raise RoleError("review_conflict")
    return row


def delete_review(
    engine: Engine,
    identity: WorkspaceContext,
    role_id: UUID,
    review_id: UUID,
    expected_revision: int,
) -> None:
    with workspace_session(engine, identity) as session:
        session.delete(_current_review(session, identity, role_id, review_id, expected_revision))


def practice_from_review(
    engine: Engine,
    identity: WorkspaceContext,
    role_id: UUID,
    review_id: UUID,
    expected_revision: int,
) -> dict:
    with workspace_session(engine, identity) as session:
        row = _current_review(session, identity, role_id, review_id, expected_revision)
        if not row.next_practice:
            raise RoleError("review_practice_empty")
        item_id = review_practice_id(row.id, row.role_id, row.next_practice)
        ensure_manual_practice(session, identity, item_id, role_id, row.next_practice)
        return {"item_id": item_id}

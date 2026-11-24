"""Owner-scoped defaults; preferences never authorize processing or alter running tasks."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from sqlalchemy import Engine, func, select, text

from cr_core.models import UserPreference
from cr_core.tenancy import WorkspaceContext, workspace_session

TimeZone = Literal[
    "Asia/Shanghai",
    "Asia/Hong_Kong",
    "Asia/Tokyo",
    "UTC",
    "America/Los_Angeles",
    "America/New_York",
    "Europe/London",
]


class PreferenceConflict(ValueError):
    pass


class SaveMemoryReuse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_revision: StrictInt = Field(ge=0, le=100001)
    enabled: bool


class TaskReminders(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    questions: bool
    results: bool
    interrupted: bool


class SavePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_revision: StrictInt = Field(ge=0, le=100000)
    time_budget_seconds: StrictInt
    timezone: TimeZone
    reminders: TaskReminders | None = None

    @field_validator("time_budget_seconds")
    @classmethod
    def supported_budget(cls, value: int) -> int:
        if value not in (600, 1200):
            raise ValueError("supported budgets are 600 and 1200 seconds")
        return value


def _view(row: UserPreference | None) -> dict:
    return {
        "revision": row.revision if row else 0,
        "time_budget_seconds": row.time_budget_seconds if row else 600,
        "timezone": row.timezone if row else "Asia/Shanghai",
        "reminders": _reminders(row),
        "updated_at": row.updated_at if row else None,
    }


def _reminders(row: UserPreference | None) -> dict[str, bool]:
    return {
        "questions": row.remind_questions if row else False,
        "results": row.remind_results if row else False,
        "interrupted": row.remind_interrupted if row else False,
    }


def get_preferences(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        return _view(session.get(UserPreference, (identity.workspace_id, identity.actor_id)))


def _locked_preferences(session, identity: WorkspaceContext):
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"preferences:{identity.workspace_id}:{identity.actor_id}"},
    )
    return session.scalar(
        select(UserPreference)
        .where(
            UserPreference.workspace_id == identity.workspace_id,
            UserPreference.owner_id == identity.actor_id,
        )
        .with_for_update()
    )


def _reuse_view(row: UserPreference | None) -> dict:
    return {
        "enabled": row.memory_reuse_enabled if row else False,
        "revision": row.revision if row else 0,
    }


def get_memory_reuse(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        return _reuse_view(session.get(UserPreference, (identity.workspace_id, identity.actor_id)))


def save_memory_reuse(engine: Engine, identity: WorkspaceContext, payload: SaveMemoryReuse) -> dict:
    with workspace_session(engine, identity) as session:
        row = _locked_preferences(session, identity)
        current = _reuse_view(row)
        revision = current["revision"]
        if payload.expected_revision != revision:
            if revision == payload.expected_revision + 1 and current["enabled"] == payload.enabled:
                return current
            raise PreferenceConflict("preferences_revision_conflict")
        if current["enabled"] == payload.enabled:
            return current
        if revision >= 100001:
            raise PreferenceConflict("preferences_revision_conflict")
        if row is None:
            row = UserPreference(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                revision=1,
                time_budget_seconds=600,
                timezone="Asia/Shanghai",
                memory_reuse_enabled=payload.enabled,
            )
            session.add(row)
        else:
            row.revision += 1
            row.memory_reuse_enabled = payload.enabled
            row.updated_at = func.now()
        session.flush()
        return _reuse_view(row)


def save_preferences(engine: Engine, identity: WorkspaceContext, payload: SavePreferences) -> dict:
    with workspace_session(engine, identity) as session:
        row = _locked_preferences(session, identity)
        revision = row.revision if row else 0
        reminders = payload.reminders.model_dump() if payload.reminders else _reminders(row)
        if payload.expected_revision != revision:
            # A lost response may be retried only against the immediately following version.
            if (
                row
                and revision == payload.expected_revision + 1
                and (
                    row.time_budget_seconds == payload.time_budget_seconds
                    and row.timezone == payload.timezone
                    and _reminders(row) == reminders
                )
            ):
                return _view(row)
            raise PreferenceConflict("preferences_revision_conflict")
        if row is None:
            row = UserPreference(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                revision=1,
                time_budget_seconds=payload.time_budget_seconds,
                timezone=payload.timezone,
            )
            session.add(row)
        else:
            row.revision += 1
            row.time_budget_seconds = payload.time_budget_seconds
            row.timezone = payload.timezone
            row.updated_at = func.now()
        row.remind_questions = reminders["questions"]
        row.remind_results = reminders["results"]
        row.remind_interrupted = reminders["interrupted"]
        session.flush()
        session.refresh(row)
        return _view(row)

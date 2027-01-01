"""Owner-scoped defaults; preferences never authorize processing or alter running tasks."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import Engine, func, select, text

from cr_core.models import LearningRefresh, UserPreference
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


class LearningUpdates(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    enabled: bool
    notify_new: bool

    @model_validator(mode="after")
    def require_enabled(self):
        if self.notify_new and not self.enabled:
            raise ValueError("New resource reminders require automatic discovery")
        return self


class SavePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_revision: StrictInt = Field(ge=0, le=100000)
    time_budget_seconds: StrictInt | None = None
    timezone: TimeZone | None = None
    reminders: TaskReminders | None = None
    learning_updates: LearningUpdates | None = None
    feedback_tone: Literal["direct", "strict", "warm"] | None = None
    daily_minutes: Literal[15, 30, 45, 60] | None = None
    preferred_days: list[StrictInt] | None = Field(default=None, min_length=1, max_length=7)
    global_note: str | None = Field(default=None, max_length=2000)
    notify_report_done: bool | None = None
    notify_overdue: bool | None = None
    use_personal_background: bool | None = None
    use_saved_sources: bool | None = None

    @field_validator("time_budget_seconds")
    @classmethod
    def supported_budget(cls, value: int | None) -> int | None:
        if value is not None and value not in (600, 1200, 1800):
            raise ValueError("supported budgets are 600, 1200 and 1800 seconds")
        return value

    @field_validator("preferred_days")
    @classmethod
    def valid_preferred_days(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        if any(day < 1 or day > 7 for day in value) or len(value) != len(set(value)):
            raise ValueError("preferred days must be unique ISO weekdays from 1 to 7")
        return sorted(value)

    @field_validator("global_note")
    @classmethod
    def normalize_global_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


def _view(row: UserPreference | None) -> dict:
    preparation = _preparation(row)
    privacy = _privacy(row)
    return {
        "revision": row.revision if row else 0,
        "time_budget_seconds": row.time_budget_seconds if row else 600,
        "timezone": row.timezone if row else "Asia/Shanghai",
        "reminders": _reminders(row),
        "learning_updates": _learning_updates(row),
        "preparation": preparation,
        "privacy": privacy,
        **preparation,
        **privacy,
        "updated_at": row.updated_at if row else None,
    }


def _report_notifications(row: UserPreference | None) -> bool:
    return bool(row and (row.notify_report_done or row.remind_results))


def _reminders(row: UserPreference | None) -> dict[str, bool]:
    return {
        "questions": row.remind_questions if row else False,
        "results": _report_notifications(row),
        "interrupted": row.remind_interrupted if row else False,
    }


def _learning_updates(row: UserPreference | None) -> dict[str, bool]:
    return {
        "enabled": row.learning_auto_enabled if row else False,
        "notify_new": row.learning_notify_new if row else False,
    }


def _preparation(row: UserPreference | None) -> dict:
    return {
        "feedback_tone": row.feedback_tone if row else "direct",
        "daily_minutes": row.daily_minutes if row else 30,
        "preferred_days": list(row.preferred_days) if row else [1, 2, 3, 4, 5],
        "global_note": (row.global_note or "") if row else "",
        "notify_report_done": _report_notifications(row),
        "notify_overdue": row.notify_overdue if row else False,
    }


def _privacy(row: UserPreference | None) -> dict[str, bool]:
    return {
        "use_personal_background": row.use_personal_background if row else True,
        "use_saved_sources": row.use_saved_sources if row else True,
    }


def schedule_preferences(session, identity: WorkspaceContext) -> dict:
    row = session.get(UserPreference, (identity.workspace_id, identity.actor_id))
    values = _preparation(row)
    return {
        "timezone": row.timezone if row else "Asia/Shanghai",
        "daily_minutes": values["daily_minutes"],
        "preferred_days": values["preferred_days"],
        "notify_overdue": values["notify_overdue"],
    }


def preparation_context_privacy(session, identity: WorkspaceContext) -> dict[str, bool]:
    row = session.get(UserPreference, (identity.workspace_id, identity.actor_id))
    return _privacy(row)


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
        time_budget_seconds = (
            payload.time_budget_seconds
            if payload.time_budget_seconds is not None
            else row.time_budget_seconds
            if row
            else 600
        )
        timezone = (
            payload.timezone
            if payload.timezone is not None
            else row.timezone
            if row
            else "Asia/Shanghai"
        )
        reminders = payload.reminders.model_dump() if payload.reminders else _reminders(row)
        current_learning = _learning_updates(row)
        learning = (
            payload.learning_updates.model_dump() if payload.learning_updates else current_learning
        )
        current_preparation = _preparation(row)
        preparation = {
            key: (
                getattr(payload, key)
                if getattr(payload, key) is not None
                else current_preparation[key]
            )
            for key in (
                "feedback_tone",
                "daily_minutes",
                "preferred_days",
                "notify_report_done",
                "notify_overdue",
            )
        }
        # Both clients control one preference. The settings panel submits the legacy
        # reminders object unchanged alongside the user's explicit new switch.
        if payload.notify_report_done is not None:
            reminders["results"] = payload.notify_report_done
        preparation["notify_report_done"] = reminders["results"]
        preparation["global_note"] = (
            payload.global_note
            if "global_note" in payload.model_fields_set
            else current_preparation["global_note"]
        )
        current_privacy = _privacy(row)
        privacy = {
            key: (
                getattr(payload, key) if getattr(payload, key) is not None else current_privacy[key]
            )
            for key in current_privacy
        }
        if payload.expected_revision != revision:
            # A lost response may be retried only against the immediately following version.
            if (
                row
                and revision == payload.expected_revision + 1
                and (
                    row.time_budget_seconds == time_budget_seconds
                    and row.timezone == timezone
                    and _reminders(row) == reminders
                    and current_learning == learning
                    and current_preparation == preparation
                    and current_privacy == privacy
                )
            ):
                return _view(row)
            raise PreferenceConflict("preferences_revision_conflict")
        if row is None:
            row = UserPreference(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                revision=1,
                time_budget_seconds=time_budget_seconds,
                timezone=timezone,
            )
            session.add(row)
        else:
            row.revision += 1
            row.time_budget_seconds = time_budget_seconds
            row.timezone = timezone
            row.updated_at = func.now()
        row.remind_questions = reminders["questions"]
        row.remind_results = reminders["results"]
        row.remind_interrupted = reminders["interrupted"]
        row.learning_auto_enabled = learning["enabled"]
        row.learning_notify_new = learning["notify_new"]
        row.feedback_tone = preparation["feedback_tone"]
        row.daily_minutes = preparation["daily_minutes"]
        row.preferred_days = preparation["preferred_days"]
        row.global_note = preparation["global_note"]
        row.notify_report_done = preparation["notify_report_done"]
        row.notify_overdue = preparation["notify_overdue"]
        row.use_personal_background = privacy["use_personal_background"]
        row.use_saved_sources = privacy["use_saved_sources"]
        if current_learning["enabled"] != learning["enabled"]:
            refresh = session.get(LearningRefresh, (identity.workspace_id, identity.actor_id))
            if refresh is not None:
                refresh.claim_id = None
                refresh.next_due_at = func.now()
                refresh.new_count = 0
        session.flush()
        session.refresh(row)
        return _view(row)

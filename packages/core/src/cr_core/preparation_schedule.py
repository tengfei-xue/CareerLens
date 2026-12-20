"""Pure, bounded schedule previews. Persisting or accepting a preview is separate."""

from collections.abc import Collection
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cr_core.preferences import TimeZone


class ScheduleContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    @field_validator("id", "task_id", "role_id", check_fields=False, mode="before")
    @classmethod
    def transport_uuid(cls, value):
        if isinstance(value, str):
            parsed = UUID(value)
            if str(parsed) != value.lower():
                raise ValueError("UUID must use canonical format")
            return parsed
        return value

    @field_validator(
        "start_date", "target_date", "scheduled_date", check_fields=False, mode="before"
    )
    @classmethod
    def transport_date(cls, value):
        if isinstance(value, str):
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                raise ValueError("date must use YYYY-MM-DD")
            return parsed
        return value


class Availability(ScheduleContract):
    timezone: TimeZone
    start_date: date
    target_date: date
    daily_minutes: int = Field(ge=15, le=480)
    weekly_minutes: int = Field(ge=15, le=3360)
    preferred_weekdays: list[int] = Field(min_length=1, max_length=7)

    @model_validator(mode="after")
    def valid_window(self):
        if not 0 <= (self.target_date - self.start_date).days <= 365:
            raise ValueError("schedule window must be between 1 and 366 days")
        if any(type(day) is not int or not 1 <= day <= 7 for day in self.preferred_weekdays) or len(
            set(self.preferred_weekdays)
        ) != len(self.preferred_weekdays):
            raise ValueError("preferred weekdays must be distinct ISO weekdays")
        return self


class ScheduleItem(ScheduleContract):
    id: UUID
    title: str = Field(min_length=1, max_length=240)
    estimated_minutes: int = Field(ge=15, le=480)
    priority: int = Field(ge=1, le=3)
    origin: Literal["manual", "report", "requirement"]
    status: Literal["suggested", "accepted", "completed", "skipped", "removed"]
    scheduled_date: date | None = None
    user_override: bool = False
    completed_at: datetime | None = None

    @property
    def protected(self) -> bool:
        # Closed actions are never reopened by planning.
        if self.status in {"completed", "skipped", "removed"}:
            return True
        # An item without a date has no placement to protect; scheduling it is
        # the point of asking for a plan.
        if self.scheduled_date is None:
            return False
        return self.origin == "manual" or self.user_override or self.status != "suggested"


class ScheduleChange(ScheduleContract):
    item_id: UUID
    previous_date: date | None
    proposed_date: date | None


class UnscheduledItem(ScheduleContract):
    item_id: UUID
    reason: Literal["exceeds_daily_budget", "insufficient_capacity"]


class CapacityConflict(ScheduleContract):
    day: date
    reason: Literal["outside_preferred_days", "daily_budget_exceeded", "weekly_budget_exceeded"]


class SchedulePreview(ScheduleContract):
    items: list[ScheduleItem]
    changes: list[ScheduleChange]
    unscheduled: list[UnscheduledItem]
    conflicts: list[CapacityConflict]
    focused_item_ids: list[UUID] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


def local_day(now: datetime, timezone: TimeZone) -> date:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("schedule clock must be timezone aware")
    # Validate callers that bypass the type annotation too.
    if timezone not in get_args(TimeZone):
        raise ValueError("unsupported schedule timezone")
    return now.astimezone(ZoneInfo(timezone)).date()


def preview_schedule(
    availability: Availability,
    items: list[ScheduleItem],
    *,
    today: date,
    focused_item_ids: Collection[UUID] | None = None,
) -> SchedulePreview:
    """First fit by priority and optional focus, then UUID, within both budgets.

    Only unaccepted report suggestions move. Missed suggestions keep their old
    date if no new slot fits. Completion always comes from the user.
    Oversized actions stay unscheduled rather than silently splitting their meaning.
    """
    if len(items) > 500 or len({item.id for item in items}) != len(items):
        raise ValueError("schedule requires at most 500 distinct items")
    first = max(today, availability.start_date)
    days = []
    current = first
    while current <= availability.target_date:
        days.append(current)
        current += timedelta(days=1)
    daily: dict[date, int] = {}
    weekly: dict[tuple[int, int], int] = {}

    def reserve(day: date, minutes: int):
        daily[day] = daily.get(day, 0) + minutes
        week = day.isocalendar()[:2]
        weekly[week] = weekly.get(week, 0) + minutes

    movable = []
    for item in items:
        if not item.protected:
            movable.append(item)
        elif item.status == "completed":
            completion_day = (
                local_day(item.completed_at, availability.timezone)
                if item.completed_at is not None
                else item.scheduled_date
            )
            if completion_day is not None:
                reserve(completion_day, item.estimated_minutes)
        elif (
            item.scheduled_date is not None
            and item.scheduled_date >= today
            and item.status not in {"skipped", "removed"}
        ):
            reserve(item.scheduled_date, item.estimated_minutes)
    conflicts = []
    for day in days:
        if not daily.get(day):
            continue
        reasons = []
        if day.isoweekday() not in availability.preferred_weekdays:
            reasons.append("outside_preferred_days")
        if daily[day] > availability.daily_minutes:
            reasons.append("daily_budget_exceeded")
        if weekly[day.isocalendar()[:2]] > availability.weekly_minutes:
            reasons.append("weekly_budget_exceeded")
        conflicts.extend(CapacityConflict(day=day, reason=reason) for reason in reasons)
    replacements = {}
    changes = []
    unscheduled = []
    focus_ids = frozenset(focused_item_ids or ())

    def order(item: ScheduleItem):
        is_focused = item.id in focus_ids and not item.protected
        return (item.priority, 0 if is_focused else 1, str(item.id))

    ordered_movable = sorted(movable, key=order)
    for item in ordered_movable:
        proposed = next(
            (
                day
                for day in days
                if day.isoweekday() in availability.preferred_weekdays
                and daily.get(day, 0) + item.estimated_minutes <= availability.daily_minutes
                and weekly.get(day.isocalendar()[:2], 0) + item.estimated_minutes
                <= availability.weekly_minutes
            ),
            None,
        )
        if proposed is not None:
            reserve(proposed, item.estimated_minutes)
        else:
            unscheduled.append(
                UnscheduledItem(
                    item_id=item.id,
                    reason="exceeds_daily_budget"
                    if item.estimated_minutes > availability.daily_minutes
                    else "insufficient_capacity",
                )
            )
            if item.scheduled_date is not None and item.scheduled_date < today:
                continue
        replacements[item.id] = item.model_copy(update={"scheduled_date": proposed})
        if proposed != item.scheduled_date:
            changes.append(
                ScheduleChange(
                    item_id=item.id, previous_date=item.scheduled_date, proposed_date=proposed
                )
            )
    return SchedulePreview(
        items=[replacements.get(item.id, item) for item in items],
        changes=changes,
        unscheduled=unscheduled,
        conflicts=conflicts,
        focused_item_ids=(
            [item.id for item in ordered_movable if item.id in focus_ids]
            if focused_item_ids is not None
            else None
        ),
    )

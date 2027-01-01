"""Scheduling previews preserve user decisions and expose insufficient capacity."""

import json
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import pytest
from cr_core.preparation_schedule import Availability, ScheduleItem, local_day, preview_schedule
from cr_core.preparation_schedule_items import (
    FocusReference,
    PracticeSuggestion,
    StoredItem,
    collapse_duplicate_focus_items,
    merge_practices,
)
from cr_core.preparation_schedule_service import RoleFocus
from pydantic import ValidationError

MONDAY = date(2026, 11, 16)


def availability(**changes):
    return Availability(
        **{
            "timezone": "Asia/Shanghai",
            "start_date": MONDAY,
            "target_date": MONDAY + timedelta(days=13),
            "daily_minutes": 60,
            "weekly_minutes": 120,
            "preferred_weekdays": [1, 3, 5],
            **changes,
        }
    )


def item(number, **changes):
    return ScheduleItem(
        **{
            "id": UUID(int=number),
            "title": f"练习 {number}",
            "estimated_minutes": 60,
            "priority": 2,
            "origin": "report",
            "status": "suggested",
            **changes,
        }
    )


def test_priority_daily_weekly_limits_and_explicit_overflow():
    items = [item(1), item(2, priority=1), item(3), item(4), item(5)]
    result = preview_schedule(availability(), items, today=MONDAY)
    dates = {row.id.int: row.scheduled_date for row in result.items}
    assert dates == {
        1: date(2026, 11, 18),
        2: MONDAY,
        3: date(2026, 11, 23),
        4: date(2026, 11, 25),
        5: None,
    }
    assert [(row.item_id.int, row.reason) for row in result.unscheduled] == [
        (5, "insufficient_capacity")
    ]
    assert len(result.changes) == 4
    assert all(row.scheduled_date is None for row in items)
    assert result == preview_schedule(availability(), list(items), today=MONDAY)


@pytest.mark.parametrize(
    "protected",
    [
        {"origin": "manual"},
        {"user_override": True},
        {"status": "accepted"},
        {"status": "completed"},
        {"status": "skipped"},
    ],
)
def test_protected_items_never_move_or_change_status(protected):
    protected_item = item(1, **{"scheduled_date": MONDAY, **protected})
    result = preview_schedule(availability(), [protected_item, item(2)], today=MONDAY)
    assert result.items[0] == protected_item
    assert all(change.item_id != protected_item.id for change in result.changes)
    assert result.items[1].status == "suggested"


def test_manual_items_without_a_date_are_placed_by_the_plan():
    undated = item(1, origin="manual", status="accepted", user_override=True)
    result = preview_schedule(availability(), [undated], today=MONDAY)
    assert result.items[0].scheduled_date == MONDAY
    assert [(row.item_id.int, row.previous_date, row.proposed_date) for row in result.changes] == [
        (1, None, MONDAY)
    ]


def test_manual_items_keep_a_date_the_user_set():
    placed = item(
        1,
        origin="manual",
        status="accepted",
        user_override=True,
        scheduled_date=MONDAY + timedelta(days=2),
    )
    result = preview_schedule(availability(), [placed], today=MONDAY)
    assert result.items[0].scheduled_date == MONDAY + timedelta(days=2)
    assert result.changes == []


def test_role_focus_orders_only_unprotected_matching_suggestions():
    accepted = item(
        1,
        status="accepted",
        scheduled_date=MONDAY + timedelta(days=1),
        priority=1,
    )
    priority_first = item(2, priority=1)
    focused = item(3, priority=2)
    regular = item(4, priority=2)

    result = preview_schedule(
        availability(weekly_minutes=300),
        [accepted, priority_first, focused, regular],
        today=MONDAY,
        focused_item_ids={accepted.id, focused.id},
    )

    assert result.items[0] == accepted
    assert result.items[1].scheduled_date == MONDAY
    assert result.items[2].scheduled_date == MONDAY + timedelta(days=2)
    assert result.items[3].scheduled_date == MONDAY + timedelta(days=4)
    assert result.focused_item_ids == [focused.id]


def test_duplicate_requirement_rows_collapse_only_untouched_suggestions():
    role_id = UUID(int=9)

    def stored(number, **changes):
        return StoredItem(
            **{
                "id": UUID(int=number),
                "title": "差距自查 · 熟悉 Kafka",
                "estimated_minutes": 30,
                "priority": 2,
                "origin": "report",
                "status": "suggested",
                "source_task_id": UUID(int=100 + number),
                "source_report_id": UUID(int=200 + number),
                "focus": {"role_id": role_id, "requirement_sha256": "c" * 64},
                **changes,
            }
        )

    kept, dropped = collapse_duplicate_focus_items(
        [stored(1, scheduled_date=MONDAY), stored(2, scheduled_date=MONDAY + timedelta(days=2))]
    )
    assert dropped == 1
    assert [row.status for row in kept] == ["suggested", "removed"]
    assert kept[0].id == UUID(int=1)

    kept, dropped = collapse_duplicate_focus_items(
        [
            stored(1),
            stored(2, status="completed", completed_at=datetime(2026, 11, 16, tzinfo=timezone.utc)),
        ]
    )
    assert dropped == 1 and kept[0].status == "removed" and kept[1].status == "completed"

    kept, dropped = collapse_duplicate_focus_items(
        [stored(1), stored(2), stored(3, status="skipped")]
    )
    assert dropped == 2
    assert [row.status for row in kept] == ["removed", "removed", "skipped"]


def test_role_focus_accepts_transport_uuid_strings_and_rejects_malformed_values():
    role_id = UUID(int=9)
    payload = {
        "role_id": str(role_id),
        "role_revision": 2,
        "role_sha256": "a" * 64,
        "profile_revision": 3,
        "profile_sha256": "b" * 64,
    }

    assert RoleFocus.model_validate_json(json.dumps(payload)).role_id == role_id
    with pytest.raises(ValidationError):
        RoleFocus.model_validate_json(json.dumps({**payload, "role_id": "not-a-uuid"}))


def test_focus_preview_distinguishes_no_matches_from_unchanged_response():
    schedule_items = [item(1), item(2, priority=2)]
    regular = preview_schedule(availability(weekly_minutes=300), schedule_items, today=MONDAY)
    no_matches = preview_schedule(
        availability(weekly_minutes=300),
        schedule_items,
        today=MONDAY,
        focused_item_ids=[],
    )

    assert "focused_item_ids" not in regular.model_dump(mode="json")
    assert no_matches.model_dump(mode="json")["focused_item_ids"] == []


def test_protected_capacity_conflicts_are_visible_without_overwriting():
    tuesday = MONDAY + timedelta(days=1)
    items = [item(1, origin="manual", scheduled_date=tuesday, estimated_minutes=90), item(2)]
    result = preview_schedule(availability(weekly_minutes=60), items, today=MONDAY)
    assert result.items[0] == items[0]
    assert result.items[1].scheduled_date == MONDAY + timedelta(days=7)
    assert {(row.day, row.reason) for row in result.conflicts} == {
        (tuesday, "outside_preferred_days"),
        (tuesday, "daily_budget_exceeded"),
        (tuesday, "weekly_budget_exceeded"),
    }


def test_completed_work_earlier_this_week_consumes_budget_skipped_work_does_not():
    wednesday = MONDAY + timedelta(days=2)
    items = [
        item(1, status="completed", scheduled_date=MONDAY),
        item(2, status="skipped", scheduled_date=MONDAY),
        item(3),
        item(4),
    ]
    result = preview_schedule(availability(), items, today=wednesday)
    assert result.items[2].scheduled_date == wednesday
    assert result.items[3].scheduled_date == MONDAY + timedelta(days=7)


@pytest.mark.parametrize("prior_slot", [None, date(2026, 11, 30)])
def test_completed_action_charges_completion_day_in_plan_timezone(prior_slot):
    sunday_utc = datetime(2026, 11, 15, 17, tzinfo=timezone.utc)
    completed = StoredItem(
        **item(1, status="completed", scheduled_date=prior_slot).model_dump(
            exclude={"completed_at"}
        ),
        completed_at=sunday_utc,
        source_task_id=UUID(int=3),
        source_report_id=UUID(int=4),
    )
    result = preview_schedule(availability(weekly_minutes=60), [completed, item(2)], today=MONDAY)
    assert result.items[0] == completed
    assert result.items[1].scheduled_date == date(2026, 11, 23)


@pytest.mark.parametrize("status", ["suggested", "accepted"])
def test_overdue_incomplete_work_without_a_slot_keeps_date_and_releases_budget(status):
    wednesday = MONDAY + timedelta(days=2)
    overdue = item(1, status=status, scheduled_date=MONDAY)
    result = preview_schedule(
        availability(weekly_minutes=60, target_date=wednesday),
        [overdue, item(2, priority=1)],
        today=wednesday,
    )
    assert result.items[0] == overdue
    assert result.items[1].scheduled_date == wednesday


def test_preview_reschedules_only_unaccepted_overdue_suggestions():
    wednesday = MONDAY + timedelta(days=2)
    missed = item(1, scheduled_date=MONDAY)
    accepted = item(2, scheduled_date=MONDAY, status="accepted")
    result = preview_schedule(availability(), [missed, accepted], today=wednesday)
    assert result.items[1] == accepted
    assert result.items[0].scheduled_date == wednesday
    assert result.changes[0].previous_date == MONDAY
    assert missed.scheduled_date == MONDAY


def test_oversized_action_not_silently_split_and_old_suggestion_can_be_unplaced():
    original = item(1, estimated_minutes=90, scheduled_date=MONDAY)
    result = preview_schedule(availability(), [original], today=MONDAY)
    assert result.items[0].scheduled_date is None
    assert result.unscheduled[0].reason == "exceeds_daily_budget"
    assert result.changes[0].previous_date == MONDAY
    assert result.changes[0].proposed_date is None


def test_expired_window_does_not_lose_items_and_empty_plan_is_valid():
    result = preview_schedule(availability(), [item(1)], today=date(2026, 12, 1))
    assert result.items == [item(1)] and len(result.unscheduled) == 1
    assert preview_schedule(availability(), [], today=MONDAY).items == []


def test_week_budget_resets_at_iso_year_boundary():
    thursday = date(2026, 12, 31)
    config = availability(
        start_date=thursday, target_date=date(2027, 1, 5), preferred_weekdays=[1, 4, 5]
    )
    result = preview_schedule(config, [item(1), item(2), item(3)], today=thursday)
    assert [row.scheduled_date for row in result.items] == [
        thursday,
        date(2027, 1, 1),
        date(2027, 1, 4),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"daily_minutes": True},
        {"weekly_minutes": "120"},
        {"daily_minutes": 600},
        {"weekly_minutes": 0},
        {"preferred_weekdays": []},
        {"preferred_weekdays": [1, 1]},
        {"preferred_weekdays": [True]},
        {"preferred_weekdays": [0]},
        {"preferred_weekdays": [8]},
        {"timezone": "arbitrary"},
        {"target_date": MONDAY - timedelta(days=1)},
        {"target_date": MONDAY + timedelta(days=366)},
        {"time_budget_seconds": 600},
    ],
)
def test_invalid_availability_rejected(change):
    with pytest.raises(ValidationError):
        availability(**change)


def test_duplicate_or_unbounded_items_rejected():
    with pytest.raises(ValueError):
        preview_schedule(availability(), [item(1), item(1)], today=MONDAY)
    with pytest.raises(ValueError):
        preview_schedule(availability(), [item(i + 1) for i in range(501)], today=MONDAY)


def test_today_uses_local_calendar_including_dst_and_requires_aware_clock():
    now = datetime(2026, 11, 16, 1, tzinfo=timezone.utc)
    assert local_day(now, "Asia/Shanghai") == MONDAY
    assert local_day(now, "America/Los_Angeles") == date(2026, 11, 15)
    for hour in (8, 9):
        assert local_day(
            datetime(2026, 11, 1, hour, 30, tzinfo=timezone.utc), "America/Los_Angeles"
        ) == date(2026, 11, 1)
    with pytest.raises(ValueError):
        local_day(datetime(2026, 11, 16), "UTC")
    with pytest.raises(ValueError):
        local_day(now, "arbitrary")


def test_renamed_practice_remains_bound_across_report_and_diagnostic_imports():
    focus = FocusReference(role_id=UUID(int=1), requirement_sha256="b" * 64)
    spec = PracticeSuggestion(
        item_id=UUID(int=2),
        focus=focus,
        kind="gap_report",
        requirement="Java",
        actions=[],
        origin="requirement",
    )
    edited = spec.new_item().model_copy(update={"title": "我的练习", "priority": 1})
    report = PracticeSuggestion(
        item_id=UUID(int=3),
        focus=focus,
        kind="gap_report",
        requirement="Java",
        actions=[],
        origin="report",
        task_id=UUID(int=4),
        report_id=UUID(int=5),
        legacy_key="gap_report:1",
    )
    removed = report.new_item().model_copy(update={"status": "removed"})
    result = merge_practices([removed, edited], [report])
    assert result.items == [removed, edited]
    assert result.item_id == edited.id
    assert result.restored == result.imported == 0
    assert merge_practices([], [report, spec, report]).imported == 1

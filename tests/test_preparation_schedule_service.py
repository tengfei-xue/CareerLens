"""Real optimistic schedule edits and date/version-bound preview acceptance."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from cr_core.models import PreparationSchedule
from cr_core.preparation import (
    compare_role_to_profile,
    focus_requirement_sha256s,
    requirement_sha256,
)
from cr_core.preparation_schedule_service import (
    AddManual,
    ApplyPreview,
    ChangeItem,
    FocusReference,
    PreviewRequest,
    RoleFocus,
    ScheduleError,
    StoredItem,
    add_manual_item,
    apply_plan_preview,
    change_schedule_item,
    get_schedule,
    preview_plan,
)
from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.roles import save_role
from cr_core.tenancy import workspace_session
from sqlalchemy import create_engine, text
from test_database import db as db
from test_preparation_schedule import availability
from test_roles import new_identity, role_request

NOW = datetime(2026, 11, 16, 10, tzinfo=timezone.utc)
pytestmark = pytest.mark.integration


def manual(revision=0, **changes):
    return AddManual(
        **{
            "expected_revision": revision,
            "id": uuid4(),
            "title": "准备项目复盘",
            "estimated_minutes": 60,
            "priority": 2,
            **changes,
        }
    )


def test_manual_roundtrip_completion_skip_reopen_and_owner_isolation(db):
    owner, other = new_identity(db), new_identity(db)
    assert get_schedule(db.app, owner)["revision"] == 0
    with workspace_session(db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM preparation_schedules")) == 0
    payload = manual()
    saved = add_manual_item(db.app, owner, payload)
    assert saved["revision"] == 1
    assert saved["items"][0]["status"] == "accepted"
    assert saved["items"][0]["origin"] == "manual"
    assert get_schedule(db.app, owner)["items"] == saved["items"]
    for identity in (other, db.b.context):
        assert get_schedule(db.app, identity)["items"] == []
        with pytest.raises(ScheduleError, match="not_found"):
            change_schedule_item(
                db.app, identity, payload.id, ChangeItem(expected_revision=0, action="complete")
            )
    completed = change_schedule_item(
        db.app,
        owner,
        payload.id,
        ChangeItem(expected_revision=1, action="complete", completion_note="已复盘并整理问题"),
        now=NOW,
    )
    assert completed["items"][0]["completed_at"] == NOW.isoformat().replace("+00:00", "Z")
    assert completed["items"][0]["completion_note"] == "已复盘并整理问题"
    with pytest.raises(ScheduleError, match="invalid_transition"):
        change_schedule_item(
            db.app, owner, payload.id, ChangeItem(expected_revision=2, action="accept")
        )
    reopened = change_schedule_item(
        db.app, owner, payload.id, ChangeItem(expected_revision=2, action="reopen")
    )
    assert reopened["items"][0]["completed_at"] is None
    skipped = change_schedule_item(
        db.app, owner, payload.id, ChangeItem(expected_revision=3, action="skip")
    )
    assert skipped["items"][0]["status"] == "skipped"
    with pytest.raises(ScheduleError, match="invalid_transition"):
        change_schedule_item(
            db.app, owner, payload.id, ChangeItem(expected_revision=4, action="skip")
        )
    deleted = change_schedule_item(
        db.app, owner, payload.id, ChangeItem(expected_revision=4, action="remove")
    )
    assert deleted["items"] == [] and deleted["revision"] == 5


def test_complete_again_updates_reflection_and_keeps_completion_time(db):
    owner = new_identity(db)
    payload = manual()
    add_manual_item(db.app, owner, payload)
    completed = change_schedule_item(
        db.app,
        owner,
        payload.id,
        ChangeItem(expected_revision=1, action="complete", completion_note="第一次复盘"),
        now=NOW,
    )
    assert completed["items"][0]["completion_note"] == "第一次复盘"
    later = NOW + timedelta(hours=3)
    updated = change_schedule_item(
        db.app,
        owner,
        payload.id,
        ChangeItem(expected_revision=2, action="complete", completion_note="修正后的复盘"),
        now=later,
    )
    assert updated["items"][0]["completion_note"] == "修正后的复盘"
    assert updated["items"][0]["completed_at"] == NOW.isoformat().replace("+00:00", "Z")
    cleared = change_schedule_item(
        db.app,
        owner,
        payload.id,
        ChangeItem(expected_revision=3, action="complete", completion_note=""),
        now=later,
    )
    assert cleared["items"][0]["completion_note"] == ""
    assert cleared["items"][0]["status"] == "completed"
    assert cleared["items"][0]["completed_at"] == NOW.isoformat().replace("+00:00", "Z")
    with pytest.raises(ScheduleError, match="invalid_transition"):
        change_schedule_item(
            db.app, owner, payload.id, ChangeItem(expected_revision=4, action="accept")
        )


def test_preview_is_read_only_preserves_edits_and_rejects_stale_version_or_local_day(db):
    owner = new_identity(db)
    payload = manual(scheduled_date=availability().start_date)
    before = add_manual_item(db.app, owner, payload)
    request = PreviewRequest(expected_revision=1, availability=availability())
    preview = preview_plan(db.app, owner, request, now=NOW)
    assert preview["items"] == before["items"]
    assert get_schedule(db.app, owner)["revision"] == 1
    apply = ApplyPreview(**request.model_dump(), preview_digest=preview["preview_digest"])
    with pytest.raises(ScheduleError, match="preview_expired"):
        apply_plan_preview(db.app, owner, apply, now=NOW + timedelta(days=1))
    assert get_schedule(db.app, owner)["revision"] == 1
    saved = apply_plan_preview(db.app, owner, apply, now=NOW)
    assert saved["revision"] == 2 and saved["availability"] == availability().model_dump(
        mode="json"
    )
    assert saved["items"] == before["items"]
    with pytest.raises(ScheduleError, match="revision_conflict"):
        apply_plan_preview(db.app, owner, apply, now=NOW)
    pending = preview_plan(
        db.app, owner, PreviewRequest(expected_revision=2, availability=availability()), now=NOW
    )
    updated = change_schedule_item(
        db.app,
        owner,
        payload.id,
        ChangeItem(expected_revision=2, action="edit", title="手动改过的任务", scheduled_date=None),
    )
    assert updated["items"][0]["title"] == "手动改过的任务"
    assert updated["items"][0]["scheduled_date"] is None
    with pytest.raises(ScheduleError, match="revision_conflict"):
        apply_plan_preview(
            db.app,
            owner,
            ApplyPreview(
                expected_revision=2,
                availability=availability(),
                preview_digest=pending["preview_digest"],
            ),
            now=NOW,
        )


def test_priority_edit_replans_only_unaccepted_suggestions(db):
    owner = new_identity(db)
    config = availability()
    start = config.start_date
    later = start + timedelta(days=2)
    source_task, source_report = uuid4(), uuid4()
    items = [
        StoredItem(
            id=UUID(int=index),
            title=f"练习 {index}",
            estimated_minutes=30 if index == 3 else 60,
            priority=2,
            origin="report",
            status="accepted" if index == 3 else "suggested",
            scheduled_date=day,
            source_task_id=source_task,
            source_report_id=source_report,
        )
        for index, day in enumerate((start, later, later + timedelta(days=2)), 1)
    ]
    with workspace_session(db.app, owner) as session:
        session.add(
            PreparationSchedule(
                workspace_id=owner.workspace_id,
                owner_id=owner.actor_id,
                revision=1,
                availability_json=config.model_dump(mode="json"),
                items_json=[item.model_dump(mode="json") for item in items],
            )
        )
    saved = change_schedule_item(
        db.app, owner, items[1].id, ChangeItem(expected_revision=1, action="edit", priority=1)
    )
    assert saved["items"][1]["scheduled_date"] == later.isoformat()
    request = PreviewRequest(expected_revision=2, availability=config)
    preview = preview_plan(db.app, owner, request, now=NOW)
    assert preview["items"][1]["scheduled_date"] == start.isoformat()
    assert preview["items"][0]["scheduled_date"] == (start + timedelta(days=7)).isoformat()
    assert preview["items"][2] == saved["items"][2]
    assert get_schedule(db.app, owner)["items"] == saved["items"]
    applied = apply_plan_preview(
        db.app,
        owner,
        ApplyPreview(**request.model_dump(), preview_digest=preview["preview_digest"]),
        now=NOW,
    )
    assert applied["items"] == preview["items"]
    fixed = change_schedule_item(
        db.app,
        owner,
        items[1].id,
        ChangeItem(expected_revision=3, action="edit", scheduled_date=later),
    )
    reprioritized = change_schedule_item(
        db.app, owner, items[1].id, ChangeItem(expected_revision=4, action="edit", priority=3)
    )
    assert fixed["items"][1]["user_override"] and reprioritized["items"][1]["user_override"]
    assert reprioritized["items"][1]["scheduled_date"] == later.isoformat()


def test_role_focus_preview_and_apply_tie_break_current_owner_versions(db):
    owner = new_identity(db)
    config = availability(weekly_minutes=300)
    role = save_role(
        db.app,
        owner,
        role_request(uuid4(), 0, title="Platform Engineer").model_copy(
            update={"description": "Python 开发\nKubernetes 运维"}
        ),
    )
    profile = replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "Python"}},
        ),
    )
    comparison = compare_role_to_profile(profile, role)
    focus_hash = focus_requirement_sha256s(comparison)[0]
    nonfocus_hash = requirement_sha256("Python 开发")
    source_task, source_report = uuid4(), uuid4()
    focused = StoredItem(
        id=UUID(int=11),
        title="Kubernetes 运维",
        estimated_minutes=60,
        priority=2,
        origin="report",
        status="suggested",
        scheduled_date=config.start_date + timedelta(days=2),
        source_task_id=source_task,
        source_report_id=source_report,
        focus=FocusReference(role_id=role["id"], requirement_sha256=focus_hash),
    )
    nonfocus = StoredItem(
        id=UUID(int=12),
        title="Python 开发",
        estimated_minutes=60,
        priority=2,
        origin="report",
        status="suggested",
        scheduled_date=config.start_date,
        source_task_id=source_task,
        source_report_id=source_report,
        focus=FocusReference(role_id=role["id"], requirement_sha256=nonfocus_hash),
    )
    accepted = StoredItem(
        id=UUID(int=13),
        title="已接受的 Kubernetes 练习",
        estimated_minutes=30,
        priority=1,
        origin="report",
        status="accepted",
        scheduled_date=config.start_date + timedelta(days=1),
        source_task_id=source_task,
        source_report_id=source_report,
        focus=FocusReference(role_id=role["id"], requirement_sha256=focus_hash),
    )
    with workspace_session(db.app, owner) as session:
        session.add(
            PreparationSchedule(
                workspace_id=owner.workspace_id,
                owner_id=owner.actor_id,
                revision=1,
                availability_json=config.model_dump(mode="json"),
                items_json=[item.model_dump(mode="json") for item in (focused, nonfocus, accepted)],
            )
        )
    role_focus = RoleFocus(
        role_id=role["id"],
        role_revision=role["revision"],
        role_sha256=role["content_sha256"],
        profile_revision=profile["revision"],
        profile_sha256=profile["content_sha256"],
    )
    request = PreviewRequest(
        expected_revision=1,
        availability=config,
        role_focus=role_focus,
    )
    preview = preview_plan(db.app, owner, request, now=NOW)

    assert preview["focused_item_ids"] == [str(focused.id)]
    assert preview["items"][0]["scheduled_date"] == config.start_date.isoformat()
    assert (
        preview["items"][1]["scheduled_date"] == (config.start_date + timedelta(days=2)).isoformat()
    )
    assert preview["items"][2] == accepted.model_dump(mode="json")
    applied = apply_plan_preview(
        db.app,
        owner,
        ApplyPreview(**request.model_dump(), preview_digest=preview["preview_digest"]),
        now=NOW,
    )
    assert applied["items"][0]["scheduled_date"] == config.start_date.isoformat()


def test_role_focus_rejects_missing_profile_foreign_role_and_stale_comparison(db):
    owner, other = new_identity(db), new_identity(db)
    role = save_role(
        db.app,
        owner,
        role_request(uuid4(), 0, title="Backend Engineer").model_copy(
            update={"description": "Python"}
        ),
    )
    missing_profile = PreviewRequest(
        expected_revision=0,
        availability=availability(),
        role_focus=RoleFocus(
            role_id=role["id"],
            role_revision=role["revision"],
            role_sha256=role["content_sha256"],
            profile_revision=1,
            profile_sha256="0" * 64,
        ),
    )
    with pytest.raises(ScheduleError, match="schedule_profile_not_found"):
        preview_plan(db.app, owner, missing_profile, now=NOW)
    with pytest.raises(ScheduleError, match="schedule_role_not_found"):
        preview_plan(db.app, other, missing_profile, now=NOW)

    profile = replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "Python"}},
        ),
    )
    request = PreviewRequest(
        expected_revision=0,
        availability=availability(),
        role_focus=RoleFocus(
            role_id=role["id"],
            role_revision=role["revision"],
            role_sha256=role["content_sha256"],
            profile_revision=profile["revision"],
            profile_sha256=profile["content_sha256"],
        ),
    )
    role_focus = request.role_focus
    assert role_focus is not None
    stale_bindings = (
        {"role_revision": role["revision"] + 1},
        {"role_sha256": "0" * 64},
        {"profile_revision": profile["revision"] + 1},
        {"profile_sha256": "0" * 64},
    )
    for stale in stale_bindings:
        stale_request = request.model_copy(
            update={"role_focus": role_focus.model_copy(update=stale)}
        )
        with pytest.raises(ScheduleError, match="schedule_role_focus_stale"):
            preview_plan(db.app, owner, stale_request, now=NOW)

    preview = preview_plan(db.app, owner, request, now=NOW)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=1,
            content={"basics": {"summary": "Python and deployment"}},
        ),
    )
    with pytest.raises(ScheduleError, match="schedule_role_focus_stale"):
        apply_plan_preview(
            db.app,
            owner,
            ApplyPreview(**request.model_dump(), preview_digest=preview["preview_digest"]),
            now=NOW,
        )
    assert get_schedule(db.app, owner)["revision"] == 0


def test_different_owners_and_availability_cannot_reuse_preview(db):
    owner, other = new_identity(db), new_identity(db)
    preview = preview_plan(
        db.app, owner, PreviewRequest(expected_revision=0, availability=availability()), now=NOW
    )
    for identity, config in ((other, availability()), (owner, availability(daily_minutes=30))):
        with pytest.raises(ScheduleError, match="preview_expired"):
            apply_plan_preview(
                db.app,
                identity,
                ApplyPreview(
                    expected_revision=0,
                    availability=config,
                    preview_digest=preview["preview_digest"],
                ),
                now=NOW,
            )
        assert get_schedule(db.app, identity)["revision"] == 0


def test_concurrent_initial_changes_have_one_winner_and_stale_retries_are_safe(db):
    owner = new_identity(db)
    engines = [create_engine(db.app.url, hide_parameters=True) for _ in range(2)]
    requests = [manual(), manual()]

    def write(index):
        try:
            return add_manual_item(engines[index], owner, requests[index])["revision"]
        except ScheduleError as exc:
            return str(exc)

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(write, range(2)))
        assert sorted(results, key=str) == [1, "schedule_revision_conflict"]
        saved = get_schedule(db.app, owner)
        assert len(saved["items"]) == 1
        for request in requests:
            with pytest.raises(ScheduleError, match="revision_conflict"):
                add_manual_item(db.app, owner, request)
        assert get_schedule(db.app, owner)["items"] == saved["items"]
    finally:
        for engine in engines:
            engine.dispose()


def test_apply_checks_local_day_after_acquiring_owner_lock(db, monkeypatch):
    from cr_core import preparation_schedule_service as service

    owner = new_identity(db)
    request = PreviewRequest(expected_revision=0, availability=availability())
    preview = preview_plan(db.app, owner, request, now=NOW)
    locked = False
    original = service._locked

    def acquire(*args):
        nonlocal locked
        row = original(*args)
        # Simulate an owner lock returning on the following local day.
        locked = True
        return row

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW + timedelta(days=1) if locked else NOW

    monkeypatch.setattr(service, "_locked", acquire)
    monkeypatch.setattr(service, "datetime", Clock)
    with pytest.raises(ScheduleError, match="preview_expired"):
        apply_plan_preview(
            db.app,
            owner,
            ApplyPreview(**request.model_dump(), preview_digest=preview["preview_digest"]),
        )
    assert get_schedule(db.app, owner)["revision"] == 0


def test_capacity_exposes_removed_records_and_preserves_existing_actions_at_limit(db):
    owner = new_identity(db)
    rows = [
        StoredItem(
            id=uuid4(),
            title=f"练习 {index}",
            estimated_minutes=30,
            priority=2,
            origin="manual",
            status="accepted",
            user_override=True,
        )
        for index in range(500)
    ]
    with workspace_session(db.app, owner) as session:
        session.add(
            PreparationSchedule(
                workspace_id=owner.workspace_id,
                owner_id=owner.actor_id,
                revision=1,
                availability_json=None,
                items_json=[item.model_dump(mode="json") for item in rows],
            )
        )
    removed = change_schedule_item(
        db.app, owner, rows[0].id, ChangeItem(expected_revision=1, action="remove")
    )
    assert len(removed["items"]) == 499
    assert removed["capacity"] == {"limit": 500, "used": 500, "removed": 1}
    with pytest.raises(ScheduleError, match="schedule_item_limit"):
        add_manual_item(db.app, owner, manual(2))
    changed = change_schedule_item(
        db.app, owner, rows[1].id, ChangeItem(expected_revision=2, action="complete"), now=NOW
    )
    assert changed["revision"] == 3 and changed["capacity"] == removed["capacity"]


def test_schedule_preferences_manual_role_edit_and_undo(db):
    from cr_core.preferences import SavePreferences, save_preferences

    owner, other = new_identity(db), new_identity(db)
    save_preferences(
        db.app,
        owner,
        SavePreferences(
            expected_revision=0,
            timezone="America/Los_Angeles",
            daily_minutes=15,
            preferred_days=[6, 7],
            notify_overdue=True,
        ),
    )
    before = get_schedule(db.app, owner, now=NOW.replace(hour=3))
    assert before["today"] == "2026-11-15"
    assert before["planning_defaults"] == {
        "timezone": "America/Los_Angeles",
        "daily_minutes": 15,
        "preferred_days": [6, 7],
        "notify_overdue": True,
    }
    role = save_role(db.app, owner, role_request(uuid4(), 0))
    payload = manual(role_id=role["id"])
    with pytest.raises(ScheduleError, match="schedule_role_not_found"):
        add_manual_item(db.app, other, payload)
    saved = add_manual_item(db.app, owner, payload)
    assert saved["items"][0]["manual_role_id"] == str(role["id"])
    edited = change_schedule_item(
        db.app,
        owner,
        payload.id,
        ChangeItem(
            expected_revision=1,
            action="edit",
            title="复盘练习",
            role_id=None,
            target_status="completed",
        ),
        now=NOW,
    )
    assert edited["revision"] == 2 and edited["items"][0]["status"] == "completed"
    assert "manual_role_id" not in edited["items"][0]
    noted = change_schedule_item(
        db.app,
        owner,
        payload.id,
        ChangeItem(expected_revision=2, action="complete", completion_note="我的记录"),
    )
    change_schedule_item(
        db.app, owner, payload.id, ChangeItem(expected_revision=3, action="remove")
    )
    restored = change_schedule_item(
        db.app, owner, payload.id, ChangeItem(expected_revision=4, action="restore")
    )
    assert restored["items"] == noted["items"]
    assert restored["capacity"]["used"] == 1
    with pytest.raises(ScheduleError, match="schedule_invalid_transition"):
        change_schedule_item(
            db.app, owner, payload.id, ChangeItem(expected_revision=5, action="restore")
        )


def test_diagnostic_gaps_validate_scope_and_commit_as_one_revision(db):
    from cr_core.preparation_schedule_service import (
        AddGaps,
        GapSelection,
        RemoveItems,
        add_diagnostic_gaps,
        remove_schedule_items,
    )

    owner = new_identity(db)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(), expected_revision=0, content={"basics": {"summary": "Python"}}
        ),
    )
    roles = [
        save_role(
            db.app,
            owner,
            role_request(uuid4(), 0, title=title).model_copy(
                update={"description": "Kubernetes 运维"}
            ),
        )
        for title in ["Platform Engineer", "Cloud Engineer"]
    ]
    selections = [
        GapSelection(
            role_id=role["id"],
            requirement_line=1,
            requirement_sha256=requirement_sha256("Kubernetes 运维"),
        )
        for role in roles
    ]
    with pytest.raises(ScheduleError, match="schedule_role_focus_stale"):
        add_diagnostic_gaps(
            db.app,
            owner,
            AddGaps(
                expected_revision=0,
                requirements=[
                    selections[0],
                    selections[1].model_copy(update={"requirement_sha256": "0" * 64}),
                ],
            ),
        )
    assert get_schedule(db.app, owner)["revision"] == 0
    saved = add_diagnostic_gaps(
        db.app, owner, AddGaps(expected_revision=0, requirements=selections)
    )
    assert saved["revision"] == 1 and len(saved["items"]) == 2
    ids = [item["id"] for item in saved["items"]]
    with pytest.raises(ScheduleError, match="schedule_item_not_found"):
        remove_schedule_items(
            db.app, owner, RemoveItems(expected_revision=1, item_ids=[ids[0], uuid4()])
        )
    assert get_schedule(db.app, owner)["items"] == saved["items"]
    removed = remove_schedule_items(db.app, owner, RemoveItems(expected_revision=1, item_ids=ids))
    assert removed["revision"] == 2 and not removed["items"]
    with pytest.raises(ScheduleError, match="schedule_revision_conflict"):
        remove_schedule_items(db.app, owner, RemoveItems(expected_revision=1, item_ids=ids))
    again = add_diagnostic_gaps(
        db.app, owner, AddGaps(expected_revision=2, requirements=selections)
    )
    assert again["items"] == saved["items"]
    item_id = UUID(ids[0])
    change_schedule_item(
        db.app, owner, item_id, ChangeItem(expected_revision=3, action="edit", title="新标题")
    )
    edited = change_schedule_item(
        db.app,
        owner,
        item_id,
        ChangeItem(expected_revision=4, action="complete", completion_note="复盘记录"),
        now=NOW,
    )
    assert edited["items"][0]["section_kind"] == "gap_report"
    remove_schedule_items(db.app, owner, RemoveItems(expected_revision=5, item_ids=ids))
    preview = preview_plan(
        db.app, owner, PreviewRequest(expected_revision=6, availability=availability()), now=NOW
    )
    assert not preview["items"]
    restored = add_diagnostic_gaps(
        db.app, owner, AddGaps(expected_revision=6, requirements=selections)
    )
    assert restored["items"] == edited["items"]

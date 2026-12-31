"""Preference validation, optimistic updates and real owner/workspace isolation."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from cr_core.preferences import (
    PreferenceConflict,
    SavePreferences,
    get_preferences,
    save_preferences,
)
from cr_core.tenancy import workspace_session
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_roles import new_identity


def preferences(revision=0, seconds=1200, zone="UTC"):
    return SavePreferences(expected_revision=revision, time_budget_seconds=seconds, timezone=zone)


@pytest.mark.parametrize(
    "values",
    [
        {"expected_revision": True},
        {"expected_revision": -1},
        {"expected_revision": 100001},
        {"time_budget_seconds": True},
        {"time_budget_seconds": "600"},
        {"time_budget_seconds": 900},
        {"timezone": "../etc/passwd"},
        {"owner_id": "not-client-controlled"},
        {"notify_completed": True},
        {"reminders": {"results": "true", "questions": False, "interrupted": False}},
    ],
)
def test_preferences_reject_unsupported_or_spoofed_values(values):
    with pytest.raises(ValidationError):
        SavePreferences.model_validate(
            {
                "expected_revision": 0,
                "time_budget_seconds": 600,
                "timezone": "Asia/Shanghai",
                **values,
            }
        )


@pytest.mark.integration
def test_preferences_defaults_retry_conflict_and_reset(db):
    identity = new_identity(db)
    defaults = get_preferences(db.app, identity)
    assert defaults == {
        "revision": 0,
        "time_budget_seconds": 600,
        "timezone": "Asia/Shanghai",
        "reminders": {"questions": False, "results": False, "interrupted": False},
        "learning_updates": {"enabled": False, "notify_new": False},
        "preparation": {
            "feedback_tone": "direct",
            "daily_minutes": 30,
            "preferred_days": [1, 2, 3, 4, 5],
            "global_note": "",
            "notify_report_done": False,
            "notify_overdue": False,
        },
        "privacy": {"use_personal_background": True, "use_saved_sources": True},
        "feedback_tone": "direct",
        "daily_minutes": 30,
        "preferred_days": [1, 2, 3, 4, 5],
        "global_note": "",
        "notify_report_done": False,
        "notify_overdue": False,
        "use_personal_background": True,
        "use_saved_sources": True,
        "updated_at": None,
    }
    with workspace_session(db.app, identity, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM user_preferences")) == 0
    first = save_preferences(db.app, identity, preferences())
    assert first["revision"] == 1 and first["timezone"] == "UTC" and first["updated_at"]
    assert save_preferences(db.app, identity, preferences()) == first
    with pytest.raises(PreferenceConflict):
        save_preferences(db.app, identity, preferences(seconds=600))
    reset = save_preferences(db.app, identity, preferences(1, 600, "Asia/Shanghai"))
    assert reset["revision"] == 2 and reset["time_budget_seconds"] == 600
    assert get_preferences(db.app, identity) == reset
    with pytest.raises(PreferenceConflict):
        save_preferences(db.app, identity, preferences())
    assert get_preferences(db.app, identity) == reset


def test_reminder_preferences_are_explicit_opt_in():
    values = {"expected_revision": 0, "time_budget_seconds": 600, "timezone": "UTC"}
    assert preferences().reminders is None
    assert SavePreferences.model_validate(
        {
            **values,
            "reminders": {"questions": True, "results": False, "interrupted": True},
        }
    ).reminders.model_dump() == {"questions": True, "results": False, "interrupted": True}


def test_preparation_preferences_validate_and_normalize_weekdays():
    value = SavePreferences(
        expected_revision=0,
        feedback_tone="strict",
        daily_minutes=45,
        preferred_days=[5, 1, 3],
        global_note="  先讲取舍  ",
        notify_report_done=True,
        notify_overdue=False,
        use_personal_background=False,
        use_saved_sources=True,
    )
    assert value.preferred_days == [1, 3, 5]
    assert value.global_note == "先讲取舍"
    with pytest.raises(ValidationError):
        SavePreferences(expected_revision=0, preferred_days=[1, 1])
    with pytest.raises(ValidationError):
        SavePreferences(expected_revision=0, daily_minutes=20)


@pytest.mark.integration
def test_preferences_owner_isolation_and_sql_guards(db):
    owner, other = new_identity(db), new_identity(db)
    first = save_preferences(db.app, owner, preferences())
    for identity in (other, db.b.context):
        assert get_preferences(db.app, identity)["revision"] == 0
        assert save_preferences(db.app, identity, preferences(seconds=600))["revision"] == 1
        with workspace_session(db.app, identity) as session:
            assert session.scalar(text("SELECT count(*) FROM user_preferences")) == 1
            changed = session.execute(
                text(
                    "UPDATE user_preferences SET revision=revision+1,timezone='Asia/Tokyo' "
                    "WHERE workspace_id=:w AND owner_id=:o"
                ),
                {"w": owner.workspace_id, "o": owner.actor_id},
            )
            assert changed.rowcount == 0
        with pytest.raises(DBAPIError):
            with workspace_session(db.app, identity) as session:
                session.execute(
                    text(
                        "INSERT INTO user_preferences(workspace_id,owner_id,revision,time_budget_seconds,timezone) "
                        "VALUES (:w,:o,1,600,'UTC')"
                    ),
                    {"w": owner.workspace_id, "o": owner.actor_id},
                )
    assert get_preferences(db.app, owner) == first
    for sql in (
        "UPDATE user_preferences SET time_budget_seconds=900,revision=revision+1",
        "UPDATE user_preferences SET timezone='invalid',revision=revision+1",
        "UPDATE user_preferences SET revision=revision+2",
        "UPDATE user_preferences SET created_at=now(),revision=revision+1",
        "DELETE FROM user_preferences",
    ):
        with pytest.raises(DBAPIError):
            with workspace_session(db.app, owner) as session:
                session.execute(text(sql))
    assert get_preferences(db.app, owner) == first


@pytest.mark.integration
def test_concurrent_first_preferences_save_has_one_winner(db):
    owner = new_identity(db)
    engines = [create_engine(db.app.url, hide_parameters=True) for _ in range(2)]

    def write(index):
        try:
            return save_preferences(engines[index], owner, preferences(seconds=[600, 1200][index]))[
                "revision"
            ]
        except PreferenceConflict:
            return "conflict"

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            assert sorted(executor.map(write, range(2)), key=str) == [1, "conflict"]
        assert get_preferences(db.app, owner)["revision"] == 1
    finally:
        for engine in engines:
            engine.dispose()

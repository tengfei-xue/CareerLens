"""Real schedule storage migration, owner isolation and revision guards."""

import pytest
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.models import PreparationSchedule
from cr_core.tenancy import workspace_session
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_roles import new_identity

pytestmark = pytest.mark.integration


def test_schedule_storage_owner_isolation_and_revision_guards(db):
    owner, other = new_identity(db), new_identity(db)
    with workspace_session(db.app, owner) as session:
        session.add(
            PreparationSchedule(
                workspace_id=owner.workspace_id,
                owner_id=owner.actor_id,
                revision=1,
                availability_json=None,
                items_json=[],
            )
        )
    for identity in (other, db.b.context):
        with workspace_session(db.app, identity) as session:
            assert session.scalars(select(PreparationSchedule)).all() == []
            assert (
                session.execute(
                    text("UPDATE preparation_schedules SET revision=revision+1")
                ).rowcount
                == 0
            )
        with pytest.raises(DBAPIError):
            with workspace_session(db.app, identity) as session:
                session.execute(
                    text(
                        "INSERT INTO preparation_schedules(workspace_id,owner_id,revision,items_json) "
                        "VALUES (:w,:o,1,'[]')"
                    ),
                    {"w": owner.workspace_id, "o": owner.actor_id},
                )
    for sql in (
        "UPDATE preparation_schedules SET revision=revision+2",
        "UPDATE preparation_schedules SET created_at=now(),revision=revision+1",
        "UPDATE preparation_schedules SET items_json='{}',revision=revision+1",
        "UPDATE preparation_schedules SET availability_json='[]',revision=revision+1",
        "DELETE FROM preparation_schedules",
    ):
        with pytest.raises(DBAPIError):
            with workspace_session(db.app, owner) as session:
                session.execute(text(sql))
    with workspace_session(db.app, owner) as session:
        assert session.execute(text("UPDATE preparation_schedules SET revision=2")).rowcount == 1
    with workspace_session(db.app, owner, read_only=True) as session:
        row = session.get(PreparationSchedule, (owner.workspace_id, owner.actor_id))
        assert row.revision == 2 and row.items_json == [] and row.availability_json is None
    assert database_health(db.app)["migration"] == BASELINE_REVISION


def test_readiness_rejects_schedule_guard_or_policy_bypass(db):
    with db.owner.connect() as conn:
        transaction = conn.begin()
        try:
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is True
            conn.execute(text("ALTER TABLE preparation_schedules DISABLE ROW LEVEL SECURITY"))
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is False
        finally:
            transaction.rollback()
    with db.owner.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(
                text(
                    "ALTER TABLE preparation_schedules DISABLE TRIGGER preparation_schedules_guard"
                )
            )
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is False
        finally:
            transaction.rollback()

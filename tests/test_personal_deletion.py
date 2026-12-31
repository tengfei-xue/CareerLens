"""Deletion impact inventory against real PostgreSQL and private synthetic data."""

from uuid import uuid4

import pytest
from cr_core.personal_deletion import (
    PersonalDeletionError,
    erase_personal_data,
    preview_personal_deletion,
)
from cr_core.profile import get_profile
from cr_core.research.planning import ProfileInput
from cr_core.research.plans import create_plan
from cr_core.research.tasks import claim_run, create_task, mark_run_finished
from cr_core.roles import save_role
from cr_core.sources.jobs.storage import create_discovery_run
from sqlalchemy import text
from test_database import db as db
from test_memory_storage import add_fact, memory_upgrade
from test_model_v2_publish_errors import succeeded_unpublished_run
from test_personal_export import profile
from test_research_planning import profile_input
from test_roles import new_identity, role_request

pytestmark = pytest.mark.integration


def test_preview_includes_history_and_owned_tasks_without_mutation(db):
    owner, other = new_identity(db), new_identity(db)
    profile(db, owner)
    profile(db, owner, 1)
    profile(db, other, summary="其他成员")
    profile(db, db.b.context, summary="其他工作区")
    rid = uuid4()
    save_role(db.app, owner, role_request(rid, 0))
    save_role(db.app, owner, role_request(rid, 1).model_copy(update={"archived": True}))
    task_id = uuid4()
    create_plan(db.app, owner, task_id, ProfileInput.model_validate(profile_input()))
    create_plan(db.app, other, uuid4(), ProfileInput.model_validate(profile_input()))
    preview = preview_personal_deletion(db.app, owner)
    counts = preview["counts"]
    assert preview["schema_version"] == "cr-personal-deletion-preview-v1"
    assert preview["scope"] == "current_user_in_current_workspace"
    assert preview["snapshot_at"]
    assert counts["profile_versions"] == counts["role_versions"] == 2
    assert counts["tasks"] == counts["runs"] == counts["active_tasks"] == 1
    assert counts["reports"] == counts["checkpoints"] == counts["model_runs"] == 0
    assert counts["active_model_requests"] == counts["unresolved_model_usage"] == 0
    assert preview["blockers"] == ["tasks_must_stop"]
    assert preview["memory_availability"] == "not_installed"
    assert "other_members_data" in preview["excluded_data"]
    assert get_profile(db.app, owner)["revision"] == 2
    with db.owner.connect() as connection:
        row = connection.execute(
            text("SELECT status,cancel_requested FROM research_tasks WHERE id=:id"),
            {"id": task_id},
        ).one()
        assert row.status == "waiting_user" and not row.cancel_requested


def test_preview_distinguishes_empty_user_and_denied_membership(db):
    owner = new_identity(db)
    preview = preview_personal_deletion(db.app, owner)
    assert all(value == 0 for value in preview["counts"].values())
    assert preview["blockers"] == []
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"),
            {"w": owner.workspace_id, "u": owner.actor_id},
        )
    with pytest.raises(PermissionError):
        preview_personal_deletion(db.app, owner)


def test_preview_checks_live_background_leases_independently_of_terminal_status(db):
    owner, other = new_identity(db), new_identity(db)
    task = create_task(db.app, owner, "合成后台交接")
    lease = claim_run(db.app, owner, task.run_id, "synthetic-privacy")
    mark_run_finished(db.app, owner, lease, "failed", error_code="synthetic_failure")
    with db.owner.begin() as connection:
        connection.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()+interval '1 minute' WHERE id=:r"
            ),
            {"r": task.run_id},
        )
        connection.execute(
            text(
                "UPDATE research_outbox_events SET claim_until=clock_timestamp()+interval '1 minute',claim_owner='synthetic-dispatcher' WHERE run_id=:r"
            ),
            {"r": task.run_id},
        )
    preview = preview_personal_deletion(db.app, owner)
    assert preview["counts"]["active_tasks"] == 0
    assert preview["counts"]["live_run_leases"] == 1
    assert preview["counts"]["live_outbox_claims"] == 1
    assert preview["blockers"] == ["background_work_must_finish"]
    assert preview_personal_deletion(db.app, other)["blockers"] == []
    with db.owner.begin() as connection:
        connection.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=:r"
            ),
            {"r": task.run_id},
        )
        connection.execute(
            text(
                "UPDATE research_outbox_events SET claim_until=clock_timestamp()-interval '1 second' WHERE run_id=:r"
            ),
            {"r": task.run_id},
        )
    assert preview_personal_deletion(db.app, owner)["blockers"] == []


def test_personal_erasure_rejects_queued_job_discovery_even_without_preview(db):
    owner = new_identity(db)
    create_discovery_run(
        db.app,
        owner,
        uuid4(),
        query="测试开发",
        city="重庆",
        limit=5,
    )

    preview = preview_personal_deletion(db.app, owner)
    assert preview["blockers"] == ["background_work_must_finish"]
    with pytest.raises(PersonalDeletionError, match="background_work_must_finish"):
        erase_personal_data(db.app, owner, uuid4())


def test_preview_counts_optional_memory_without_returning_private_content(db):
    with db.owner.begin() as connection:
        memory_upgrade(connection)
    owner = new_identity(db)
    add_fact(db, owner, statement="不应出现在预览中的私人内容")
    add_fact(db, db.b.context, statement="其他用户的记忆")
    preview = preview_personal_deletion(db.app, owner)
    assert preview["counts"]["memories"] == 1
    assert preview["memory_availability"] == "installed"
    assert "私人内容" not in str(preview)


def test_preview_keeps_reported_model_costs_blocked_and_owner_scoped(db):
    # A successful provider response reports an estimate; it does not reconcile
    # the invoice or release the reservation. No external model call is made.
    _, prepared, transport = succeeded_unpublished_run(db)
    with db.owner.connect() as connection:
        before = connection.execute(
            text(
                "SELECT cost_status,held_cost_micro,version FROM usage_ledger "
                "WHERE operation_id=:operation"
            ),
            {"operation": prepared.operation_id},
        ).one()
    assert before.cost_status == "REPORTED" and before.held_cost_micro > 0
    assert transport.posts == 1
    preview = preview_personal_deletion(db.app, db.a.context)
    assert preview["counts"]["unresolved_model_usage"] == 1
    assert "model_usage_requires_reconciliation" in preview["blockers"]
    assert preview["counts"]["active_model_requests"] == 0
    for identity in (new_identity(db), db.b.context):
        other = preview_personal_deletion(db.app, identity)
        assert other["counts"]["unresolved_model_usage"] == 0
        assert "model_usage_requires_reconciliation" not in other["blockers"]
    with db.owner.connect() as connection:
        after = connection.execute(
            text(
                "SELECT cost_status,held_cost_micro,version FROM usage_ledger "
                "WHERE operation_id=:operation"
            ),
            {"operation": prepared.operation_id},
        ).one()
    assert after == before

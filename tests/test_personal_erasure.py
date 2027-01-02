"""Atomic erasure against isolated PostgreSQL, never user-owned runtime data."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from cr_core.config import Settings
from cr_core.personal_deletion import (
    PersonalDeletionError,
    erase_personal_data,
    preview_personal_deletion,
)
from cr_core.profile import get_profile
from cr_core.research.model_plans import decide_model_plan
from cr_core.research.plans import decide_plan
from cr_core.research.tasks import claim_run, create_task, mark_run_finished
from cr_core.research.workflow import execute_claimed_run
from cr_core.tenancy import workspace_session
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_memory_storage import add_fact, memory_upgrade
from test_model_plan_consent import create as create_model
from test_model_planning import synthetic_config
from test_model_v2_publish_errors import invoke_publish, succeeded_unpublished_run
from test_personal_export import profile, submit_no_experience_answers
from test_preparation_execution import convert, preparation, source
from test_roles import new_identity
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


def test_erase_history_owner_isolation_and_idempotent_new_data(db):
    owner, other = new_identity(db), new_identity(db)
    profile(db, owner)
    profile(db, owner, 1)
    profile(db, other, summary="其他用户保留")
    profile(db, db.b.context, summary="其他工作区保留")
    task = create_task(db.app, owner, "合成任务")
    lease = claim_run(db.app, owner, task.run_id, "synthetic-erasure")
    mark_run_finished(db.app, owner, lease, "failed", "synthetic_stop")
    outbox_count = text("SELECT count(*) FROM research_outbox_events WHERE run_id=:run")
    with db.owner.connect() as conn:
        assert conn.scalar(outbox_count, {"run": task.run_id}) == 1
    with pytest.raises(DBAPIError), workspace_session(db.app, owner) as session:
        session.execute(
            text("DELETE FROM research_outbox_events WHERE run_id=:run"), {"run": task.run_id}
        )
    request = uuid4()
    receipt = erase_personal_data(db.app, owner, request)
    assert receipt["request_id"] == str(request) and receipt["state"] == "completed"
    assert receipt["requested_at"] and receipt["completed_at"]
    with db.owner.connect() as conn:
        assert conn.scalar(outbox_count, {"run": task.run_id}) == 0
    counts = preview_personal_deletion(db.app, owner)["counts"]
    assert all(value == 0 for value in counts.values())
    assert get_profile(db.app, other)["content"]["basics"]["summary"] == "其他用户保留"
    assert get_profile(db.app, db.b.context)["content"]["basics"]["summary"] == "其他工作区保留"
    profile(db, owner, summary="删除后新建背景")
    assert erase_personal_data(db.app, owner, request) == receipt
    assert get_profile(db.app, owner)["content"]["basics"]["summary"] == "删除后新建背景"
    with workspace_session(db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT cr_personal_deletion_authorized()")) is False
        assert session.scalar(text("SELECT count(*) FROM personal_deletion_receipts")) == 1


def test_active_task_blocks_without_receipt_cutoff_or_deletion(db):
    owner = new_identity(db)
    profile(db, owner)
    create_task(db.app, owner, "尚未结束的任务")
    with pytest.raises(PersonalDeletionError, match="tasks_must_stop"):
        erase_personal_data(db.app, owner, uuid4())
    assert get_profile(db.app, owner)["revision"] == 1
    with workspace_session(db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM personal_deletion_receipts")) == 0
        assert session.scalar(text("SELECT last_erased_at FROM personal_data_fences")) is None


def test_erasure_and_receipt_rollback_together_on_commit_failure(db):
    owner = new_identity(db)
    profile(db, owner)
    request = uuid4()

    def reject_commit(connection):
        raise RuntimeError("synthetic commit failure")

    event.listen(db.app, "commit", reject_commit)
    try:
        with pytest.raises(RuntimeError, match="synthetic commit failure"):
            erase_personal_data(db.app, owner, request)
    finally:
        event.remove(db.app, "commit", reject_commit)
    assert get_profile(db.app, owner)["revision"] == 1
    with workspace_session(db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM personal_deletion_receipts")) == 0
        assert session.scalar(text("SELECT last_erased_at FROM personal_data_fences")) is None
    assert erase_personal_data(db.app, owner, request)["state"] == "completed"


def test_erasure_scrubs_optional_memory_and_keeps_other_owner(db):
    with db.owner.begin() as connection:
        memory_upgrade(connection)
    owner, other = new_identity(db), new_identity(db)
    fact = add_fact(db, owner, statement="待清除的私人内容")
    add_fact(db, other, statement="其他用户记忆保留")
    erase_personal_data(db.app, owner, uuid4())
    with workspace_session(db.app, owner, read_only=True) as session:
        row = session.execute(
            text(
                "SELECT status,statement,excerpt,confirmed_by,revision FROM cr_memory.facts WHERE id=:id"
            ),
            {"id": fact},
        ).one()
        assert tuple(row) == ("deleted", None, None, None, 2)
    with workspace_session(db.app, other, read_only=True) as session:
        assert session.scalar(text("SELECT statement FROM cr_memory.facts")) == "其他用户记忆保留"


def test_erasure_removes_real_report_citations_and_checkpoints_but_keeps_sources(
    db, artifact, monkeypatch
):
    owner, draft = preparation(db)
    _, _, store = source(db, owner, artifact)
    task = convert(db, owner, draft)
    decide_plan(db.app, owner, UUID(task["task_id"]), 1, task["digest"], "confirmed")
    lease = claim_run(db.app, owner, UUID(task["run_id"]), "synthetic-erasure")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.delenv("research_model_dir", raising=False)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    outcome = execute_claimed_run(db.app, owner, lease)
    assert outcome.get("status") == "waiting_user", outcome
    lease = submit_no_experience_answers(db, owner, lease)
    outcome = execute_claimed_run(db.app, owner, lease)
    assert outcome.get("report_id"), outcome
    counts = preview_personal_deletion(db.app, owner)["counts"]
    assert all(counts[key] > 0 for key in ("reports", "claims", "citations", "checkpoints"))
    with db.owner.connect() as connection:
        sources_before = connection.scalar(text("SELECT count(*) FROM source_versions"))
    erase_personal_data(db.app, owner, uuid4())
    assert all(value == 0 for value in preview_personal_deletion(db.app, owner)["counts"].values())
    with db.owner.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM source_versions")) == sources_before


def test_erasure_removes_cancelled_model_consent_budget_and_account(db):
    from cr_core.research.tasks import request_cancel

    task_id, _, _, draft = create_model(db)
    decide_model_plan(
        db.app, db.a.context, task_id, 1, draft["digest"], "confirmed", synthetic_config()
    )
    request_cancel(db.app, db.a.context, task_id)
    erase_personal_data(db.app, db.a.context, uuid4())
    assert all(
        value == 0 for value in preview_personal_deletion(db.app, db.a.context)["counts"].values()
    )


def test_unreconciled_model_usage_preserves_report_and_all_data(db):
    from cr_core.personal_authorizations import list_model_usage

    run, prepared, _ = succeeded_unpublished_run(db)
    invoke_publish(db, run, prepared.operation_id)
    before = preview_personal_deletion(db.app, db.a.context)["counts"]
    assert before["unresolved_model_usage"] == 1 and before["reports"] == 1
    usage = list_model_usage(db.app, db.a.context, limit=1, offset=0)
    assert usage["summary"]["pending"] == usage["summary"]["requests"] == 1
    item = usage["items"][0]
    assert item["operation_id"] == prepared.operation_id
    assert item["cost_status"] == "REPORTED" and item["invoice_cost_micro"] is None
    assert item["held_cost_micro"] == usage["summary"]["held_micro"]
    assert set(item) == {
        "task_id",
        "run_id",
        "operation_id",
        "provider",
        "model",
        "created_at",
        "cost_status",
        "held_cost_micro",
        "reported_estimate_micro",
        "invoice_cost_micro",
        "reported_input_tokens",
        "reported_output_tokens",
    }
    assert not list_model_usage(db.app, db.a.context, limit=1, offset=1)["items"]
    for other in (db.b.context, new_identity(db)):
        assert list_model_usage(db.app, other, limit=5, offset=0)["summary"]["requests"] == 0
    with pytest.raises(PersonalDeletionError, match="model_usage_requires_reconciliation"):
        erase_personal_data(db.app, db.a.context, uuid4())
    assert preview_personal_deletion(db.app, db.a.context)["counts"] == before


def test_revoked_member_and_direct_delete_cannot_bypass_guards(db):
    owner = new_identity(db)
    profile(db, owner)
    with pytest.raises(DBAPIError) as denied:
        with workspace_session(db.app, owner) as session:
            session.execute(text("DELETE FROM profile_versions"))
    assert denied.value.orig.sqlstate == "42501"
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"),
            {"w": owner.workspace_id, "u": owner.actor_id},
        )
    with pytest.raises(PermissionError):
        erase_personal_data(db.app, owner, uuid4())
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM profile_versions WHERE owner_id=:u"),
                {"u": owner.actor_id},
            )
            == 1
        )


def test_concurrent_same_request_returns_one_receipt(db):
    owner = new_identity(db)
    profile(db, owner)
    request = uuid4()
    barrier = Barrier(2, timeout=5)

    def erase():
        barrier.wait()
        return erase_personal_data(db.app, owner, request)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(erase) for _ in range(2)]
        # reason=serialize duplicate erasures; dependency=database fence;
        # timeout=8s; poll=future notification; critical_path=true; fallback=fail.
        receipts = [future.result(timeout=8) for future in futures]
    assert receipts[0] == receipts[1]
    with workspace_session(db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM personal_deletion_receipts")) == 1

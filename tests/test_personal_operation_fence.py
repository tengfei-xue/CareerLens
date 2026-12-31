"""Real DB fences across request, threadpool, model and checkpoint boundaries."""

import asyncio
from uuid import uuid4

import pytest
from cr_api import main
from cr_core.config import Settings
from cr_core.database import database_health
from cr_core.profile import get_profile
from cr_core.research.ledger_coordinator import (
    fail_operation,
    finish_operation,
    prepare_operation,
    start_operation,
    unknown_operation,
)
from cr_core.research.workflow import checkpoint_for
from cr_core.roles import list_roles
from cr_core.sources.jobs import storage as job_storage
from cr_core.sources.jobs.model import DiscoveryBatch
from cr_core.tenancy import (
    capture_personal_data_operation,
    personal_data_operation,
    personal_data_started_at,
    workspace_session,
)
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from starlette.concurrency import run_in_threadpool
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_job_discovery_storage import dispatch_and_claim, job_record, start_run
from test_model_ledger_coordinator import running
from test_personal_export import profile
from test_personal_shared_task_fence import shared_task, write_statement
from test_roles import new_identity

pytestmark = pytest.mark.integration


def cutoff(db, identity):
    # Synthetic cutoff in a disposable DB. Never deletes content or touches a
    # user database; simulates only the future erasure transaction's final step.
    with db.owner.begin() as connection:
        connection.execute(
            text(
                "UPDATE personal_data_fences SET last_erased_at=clock_timestamp() "
                "WHERE workspace_id=:w AND owner_id=:u"
            ),
            {"w": identity.workspace_id, "u": identity.actor_id},
        )


def test_read_then_new_threadpool_transaction_cannot_restore_old_data(db):
    owner, other = new_identity(db), new_identity(db)
    profile(db, owner)
    profile(db, other)

    async def scenario():
        with personal_data_operation():
            assert personal_data_started_at() is None
            await run_in_threadpool(get_profile, db.app, owner)
            first = personal_data_started_at()
            assert first is not None
            cutoff(db, owner)
            with pytest.raises(DBAPIError) as denied:
                await run_in_threadpool(profile, db, owner, 1)
            assert denied.value.orig.sqlstate == "40001"
            # One scope can touch a different owner; their cutoff is independent.
            await run_in_threadpool(profile, db, other, 1)
            assert personal_data_started_at() == first
        assert personal_data_started_at() is None
        with personal_data_operation():
            await run_in_threadpool(profile, db, owner, 1)
            assert personal_data_started_at() > first

    asyncio.run(scenario())
    assert get_profile(db.app, owner)["revision"] == 2
    assert get_profile(db.app, other)["revision"] == 2
    with db.app.connect() as connection:
        assert connection.scalar(
            text("SELECT current_setting('cr.personal_data_started_at',true)")
        ) in (None, "")


def test_explicit_capture_requires_request_scope(db):
    with pytest.raises(RuntimeError, match="logical personal data operation scope"):
        capture_personal_data_operation(db.app, db.a.context)


def test_old_nowcoder_save_is_rejected_but_fresh_request_succeeds(
    db, monkeypatch, local_headers, authenticate_as
):
    owner = new_identity(db)
    profile(db, owner)
    posting = job_record()
    run = start_run(db.app, owner)
    dispatch_and_claim(db.app, owner, run)
    job_storage.complete_discovery_run(
        db.app, owner, run["id"], "worker-test", DiscoveryBatch((posting,), 1, 0)
    )
    headers = {**local_headers, **authenticate_as(owner)}
    persist_role = job_storage.save_discovered_role
    calls = 0

    def delayed_persist(engine, identity, candidate, request_id):
        nonlocal calls
        calls += 1
        assert personal_data_started_at() is not None
        # Apply the cutoff after the real source read and before the role write.
        if calls == 1:
            cutoff(db, owner)
        return persist_role(engine, identity, candidate, request_id)

    monkeypatch.setattr(job_storage, "save_discovered_role", delayed_persist)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    payload = {
        "fetched_at": posting.fetched_at.isoformat(),
        "request_id": str(uuid4()),
    }
    path = f"/v1/jobs/nowcoder/{posting.platform_job_id}/save"
    with TestClient(main.create_app(settings)) as client:
        denied = client.post(path, json=payload, headers=headers)
        assert denied.status_code == 409
        assert denied.json()["error"]["code"] == "PERSONAL_DATA_OPERATION_EXPIRED"
        assert denied.headers["cache-control"] == "private, no-store"
        assert posting.requirements not in denied.text
        assert list_roles(db.app, owner) == []
        fresh = client.post(path, json=payload, headers=headers)
        assert fresh.status_code == 200
        assert fresh.json()["source_url"] == posting.source_url
    assert len(list_roles(db.app, owner)) == 1


@pytest.mark.parametrize("outcome", ["finish", "fail", "unknown"])
def test_model_permit_carries_fence_without_request_context(db, outcome):
    _, lease, config, binding, payload = running(db)
    prepared = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    permit = start_operation(db.app, db.a.context, lease, prepared.operation_id)
    assert permit.operation_started_at.tzinfo is not None
    cutoff(db, db.a.context)
    with pytest.raises(DBAPIError) as denied:
        if outcome == "finish":
            finish_operation(db.app, db.a.context, lease, permit, {}, None)
        elif outcome == "fail":
            fail_operation(db.app, db.a.context, lease, permit, "synthetic_failure")
        else:
            unknown_operation(db.app, db.a.context, lease, permit, "synthetic_unknown")
    assert denied.value.orig.sqlstate == "40001"
    with workspace_session(db.app, db.a.context, read_only=True) as session:
        assert (
            session.scalar(
                text("SELECT status FROM tool_operations WHERE id=:op"),
                {"op": prepared.operation_id},
            )
            == "STARTED"
        )


def test_shared_owner_fence_uses_logical_start_in_a_new_transaction(db):
    owner, member, task, lease = shared_task(db)
    with personal_data_operation():
        capture_personal_data_operation(db.app, member)
        cutoff(db, owner)
        with pytest.raises(DBAPIError) as denied:
            with workspace_session(db.app, member) as session:
                session.execute(
                    text(write_statement("research_task_events")),
                    {"w": owner.workspace_id, "t": task.task_id, "r": task.run_id},
                )
        assert denied.value.orig.sqlstate == "40001"
    # Fresh member write preserves the original workspace-sharing contract.
    with workspace_session(db.app, member) as session:
        session.execute(
            text("UPDATE research_tasks SET goal=goal WHERE id=:t"), {"t": task.task_id}
        )
    assert database_health(db.app)["model_consent"] == "ok"


def test_raw_checkpoint_connection_inherits_logical_start(db):
    owner, member, _, lease = shared_task(db)
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    with personal_data_operation():
        capture_personal_data_operation(db.app, member)
        with checkpoint_for(settings, member, lease) as saver:
            with saver.conn.cursor() as cursor:
                assert (
                    cursor.execute(
                        "SELECT current_setting('cr.personal_data_started_at')::timestamptz AS started"
                    ).fetchone()["started"]
                    == personal_data_started_at()
                )
                cutoff(db, owner)
                with pytest.raises(Exception, match="personal data transaction is stale"):
                    cursor.execute(
                        "INSERT INTO checkpoints(workspace_id,thread_id,checkpoint_id,checkpoint) "
                        "VALUES (%s,%s,'synthetic','{}')",
                        (owner.workspace_id, str(lease.run_id)),
                    )

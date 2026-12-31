"""Owner locks for legacy tasks shared with other workspace members."""

from uuid import uuid4

import pytest
from cr_core.research.tasks import claim_run, create_task
from cr_core.tenancy import workspace_session
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_personal_data_fence import context
from test_roles import new_identity

pytestmark = pytest.mark.integration


def shared_task(db):
    owner, member = new_identity(db), new_identity(db)
    task = create_task(db.app, owner, "合成共享任务", task_id=uuid4())
    lease = claim_run(db.app, owner, task.run_id, "shared-worker")
    return owner, member, task, lease


def write_statement(table):
    return {
        "research_tasks": "UPDATE research_tasks SET goal=goal WHERE id=:t",
        "research_runs": "UPDATE research_runs SET input_snapshot=input_snapshot WHERE id=:r",
        "research_task_events": "INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload) VALUES (:w,:t,99,:r,'synthetic','{}')",
        "research_reports": "INSERT INTO research_reports(workspace_id,id,task_id,run_id,revision,schema_version,body_json) VALUES (:w,:report,:t,:r,1,'synthetic','{}')",
        "checkpoints": "INSERT INTO checkpoints(workspace_id,thread_id,checkpoint_id,checkpoint) VALUES (:w,:thread,'synthetic','{}')",
        "checkpoint_blobs": "INSERT INTO checkpoint_blobs(workspace_id,thread_id,channel,version,type,blob) VALUES (:w,:thread,'synthetic','1','bytes',decode('00','hex'))",
        "checkpoint_writes": "INSERT INTO checkpoint_writes(workspace_id,thread_id,checkpoint_id,task_id,idx,channel,type,blob) VALUES (:w,:thread,'synthetic','synthetic',0,'synthetic','bytes',decode('00','hex'))",
    }[table]


TABLES = (
    "research_tasks",
    "research_runs",
    "research_task_events",
    "research_reports",
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
)


def lease_context(connection, lease):
    connection.execute(
        text(
            "SELECT set_config('cr.run_owner',:owner,true),"
            "set_config('cr.fencing_token',:fence,true)"
        ),
        {"owner": lease.owner, "fence": str(lease.fencing_token)},
    )


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_shared_legacy_write_locks_data_owner_and_rejects_stale_transaction(db, table, isolation):
    owner, member, task, lease = shared_task(db)
    params = {
        "w": owner.workspace_id,
        "u": owner.actor_id,
        "t": task.task_id,
        "r": task.run_id,
        "thread": str(task.run_id),
        "report": uuid4(),
    }
    statement = write_statement(table)
    # The original workspace-authorized action must work before erasure. Roll
    # back the synthetic write, preserving both the RLS and the lease guards.
    app = create_engine(db.app.url, isolation_level=isolation, hide_parameters=True)
    try:
        with app.connect() as before:
            transaction = before.begin()
            context(before, member)
            lease_context(before, lease)
            before.execute(text(statement), params)
            transaction.rollback()
        with app.connect() as stale:
            transaction = stale.begin()
            context(stale, member)
            lease_context(stale, lease)
            stale.scalar(text("SELECT count(*) FROM research_tasks WHERE id=:t"), params)
            with db.owner.begin() as eraser:
                eraser.execute(
                    text(
                        "UPDATE personal_data_fences SET last_erased_at=clock_timestamp() "
                        "WHERE workspace_id=:w AND owner_id=:u"
                    ),
                    params,
                )
            with pytest.raises(DBAPIError) as rejected:
                stale.execute(text(statement), params)
            assert rejected.value.orig.sqlstate == "40001"
            transaction.rollback()
        with db.owner.connect() as connection:
            for output in (
                "research_reports",
                "checkpoints",
                "checkpoint_blobs",
                "checkpoint_writes",
            ):
                where = "run_id=:r" if output == "research_reports" else "thread_id=:thread"
                assert (
                    connection.scalar(text(f"SELECT count(*) FROM {output} WHERE {where}"), params)
                    == 0
                )
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM research_task_events WHERE task_id=:t AND seq=99"),
                    params,
                )
                == 0
            )
    finally:
        app.dispose()


def test_member_write_holds_owner_lock_until_commit_and_helper_is_private(db):
    owner, member, task, _ = shared_task(db)
    with workspace_session(db.app, member) as session:
        session.execute(
            text("UPDATE research_tasks SET goal=goal WHERE id=:t"), {"t": task.task_id}
        )
        with pytest.raises(DBAPIError) as blocked:
            with db.owner.begin() as eraser:
                eraser.execute(text("SET LOCAL lock_timeout='150ms'"))
                eraser.execute(
                    text(
                        "SELECT 1 FROM personal_data_fences WHERE workspace_id=:w AND owner_id=:u FOR UPDATE"
                    ),
                    {"w": owner.workspace_id, "u": owner.actor_id},
                )
        assert blocked.value.orig.sqlstate == "55P03"
    with pytest.raises(DBAPIError) as denied:
        with workspace_session(db.app, member) as session:
            session.execute(
                text("SELECT cr_personal_data_lock_owner(:owner)"), {"owner": owner.actor_id}
            )
    assert denied.value.orig.sqlstate == "42501"

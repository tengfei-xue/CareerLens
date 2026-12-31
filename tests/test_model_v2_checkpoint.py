"""Real PostgreSQL saver checks for model-v2 recovery; synthetic transport only."""

import asyncio
from uuid import uuid4

import pytest
from cr_core.config import Settings
from cr_core.research import workflow
from cr_core.research.model_planning import ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_v2 import build_model_v2_graph, checkpoint_state
from cr_core.research.model_v2_runtime import published_v2_result, run_v2_once
from cr_core.research.tasks import claim_run
from cr_core.research.workflow import checkpoint_for
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_v2_runtime import StaticTransport

pytestmark = pytest.mark.integration


def checkpoint_settings(db):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )


def initial_checkpoint(db, run):
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    return checkpoint_state(
        workspace_id=str(db.a.w),
        task_id=str(run.task_id),
        run_id=str(run.run_id),
        plan_revision=snapshot.plan.revision,
        plan_digest=model_plan_digest(snapshot),
        source_version_ids=[],
        evidence_chunk_ids=[],
        step_id="prepare_run",
    )


def test_v2_checkpoint_is_invisible_to_another_owner_in_same_workspace(db):
    run = confirmed_run(db)
    settings = checkpoint_settings(db)
    config = {"configurable": {"thread_id": str(run.run_id), "checkpoint_ns": ""}}
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:workspace,:actor,'owner') "
                "ON CONFLICT (workspace_id,user_id) DO NOTHING"
            ),
            {"id": uuid4(), "workspace": db.a.w, "actor": db.b.u},
        )
    with checkpoint_for(settings, db.a.context, run.lease) as saver:
        graph = build_model_v2_graph().compile(checkpointer=saver)
        graph.invoke(initial_checkpoint(db, run), config, durability="sync")
        assert graph.get_state(config).values["run_id"] == str(run.run_id)
    with checkpoint_for(settings, WorkspaceContext(db.a.w, db.b.u), run.lease) as saver:
        graph = build_model_v2_graph().compile(checkpointer=saver)
        assert not graph.get_state(config).values
        with pytest.raises(Exception, match="row-level security"):
            graph.invoke(initial_checkpoint(db, run), config, durability="sync")
    with workspace_session(db.app, WorkspaceContext(db.a.w, db.b.u)) as session:
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            assert (
                session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE thread_id=:run"),
                    {"run": str(run.run_id)},
                )
                == 0
            )
            assert (
                session.execute(
                    text(f"DELETE FROM {table} WHERE thread_id=:run"),
                    {"run": str(run.run_id)},
                ).rowcount
                == 0
            )
    with checkpoint_for(settings, db.a.context, run.lease) as saver:
        graph = build_model_v2_graph().compile(checkpointer=saver)
        assert graph.get_state(config).values["run_id"] == str(run.run_id)


@pytest.mark.parametrize("table", ["checkpoints", "checkpoint_blobs", "checkpoint_writes"])
@pytest.mark.parametrize("mutation", ["update", "delete", "upsert"])
def test_v2_checkpoint_tables_reject_old_fence(db, table, mutation):
    run = confirmed_run(db)
    settings = checkpoint_settings(db)
    config = {"configurable": {"thread_id": str(run.run_id), "checkpoint_ns": ""}}
    state = initial_checkpoint(db, run)
    with checkpoint_for(settings, db.a.context, run.lease) as saver:
        graph = build_model_v2_graph().compile(checkpointer=saver)
        graph.invoke(state, config, durability="sync")
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": run.run_id},
        )
    newer = claim_run(db.app, db.a.context, run.run_id, "v2-checkpoint-recovery")
    assert newer.fencing_token == run.lease.fencing_token + 1
    statements = {
        "update": f"UPDATE {table} SET workspace_id=workspace_id WHERE thread_id=:run",
        "delete": f"DELETE FROM {table} WHERE thread_id=:run",
        "upsert": (
            f"INSERT INTO {table} SELECT * FROM {table} WHERE thread_id=:run ON CONFLICT DO NOTHING"
        ),
    }
    with pytest.raises(DBAPIError, match="checkpoint lease lost"):
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text(
                    "SELECT set_config('cr.run_owner',:owner,true),"
                    "set_config('cr.fencing_token',:fence,true)"
                ),
                {"owner": run.lease.owner, "fence": str(run.lease.fencing_token)},
            )
            session.execute(text(statements[mutation]), {"run": str(run.run_id)})
    with checkpoint_for(settings, db.a.context, newer) as saver:
        graph = build_model_v2_graph().compile(checkpointer=saver)
        assert graph.get_state(config).values == state
        graph.update_state(
            config, {**state, "step_id": "read_authorization"}, as_node="validate_checkpoint"
        )
        assert graph.get_state(config).values["step_id"] == "read_authorization"


@pytest.mark.parametrize("table", ["checkpoints", "checkpoint_blobs", "checkpoint_writes"])
def test_readiness_rejects_weakened_checkpoint_owner_policy(db, table):
    with db.owner.connect() as conn:
        transaction = conn.begin()
        try:
            assert conn.scalar(text("SELECT public.cr_model_consent_ready()")) is True
            conn.execute(text(f"ALTER POLICY {table}_model_owner ON {table} USING (true)"))
            assert conn.scalar(text("SELECT public.cr_model_consent_ready()")) is False
        finally:
            transaction.rollback()
        assert conn.scalar(text("SELECT public.cr_model_consent_ready()")) is True


def test_published_run_replays_with_real_saver_and_released_lease(db, monkeypatch):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    transport = StaticTransport(source.refs[0].text)
    with checkpoint_for(checkpoint_settings(db), db.a.context, run.lease) as saver:
        graph = build_model_v2_graph().compile(checkpointer=saver)
        config = {"configurable": {"thread_id": str(run.run_id), "checkpoint_ns": ""}}

        def checkpoint(step, state):
            if graph.get_state(config).values:
                graph.update_state(config, state, as_node="validate_checkpoint")
            else:
                graph.invoke(state, config, durability="sync")

        first = asyncio.run(
            run_v2_once(
                db.app,
                db.a.context,
                run.lease,
                transport,
                references=source.refs,
                checkpoint=checkpoint,
            )
        )
        assert first.status == "succeeded"
        assert graph.get_state(config).values["step_id"] == "finalize"
        replay = asyncio.run(
            run_v2_once(db.app, db.a.context, run.lease, transport, checkpoint=checkpoint)
        )

    assert replay == first
    assert transport.posts == 1

    monkeypatch.setattr(
        workflow, "storage_client", lambda *args: pytest.fail("published replay opened storage")
    )
    restored = workflow._execute_model_v2_claimed_run(
        db.app, db.a.context, run.lease, checkpoint_settings(db)
    )
    assert restored["report_id"] == str(first.report_id)

    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:workspace,:actor,'owner') "
                "ON CONFLICT (workspace_id,user_id) DO NOTHING"
            ),
            {"id": uuid4(), "workspace": db.a.w, "actor": db.b.u},
        )
    assert published_v2_result(db.app, db.b.context, run.run_id) is None
    assert published_v2_result(db.app, WorkspaceContext(db.a.w, db.b.u), run.run_id) is None

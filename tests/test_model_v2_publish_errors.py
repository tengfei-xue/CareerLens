"""Publish error classification against isolated PostgreSQL."""

import asyncio

import psycopg
import pytest
from cr_core.research import model_v2_runtime
from cr_core.research.model_planning import ModelPlanSnapshot
from cr_core.research.model_v2 import seal_evidence
from cr_core.research.model_v2_runtime import (
    _prepare,
    _publish,
    execute_v2_once,
    sealed_evidence_id,
)
from cr_core.research.tasks import ResearchTaskError, request_cancel, request_pause
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_v2_runtime import StaticTransport

pytestmark = pytest.mark.integration

AUTHORIZATION_DENIED = (
    "DO $$ BEGIN RAISE EXCEPTION 'model publish authorization denied' USING ERRCODE='42501'; END $$"
)


def succeeded_unpublished_run(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, prepared_report, config, _ = _prepare(
        db.app, db.a.context, run.lease, snapshot, source.refs
    )
    transport = StaticTransport(source.refs[0].text)
    asyncio.run(
        execute_v2_once(
            db.app,
            db.a.context,
            run.lease,
            prepared,
            prepared_report,
            config,
            transport,
            restore_quote=lambda ref: ref.text,
        )
    )
    return run, prepared, transport


def publish_state(db, run):
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT o.status,u.cost_status,u.held_cost_micro,u.settled_cost_micro,"
                    "(SELECT count(*) FROM model_report_publications p WHERE p.run_id=o.run_id) "
                    "FROM tool_operations o JOIN usage_ledger u ON u.operation_id=o.id "
                    "WHERE o.run_id=:run"
                ),
                {"run": run.run_id},
            ).one()
        )


def real_db_error(db, sql):
    with pytest.raises(DBAPIError) as caught:
        with db.owner.connect() as conn:
            conn.exec_driver_sql(sql)
    return caught.value


def raising(error):
    def publish(*args, **kwargs):
        raise error

    return publish


def invoke_publish(db, run, operation_id):
    return _publish(
        db.app,
        db.a.context,
        run.lease,
        operation_id,
        sealed_evidence_id(db.app, db.a.context, run.run_id),
    )


@pytest.mark.parametrize(
    ("control", "error"),
    ((request_pause, "task_paused"), (request_cancel, "task_cancelled")),
    ids=("pause", "cancel"),
)
def test_publish_authorization_denial_becomes_control_outcome(db, monkeypatch, control, error):
    run, prepared, transport = succeeded_unpublished_run(db)
    control(db.app, db.a.context, run.task_id)
    denial = real_db_error(db, AUTHORIZATION_DENIED)
    assert denial.orig.sqlstate == "42501"
    assert denial.orig.diag.message_primary == "model publish authorization denied"
    before = publish_state(db, run)
    monkeypatch.setattr(model_v2_runtime, "publish_v2", raising(denial))

    with pytest.raises(ResearchTaskError) as caught:
        invoke_publish(db, run, prepared.operation_id)

    assert caught.value.code == error
    assert publish_state(db, run) == before
    assert transport.posts == 1


@pytest.mark.parametrize(
    "sql",
    (
        "DO $$ BEGIN RAISE EXCEPTION 'synthetic integrity failure' USING ERRCODE='23514'; END $$",
        "DO $$ BEGIN RAISE EXCEPTION 'model publish lease expired' USING ERRCODE='42501'; END $$",
    ),
    ids=("integrity", "other-42501"),
)
def test_publish_unrelated_db_error_is_not_reclassified(db, monkeypatch, sql):
    run, prepared, transport = succeeded_unpublished_run(db)
    request_pause(db.app, db.a.context, run.task_id)
    error = real_db_error(db, sql)
    before = publish_state(db, run)
    control_reads = []
    monkeypatch.setattr(model_v2_runtime, "publish_v2", raising(error))
    monkeypatch.setattr(
        model_v2_runtime, "_control_denial", lambda *args: control_reads.append(args)
    )

    with pytest.raises(DBAPIError) as caught:
        invoke_publish(db, run, prepared.operation_id)

    assert caught.value is error
    assert control_reads == []
    assert publish_state(db, run) == before
    assert transport.posts == 1


def test_publish_connection_error_is_not_reclassified(db, monkeypatch):
    run, prepared, transport = succeeded_unpublished_run(db)
    request_pause(db.app, db.a.context, run.task_id)
    error = DBAPIError(
        "SELECT cr_model_publish_report()",
        None,
        psycopg.OperationalError("synthetic connection lost"),
    )
    before = publish_state(db, run)
    control_reads = []
    monkeypatch.setattr(model_v2_runtime, "publish_v2", raising(error))
    monkeypatch.setattr(
        model_v2_runtime, "_control_denial", lambda *args: control_reads.append(args)
    )

    with pytest.raises(DBAPIError) as caught:
        invoke_publish(db, run, prepared.operation_id)

    assert caught.value is error
    assert control_reads == []
    assert publish_state(db, run) == before
    assert transport.posts == 1


def test_publish_authorization_denial_without_control_keeps_original_error(db, monkeypatch):
    run, prepared, transport = succeeded_unpublished_run(db)
    denial = real_db_error(db, AUTHORIZATION_DENIED)
    before = publish_state(db, run)
    monkeypatch.setattr(model_v2_runtime, "publish_v2", raising(denial))

    with pytest.raises(DBAPIError) as caught:
        invoke_publish(db, run, prepared.operation_id)

    assert caught.value is denial
    assert publish_state(db, run) == before
    assert transport.posts == 1

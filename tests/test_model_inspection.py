"""Real isolated PostgreSQL; no provider, broker or object service calls."""

import asyncio
import json
from dataclasses import replace
from uuid import uuid4

import pytest
from cr_core.research import cli, workflow
from cr_core.research.ledger_coordinator import start_operation
from cr_core.research.model_inspection import existing_unknown_operation, inspect_model_run
from cr_core.research.model_planning import ModelPlanSnapshot
from cr_core.research.model_v2 import evidence_items, seal_evidence
from cr_core.research.model_v2_runtime import _prepare, run_v2_once
from cr_core.research.tasks import (
    ResearchTaskError,
    classify_abandoned_started_operations,
    close_abandoned_reconciling_tasks,
    close_unrecoverable_task,
    mark_run_finished,
    request_cancel,
    request_pause,
)
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_graph_adapter import prepare as prepare_operation
from test_model_v2_crash import started_crash_run, wait_for_network_deadline
from test_model_v2_publish_errors import succeeded_unpublished_run
from test_model_v2_recovery import unknown_v2_run
from test_model_v2_recovery_denial import settings_for

pytestmark = pytest.mark.integration


def durable_state(db, run):
    # Full rows only in the test harness; production inspection reads explicit safe columns.
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT to_jsonb(x) FROM "
                    + table
                    + " x WHERE "
                    + predicate
                    + " ORDER BY to_jsonb(x)::text"
                ),
                {"run": run.run_id, "task": run.task_id},
            )
            .scalars()
            .all()
            for table, predicate in [
                ("research_tasks", "id=:task"),
                ("research_runs", "id=:run"),
                ("tool_operations", "run_id=:run"),
                ("tool_attempts", "run_id=:run"),
                (
                    "usage_ledger",
                    "operation_id IN (SELECT id FROM tool_operations WHERE run_id=:run)",
                ),
                ("research_task_events", "run_id=:run"),
                ("research_outbox_events", "run_id=:run"),
                ("checkpoints", "thread_id=CAST(:run AS text)"),
                ("checkpoint_writes", "thread_id=CAST(:run AS text)"),
            ]
        )


def forbidden(*args, **kwargs):
    pytest.fail("existing UNKNOWN reached a side effect boundary")


def test_close_unrecoverable_task_finishes_without_touching_ledger(db):
    run, prepared = unknown_v2_run(db)
    with db.owner.connect() as conn:
        before = conn.execute(
            text(
                "SELECT t.version,o.status op_status,a.status attempt_status,"
                "u.cost_status,u.held_cost_micro "
                "FROM research_tasks t JOIN research_runs r ON r.id=t.current_run_id "
                "JOIN tool_operations o ON o.run_id=r.id "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN usage_ledger u ON u.operation_id=o.id WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
    close_unrecoverable_task(db.app, db.a.context, run.task_id, expected_version=before.version)
    with db.owner.connect() as conn:
        after = conn.execute(
            text(
                "SELECT t.status task_status,t.version task_version,r.status run_status,"
                "r.error_code,r.finished_at IS NOT NULL finished,"
                "o.status op_status,a.status attempt_status,u.cost_status,u.held_cost_micro "
                "FROM research_tasks t JOIN research_runs r ON r.id=t.current_run_id "
                "JOIN tool_operations o ON o.run_id=r.id "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN usage_ledger u ON u.operation_id=o.id WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
        event = conn.execute(
            text(
                "SELECT payload FROM research_task_events WHERE task_id=:task "
                "AND event_type='model_run_closed'"
            ),
            {"task": run.task_id},
        ).one()
    assert after.task_status == after.run_status == "failed"
    assert after.task_version == before.version + 1 and after.finished
    assert after.error_code == "model_result_unknown"
    assert (after.op_status, after.attempt_status) == (before.op_status, before.attempt_status)
    assert after.cost_status == before.cost_status
    assert after.held_cost_micro == before.held_cost_micro > 0
    assert event.payload == {
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "operation_id": str(prepared.operation_id),
    }
    with pytest.raises(ResearchTaskError, match="task_not_closable"):
        close_unrecoverable_task(
            db.app, db.a.context, run.task_id, expected_version=before.version + 1
        )
    with pytest.raises(ResearchTaskError, match="task_version_conflict"):
        close_unrecoverable_task(db.app, db.a.context, run.task_id, expected_version=before.version)


def test_close_unrecoverable_task_is_owner_bound(db):
    run, _ = unknown_v2_run(db)
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        close_unrecoverable_task(db.app, db.b.context, run.task_id, expected_version=1)


def test_abandoned_reconciling_task_is_closed_by_sweep(db):
    """A lost model result must not keep the task list blocked forever."""
    run, _ = unknown_v2_run(db)
    # Inside the grace period the sweep must leave the run alone: it may still
    # be settling and closing early would hide a recoverable result.
    assert close_abandoned_reconciling_tasks(db.app, db.a.context) == 0
    # The run was just created, so any grace window has already elapsed when the
    # caller asks for zero seconds. This exercises the sweep without rewriting
    # ledger timestamps the plan guard forbids touching. The module-scoped fixture
    # can leave reconciling runs from earlier tests, so only require that this
    # task is among those closed.
    assert close_abandoned_reconciling_tasks(db.app, db.a.context, grace_seconds=0) >= 1
    with db.owner.connect() as conn:
        state = conn.execute(
            text(
                "SELECT t.status task_status,r.status run_status,r.finished_at IS NOT NULL finished "
                "FROM research_tasks t JOIN research_runs r ON r.id=t.current_run_id WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert state.task_status == state.run_status == "failed" and state.finished
    # The sweep is idempotent: the same task is never closed twice.
    assert close_abandoned_reconciling_tasks(db.app, db.a.context) == 0


def test_reconciling_sweep_is_owner_bound(db):
    unknown_v2_run(db)
    assert close_abandoned_reconciling_tasks(db.app, db.b.context, grace_seconds=0) == 0


def test_terminal_finish_classifies_expired_started_operation_as_unknown(db):
    """A terminal finish must not leave a STARTED send that no worker can finish."""
    run = started_crash_run(db, "terminal-" + uuid4().hex + ".md", total_timeout_ms=1000)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, _, _, _ = _prepare(db.app, db.a.context, run.lease, snapshot, source.refs)
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)
    wait_for_network_deadline(db, prepared.operation_id)
    mark_run_finished(db.app, db.a.context, run.lease, "failed", "model_state_write_failed")
    with db.owner.connect() as conn:
        state = conn.execute(
            text(
                "SELECT t.status task_status,r.status run_status,o.status operation_status,"
                "a.status attempt_status,u.cost_status,u.held_cost_micro "
                "FROM research_tasks t JOIN research_runs r ON r.id=t.current_run_id "
                "JOIN tool_operations o ON o.run_id=r.id "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN usage_ledger u ON u.operation_id=o.id WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert state.task_status == state.run_status == "reconciling"
    assert (state.operation_status, state.attempt_status) == ("UNKNOWN", "UNKNOWN")
    assert state.cost_status == "UNKNOWN" and state.held_cost_micro > 0


def test_workflow_reports_reconciling_when_finish_classifies_unknown(db, monkeypatch):
    """The failure path must return the ledger outcome, not the triggering error."""
    run = started_crash_run(db, "workflow-" + uuid4().hex + ".md", total_timeout_ms=1000)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, _, _, _ = _prepare(db.app, db.a.context, run.lease, snapshot, source.refs)
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)
    wait_for_network_deadline(db, prepared.operation_id)

    def fail_after_start(*args, **kwargs):
        raise RuntimeError("synthetic post-start failure")

    monkeypatch.setattr(workflow, "_execute_model_v2_claimed_run", fail_after_start)
    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert result == {
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "operation_id": str(prepared.operation_id),
        "status": "reconciling",
        "error": "model_result_unknown",
    }
    with db.owner.connect() as conn:
        state = conn.execute(
            text(
                "SELECT t.status task_status,r.status run_status,o.status operation_status,"
                "a.status attempt_status,u.cost_status FROM research_tasks t "
                "JOIN research_runs r ON r.id=t.current_run_id "
                "JOIN tool_operations o ON o.run_id=r.id "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN usage_ledger u ON u.operation_id=o.id WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert state.task_status == state.run_status == "reconciling"
    assert (state.operation_status, state.attempt_status) == ("UNKNOWN", "UNKNOWN")
    assert state.cost_status == "UNKNOWN"


def test_legacy_terminal_task_started_operation_is_classified_by_sweep(db):
    """Old rows already failed before the finish fix still need a bounded exit."""
    run = started_crash_run(db, "legacy-" + uuid4().hex + ".md", total_timeout_ms=1000)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, _, _, _ = _prepare(db.app, db.a.context, run.lease, snapshot, source.refs)
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)
    wait_for_network_deadline(db, prepared.operation_id)
    with db.owner.begin() as conn:
        # Reproduce the historical ordering inside this disposable test
        # transaction: the plan guard only exists to stop application code from
        # writing this state, so it is disabled for the fixture, then restored.
        conn.exec_driver_sql("ALTER TABLE research_runs DISABLE TRIGGER USER")
        try:
            conn.execute(
                text("UPDATE research_tasks SET status='failed',version=version+1 WHERE id=:task"),
                {"task": run.task_id},
            )
            conn.execute(
                text(
                    "UPDATE research_runs SET status='failed',lease_owner=NULL,"
                    "lease_until=NULL,error_code='model_state_write_failed',finished_at=now() "
                    "WHERE id=:run"
                ),
                {"run": run.run_id},
            )
        finally:
            conn.exec_driver_sql("ALTER TABLE research_runs ENABLE TRIGGER USER")
    assert classify_abandoned_started_operations(db.app, db.a.context) >= 1
    with db.owner.connect() as conn:
        state = conn.execute(
            text(
                "SELECT t.status task_status,r.status run_status,o.status operation_status,"
                "a.status attempt_status,u.cost_status,u.held_cost_micro "
                "FROM research_tasks t JOIN research_runs r ON r.id=t.current_run_id "
                "JOIN tool_operations o ON o.run_id=r.id "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN usage_ledger u ON u.operation_id=o.id WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert state.task_status == state.run_status == "failed"
    assert (state.operation_status, state.attempt_status) == ("UNKNOWN", "UNKNOWN")
    assert state.cost_status == "UNKNOWN" and state.held_cost_micro > 0
    assert classify_abandoned_started_operations(db.app, db.a.context) == 0


def test_unknown_projects_before_storage_checkpoint_or_transport(db, monkeypatch):
    run, prepared = unknown_v2_run(db)
    before = durable_state(db, run)
    monkeypatch.setattr(workflow, "storage_client", forbidden)
    monkeypatch.setattr(workflow, "checkpoint_for", forbidden)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", forbidden)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))
    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert result["status"] == "reconciling" and result["error"] == "model_result_unknown"
    assert result["operation_id"] == str(prepared.operation_id) and "report_id" not in result
    direct = asyncio.run(
        run_v2_once(
            db.app, db.a.context, run.lease, object(), objects=object(), checkpoint=forbidden
        )
    )
    assert direct.status == "reconciling" and direct.report_id is None
    assert direct.operation_id == prepared.operation_id
    assert durable_state(db, run) == before


def test_projection_requires_current_owner_and_run(db):
    run, _ = unknown_v2_run(db)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member')"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    before = durable_state(db, run)
    with db.owner.connect() as conn:
        operation = conn.scalar(
            text("SELECT id FROM tool_operations WHERE run_id=:run"), {"run": run.run_id}
        )
    assert existing_unknown_operation(db.app, WorkspaceContext(db.a.w, db.b.u), run.lease) is None
    assert existing_unknown_operation(db.app, db.b.context, run.lease) is None
    assert (
        existing_unknown_operation(db.app, db.a.context, replace(run.lease, task_id=uuid4()))
        is None
    )
    assert (
        existing_unknown_operation(db.app, db.a.context, replace(run.lease, run_id=uuid4())) is None
    )
    assert durable_state(db, run) == before
    # A control recorded after the UNKNOWN commit only records itself; the
    # committed reconciling outcome stays the answer for this run.
    request_cancel(db.app, db.a.context, run.task_id)
    assert existing_unknown_operation(db.app, db.a.context, run.lease) == operation
    assert durable_state(db, run) != before


def inconsistent_unknown_state(db, run):
    """Operation UNKNOWN while the run still holds a lease and no control is set.

    The deferred ledger check in 0019 pins operation/attempt/usage together but
    says nothing about task/run status, so this state is representable; it is
    what a projection must refuse rather than answer with a plain ``None``.
    """
    with workspace_session(db.app, db.a.context) as session:
        token = session.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='inconsistent-worker',"
                "lease_until=now()+interval '5 minutes',fencing_token=fencing_token+1,"
                "error_code=NULL WHERE id=:run RETURNING fencing_token"
            ),
            {"run": run.run_id},
        ).scalar_one()
        session.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": run.task_id},
        )
    return replace(run.lease, owner="inconsistent-worker", fencing_token=token)


def test_projection_fails_closed_on_inconsistent_unknown_state(db):
    run, prepared = unknown_v2_run(db)
    lease = inconsistent_unknown_state(db, run)
    before = durable_state(db, run)

    with pytest.raises(ResearchTaskError, match="model_ledger_inconsistent"):
        existing_unknown_operation(db.app, db.a.context, lease)

    # A refused projection reads only: nothing is repaired, finished or resent.
    assert durable_state(db, run) == before
    assert prepared.operation_id is not None


def test_workflow_refuses_inconsistent_unknown_without_finishing_or_checkpointing(db, monkeypatch):
    """The guard must stop the run before any checkpoint or finish overwrites it."""
    run, prepared = unknown_v2_run(db)
    lease = inconsistent_unknown_state(db, run)
    before = durable_state(db, run)
    monkeypatch.setattr(workflow, "storage_client", forbidden)
    monkeypatch.setattr(workflow, "checkpoint_for", forbidden)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", forbidden)
    monkeypatch.setattr(workflow, "mark_run_finished", forbidden)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))

    with pytest.raises(ResearchTaskError, match="model_ledger_inconsistent"):
        workflow.execute_claimed_run(db.app, db.a.context, lease)

    assert durable_state(db, run) == before
    assert prepared.operation_id is not None


def test_runtime_entry_fails_closed_on_inconsistent_unknown_state(db):
    """The direct runtime entry shares the guard and never sends or checkpoints."""
    run, prepared = unknown_v2_run(db)
    lease = inconsistent_unknown_state(db, run)
    before = durable_state(db, run)
    steps = []

    with pytest.raises(ResearchTaskError, match="model_ledger_inconsistent"):
        asyncio.run(
            run_v2_once(
                db.app,
                db.a.context,
                lease,
                object(),
                objects=object(),
                checkpoint=lambda step, state: steps.append(step),
            )
        )

    assert steps == []
    assert durable_state(db, run) == before
    assert prepared.operation_id is not None


@pytest.mark.parametrize("control", ["cancel", "pause"])
def test_projection_fails_closed_even_when_a_control_flag_is_recorded(db, control):
    """A recorded control never makes an inconsistent UNKNOWN state legitimate."""
    run, prepared = unknown_v2_run(db)
    lease = inconsistent_unknown_state(db, run)
    if control == "cancel":
        request_cancel(db.app, db.a.context, run.task_id)
    else:
        # The run is 'running' here, so pause is accepted and only recorded.
        request_pause(db.app, db.a.context, run.task_id)
    before = durable_state(db, run)

    with pytest.raises(ResearchTaskError, match="model_ledger_inconsistent"):
        existing_unknown_operation(db.app, db.a.context, lease)

    assert durable_state(db, run) == before
    assert prepared.operation_id is not None


def test_inspection_is_owner_bound_and_does_not_expose_content(db, monkeypatch, capsys):
    run, prepared = unknown_v2_run(db)
    before = durable_state(db, run)
    statements = []

    def record(connection, cursor, statement, parameters, context, many):
        statements.append(statement)

    event.listen(db.app, "before_cursor_execute", record)
    try:
        result = inspect_model_run(db.app, db.a.context, run.task_id)
    finally:
        event.remove(db.app, "before_cursor_execute", record)
    assert "SET TRANSACTION READ ONLY" in statements
    assert "费用未知" in result["billing_note"]
    assert result["operation_id"] == prepared.operation_id
    assert (
        result["operation_status"] == result["attempt_status"] == result["cost_status"] == "UNKNOWN"
    )
    assert result["held_cost_micro"] > 0 and result["settled_cost_micro"] == 0
    assert set(result) == {
        "task_id",
        "task_status",
        "run_id",
        "run_status",
        "operation_id",
        "operation_status",
        "attempt_no",
        "attempt_status",
        "cost_status",
        "held_cost_micro",
        "settled_cost_micro",
        "billing_note",
        "outcome_note",
    }
    monkeypatch.setattr(cli, "_identity", lambda: db.a.context)
    monkeypatch.setattr(cli, "get_settings", lambda: settings_for(db))
    monkeypatch.setattr(cli, "create_db_engine", lambda _: db.app)
    assert cli.main(["inspect-model", str(run.task_id)]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["inspection"]["outcome_note"] == result["outcome_note"]
    assert durable_state(db, run) == before
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        inspect_model_run(db.app, db.b.context, run.task_id)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:w,:u,'member') ON CONFLICT DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        inspect_model_run(db.app, WorkspaceContext(db.a.w, db.b.u), run.task_id)


def test_read_only_tenant_transaction_rejects_writes_and_clears_context(db):
    with pytest.raises(DBAPIError) as caught:
        with workspace_session(db.app, db.a.context, read_only=True) as session:
            assert session.scalar(text("SHOW transaction_read_only")) == "on"
            session.execute(
                text("UPDATE sources SET status='disabled' WHERE id=:source"), {"source": db.a.s}
            )
    assert caught.value.orig.sqlstate == "25006"
    with workspace_session(db.app, db.a.context) as session:
        assert session.scalar(text("SHOW transaction_read_only")) == "off"


def test_inspection_missing_operation_or_attempt_is_not_zero_cost(db):
    run = confirmed_run(db)
    assert existing_unknown_operation(db.app, db.a.context, run.lease) is None
    with pytest.raises(ResearchTaskError, match="model_operation_not_found"):
        inspect_model_run(db.app, db.a.context, run.task_id)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepare_operation(db, run, items)
    with pytest.raises(ResearchTaskError, match="model_inspection_unavailable"):
        inspect_model_run(db.app, db.a.context, run.task_id)


def test_succeeded_inspection_is_not_billing_settlement(db):
    run, _, _ = succeeded_unpublished_run(db)
    assert existing_unknown_operation(db.app, db.a.context, run.lease) is None
    result = inspect_model_run(db.app, db.a.context, run.task_id)
    assert result["operation_status"] == "SUCCEEDED"
    assert result["cost_status"] == "REPORTED"
    assert result["held_cost_micro"] > 0 and result["settled_cost_micro"] == 0
    assert "未结算" in result["billing_note"]
    assert "outcome_note" not in result

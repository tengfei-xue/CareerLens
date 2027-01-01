"""STARTED + control: the outcome is unknown, so the run must end reconciling.

Architecture ruling: once an operation is STARTED and a cancel/pause arrives, the
external result is unknown. The run must end UNKNOWN/reconciling with the hold
retained; it must never be reported as cancelled, paused or succeeded.

Migration 0024 closes the gap: the restricted UNKNOWN writer converges run/task to
reconciling under a recorded control, and cr_app may not write that outcome itself.
These tests are real-PG.
"""

import asyncio
import threading
import time

import pytest
from cr_core.research.generation import GenerationError
from cr_core.research.ledger_coordinator import start_operation, unknown_operation
from cr_core.research.model_planning import ModelPlanSnapshot
from cr_core.research.model_v2 import evidence_items, seal_evidence
from cr_core.research.model_v2_runtime import _prepare, execute_v2_once
from cr_core.research.tasks import (
    converge_expired_controlled_runs,
    request_cancel,
    request_pause,
)
from cr_core.tenancy import require_application_role, workspace_session
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_graph_adapter import prepare as prepare_operation

pytestmark = pytest.mark.integration


def started_v2(db):
    """Confirmed v2 run with a real STARTED operation, no response yet."""
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepared = prepare_operation(db, run, items)
    permit = start_operation(
        db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared
    )
    return run, source, prepared, permit


def ledger_state(db, run):
    with db.owner.connect() as conn:
        return conn.execute(
            text(
                "SELECT r.status AS run_status,t.status AS task_status,r.error_code,"
                "r.lease_owner,r.lease_until,o.status AS operation_status,"
                "a.status AS attempt_status,u.cost_status,u.held_cost_micro,"
                "u.settled_cost_micro,b.blocked,"
                "(SELECT count(*) FROM model_report_publications p WHERE p.run_id=r.id)"
                " AS publications "
                "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
                "JOIN tool_operations o ON o.run_id=r.id "
                "JOIN tool_attempts a ON a.operation_id=o.id AND a.attempt_no=1 "
                "JOIN usage_ledger u ON u.operation_id=o.id "
                "JOIN model_run_budgets b ON b.run_id=r.id WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()


@pytest.mark.parametrize(
    ("control", "forged"),
    ((request_cancel, "cancelled"), (request_pause, "paused")),
    ids=("cancel", "pause"),
)
def test_started_then_control_never_forges_a_terminal_control_outcome(db, control, forged):
    """The operation is UNKNOWN, so the run may not claim cancelled or paused."""
    run, _, prepared, permit = started_v2(db)
    control(db.app, db.a.context, run.task_id)

    unknown_operation(db.app, db.a.context, run.lease, permit, "model_result_unknown")

    state = ledger_state(db, run)
    # The ledger facts the ruling requires are already right.
    assert state.operation_status == state.attempt_status == state.cost_status == "UNKNOWN"
    assert state.held_cost_micro > 0 and state.settled_cost_micro == 0
    assert state.blocked is True and state.publications == 0
    # But the run was not moved to the authoritative unknown state.
    assert state.run_status != forged and state.task_status != forged
    assert state.run_status == state.task_status == "reconciling", (
        f"STARTED + control must end reconciling, not {state.run_status}/{state.task_status}"
    )
    assert state.error_code == "model_result_unknown"
    assert state.lease_owner is None and state.lease_until is None


@pytest.mark.parametrize("control", [request_cancel, request_pause], ids=("cancel", "pause"))
def test_started_control_send_failure_ends_reconciling(db, control):
    """End-to-end: START commits, a control arrives in flight, the response is lost."""
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, prepared_report, config, _ = _prepare(
        db.app, db.a.context, run.lease, snapshot, source.refs
    )

    class ControlThenUnknown:
        posts = 0

        async def send(self, payload, generation_config):
            ControlThenUnknown.posts += 1
            # START is already committed; the control lands while in flight.
            control(db.app, db.a.context, run.task_id)
            raise GenerationError("model_timeout_unknown", outcome="unknown")

    with pytest.raises(GenerationError):
        asyncio.run(
            execute_v2_once(
                db.app,
                db.a.context,
                run.lease,
                prepared,
                prepared_report,
                config,
                ControlThenUnknown(),
                restore_quote=lambda ref: ref.text,
            )
        )

    state = ledger_state(db, run)
    assert ControlThenUnknown.posts == 1
    assert state.operation_status == state.attempt_status == state.cost_status == "UNKNOWN"
    assert state.held_cost_micro > 0 and state.settled_cost_micro == 0
    assert state.publications == 0
    assert state.run_status == state.task_status == "reconciling", (
        f"STARTED+control ended {state.run_status}/{state.task_status}"
    )
    assert state.error_code == "model_result_unknown"


@pytest.mark.parametrize(
    ("control", "forged"),
    ((request_cancel, "cancelled"), (request_pause, "paused")),
    ids=("cancel", "pause"),
)
def test_started_control_worker_finish_never_forges_cancelled_or_paused(db, control, forged):
    """The generic failure path must not turn an unknown result into a control stop."""
    run, _, prepared, permit = started_v2(db)
    control(db.app, db.a.context, run.task_id)
    unknown_operation(db.app, db.a.context, run.lease, permit, "model_result_unknown")

    from cr_core.research.workflow import execute_claimed_run

    try:
        execute_claimed_run(db.app, db.a.context, run.lease)
    except Exception:
        pass

    state = ledger_state(db, run)
    assert state.run_status != forged and state.task_status != forged
    assert state.held_cost_micro > 0 and state.settled_cost_micro == 0
    assert state.publications == 0


def test_cr_app_cannot_write_reconciling_itself(db):
    """cr_app may not write the reconciling outcome directly."""
    run, _, _, _ = started_v2(db)
    request_cancel(db.app, db.a.context, run.task_id)
    before = ledger_state(db, run)
    with pytest.raises(DBAPIError) as caught:
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text(
                    "UPDATE research_runs SET status='reconciling',lease_owner=NULL,"
                    "lease_until=NULL,error_code='model_result_unknown' WHERE id=:run"
                ),
                {"run": run.run_id},
            )
    assert caught.value.orig.sqlstate == "42501"
    assert ledger_state(db, run) == before


@pytest.mark.parametrize("cancel", [True, False], ids=["cancel", "lost-delivery"])
def test_dispatcher_waits_for_network_deadline_then_converges_started_control(db, cancel):
    run, _, _, permit = started_v2(db)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET lease_until=now()-interval '1 second' "
                "WHERE workspace_id=:workspace AND id=:run"
            ),
            {"workspace": db.a.w, "run": run.run_id},
        )
    if cancel:
        request_cancel(db.app, db.a.context, run.task_id)
    else:
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE research_outbox_events SET published_at=now() WHERE run_id=:r"),
                {"r": run.run_id},
            )

    assert converge_expired_controlled_runs(db.app, db.a.context) == 0
    remaining = permit.network_deadline.timestamp() - time.time()
    if remaining > 0:
        time.sleep(remaining + 0.05)

    assert converge_expired_controlled_runs(db.app, db.a.context) == 1
    state = ledger_state(db, run)
    assert state.operation_status == state.attempt_status == state.cost_status == "UNKNOWN"
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert converge_expired_controlled_runs(db.app, db.a.context) == 0


def test_unknown_operation_waits_for_a_concurrent_control_transaction(db):
    """A control write in flight on a second connection must not deadlock UNKNOWN.

    request_pause/request_cancel take research_tasks first, while the UNKNOWN
    writer locks tool_operations first and only reaches research_tasks last. Here
    a real second connection holding the task row in an open control transaction
    must make the UNKNOWN writer wait, then still converge to reconciling with the
    hold retained. A deadlock (40P01) or lock timeout (55P03) would raise instead.
    """
    run, _, _, permit = started_v2(db)
    peer = create_engine(
        db.app.url,
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": 3,
            "options": "-c statement_timeout=30000 -c timezone=UTC",
        },
        hide_parameters=True,
    )
    locked = threading.Event()
    release = threading.Event()
    hold_seconds = 0.5
    errors = []

    def in_flight_control():
        try:
            with peer.begin() as conn:
                require_application_role(conn)
                conn.execute(
                    text(
                        "SELECT set_config('cr.workspace_id', :workspace, true), "
                        "set_config('cr.actor_id', :actor, true)"
                    ),
                    {"workspace": str(db.a.w), "actor": str(db.a.u)},
                )
                # The first statement request_pause issues, held uncommitted.
                assert (
                    conn.execute(
                        text(
                            "UPDATE research_tasks SET pause_requested=true,"
                            "updated_at=now(),version=version+1 "
                            "WHERE workspace_id=:workspace AND id=:task "
                            "AND status='running'"
                        ),
                        {"workspace": db.a.w, "task": run.task_id},
                    ).rowcount
                    == 1
                )
                locked.set()
                release.wait(10)
        except BaseException as caught:  # re-raised as a failure below, never swallowed
            errors.append(caught)
            locked.set()

    writer = threading.Thread(target=in_flight_control, daemon=True)
    writer.start()
    timer = threading.Timer(hold_seconds, release.set)
    try:
        assert locked.wait(10), "the in-flight control never took the task row lock"
        timer.start()
        began = time.monotonic()
        unknown_operation(db.app, db.a.context, run.lease, permit, "model_result_unknown")
        waited = time.monotonic() - began
    finally:
        release.set()
        timer.cancel()
        writer.join(10)
        peer.dispose()

    assert not writer.is_alive()
    assert errors == []
    assert waited >= hold_seconds * 0.9, f"UNKNOWN did not wait for the control lock: {waited}"
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT pause_requested FROM research_tasks WHERE id=:task"),
                {"task": run.task_id},
            ).scalar_one()
            is True
        )
    state = ledger_state(db, run)
    assert state.operation_status == state.attempt_status == state.cost_status == "UNKNOWN"
    assert state.held_cost_micro > 0 and state.settled_cost_micro == 0
    assert state.blocked is True and state.publications == 0
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert state.lease_owner is None and state.lease_until is None

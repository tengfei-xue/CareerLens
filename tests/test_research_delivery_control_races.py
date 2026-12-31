"""Deterministic recovery/control ordering using distinct PostgreSQL sessions."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cr_core.research.tasks import (
    FencedRunError,
    claim_outbox,
    claim_run,
    create_task,
    get_task,
    request_cancel,
    request_pause,
    resume_task,
    schedule_expired_research_deliveries,
)
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import create_engine, event, text
from test_database import db as db

pytestmark = pytest.mark.integration


@pytest.fixture
def recovery_case(db):
    w, u = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text("INSERT INTO users(id,issuer,external_subject) VALUES (:u,'synthetic',:s)"),
            {"u": u, "s": str(u)},
        )
        conn.execute(text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic race')"), {"w": w})
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": w, "u": u},
        )
    identity = WorkspaceContext(w, u)
    task = create_task(db.app, identity, "synthetic recovery/control race")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run"
            ),
            {"run": task.run_id},
        )
    scanner = create_engine(db.app.url, pool_size=1, max_overflow=0, hide_parameters=True)
    controller = create_engine(db.app.url, pool_size=1, max_overflow=0, hide_parameters=True)
    try:
        with scanner.connect() as conn:
            scan_pid = conn.scalar(text("SELECT pg_backend_pid()"))
        with controller.connect() as conn:
            control_pid = conn.scalar(text("SELECT pg_backend_pid()"))
        assert scan_pid != control_pid
        yield identity, task, scanner, controller
    finally:
        scanner.dispose()
        controller.dispose()


def _deliveries(db, task):
    with db.owner.connect() as conn:
        return conn.execute(
            text(
                "SELECT delivery_no,attempts,published_at FROM research_outbox_events "
                "WHERE run_id=:run ORDER BY delivery_no"
            ),
            {"run": task.run_id},
        ).all()


@pytest.mark.parametrize("control", [request_pause, request_cancel])
def test_control_after_scanner_lock_prevents_claim_and_attempt_growth(db, recovery_case, control):
    identity, task, scanner, controller = recovery_case
    locked, release_scan, control_started = (threading.Event() for _ in range(3))
    control_pids = []
    with scanner.connect() as conn:
        scanner_pid = conn.scalar(text("SELECT pg_backend_pid()"))

    def hold_after_recheck(conn, cursor, statement, parameters, context, executemany):
        if "automatic_deliveries" in statement and "ORDER BY r.lease_until" not in statement:
            locked.set()
            assert release_scan.wait(10)

    def observe_control(conn, cursor, statement, parameters, context, executemany):
        if "FOR UPDATE OF t,r" in statement:
            control_pids.append(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
            control_started.set()

    event.listen(scanner, "before_cursor_execute", hold_after_recheck)
    event.listen(controller, "before_cursor_execute", observe_control)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            scan = pool.submit(schedule_expired_research_deliveries, scanner, identity)
            assert locked.wait(10)
            controlled = pool.submit(control, controller, identity, task.task_id)
            assert control_started.wait(10)
            deadline = time.monotonic() + 2
            with db.owner.connect() as conn:
                while not conn.scalar(
                    text("SELECT :scanner = ANY(pg_blocking_pids(:pid))"),
                    {"pid": control_pids[0], "scanner": scanner_pid},
                ):
                    assert time.monotonic() < deadline, "controller did not wait on scanner locks"
                    time.sleep(0.01)
            # PostgreSQL confirms the controller waits on the scanner's task/run locks.
            assert not controlled.done()
            release_scan.set()
            assert scan.result(timeout=10) == 1
            controlled.result(timeout=10)
    finally:
        release_scan.set()
        event.remove(scanner, "before_cursor_execute", hold_after_recheck)
        event.remove(controller, "before_cursor_execute", observe_control)
    before = _deliveries(db, task)
    assert [(row.delivery_no, row.attempts) for row in before] == [(0, 0), (1, 0)]
    assert claim_outbox(scanner, identity, "controlled-dispatcher") is None
    assert _deliveries(db, task) == before
    with pytest.raises(FencedRunError):
        claim_run(scanner, identity, task.run_id, "controlled-worker", expected_delivery_no=1)
    assert get_task(controller, identity, task.task_id)["status"] == (
        "paused" if control is request_pause else "cancelled"
    )


@pytest.mark.parametrize("resume_first", [True, False])
def test_manual_resume_and_discovered_scanner_do_not_append_duplicate_delivery(
    db, recovery_case, resume_first
):
    identity, task, scanner, controller = recovery_case
    discovered, release_scan = threading.Event(), threading.Event()

    def hold_before_lock(conn, cursor, statement, parameters, context, executemany):
        if "SELECT current_run_id FROM research_tasks" in statement:
            discovered.set()
            assert release_scan.wait(10)

    event.listen(scanner, "before_cursor_execute", hold_before_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            scan = pool.submit(schedule_expired_research_deliveries, scanner, identity)
            assert discovered.wait(10)
            request_pause(controller, identity, task.task_id)
            if resume_first:
                resume_task(controller, identity, task.task_id)
            release_scan.set()
            assert scan.result(timeout=10) == 0
            if not resume_first:
                resume_task(controller, identity, task.task_id)
    finally:
        release_scan.set()
        event.remove(scanner, "before_cursor_execute", hold_before_lock)
    assert [(row.delivery_no, row.attempts) for row in _deliveries(db, task)] == [(0, 0), (1, 0)]
    with db.owner.connect() as conn:
        events = conn.execute(
            text(
                "SELECT event_type,payload FROM research_task_events WHERE run_id=:run "
                "AND event_type IN ('resumed','research_delivery_scheduled') ORDER BY seq"
            ),
            {"run": task.run_id},
        ).all()
    assert [row.event_type for row in events] == ["research_delivery_scheduled", "resumed"]
    assert events[0].payload == events[1].payload
    recovery = get_task(controller, identity, task.task_id)["delivery_recovery"]
    assert recovery["attempts"] == 0
    with pytest.raises(FencedRunError):
        claim_run(scanner, identity, task.run_id, "old-message", expected_delivery_no=0)
    claim = claim_outbox(scanner, identity, "resumed-dispatcher")
    assert claim is not None and claim.delivery_no == 1
    assert claim_outbox(controller, identity, "other-dispatcher") is None


def test_two_dispatchers_claim_only_one_supplemental_delivery(db, recovery_case):
    identity, task, scanner, controller = recovery_case
    assert schedule_expired_research_deliveries(scanner, identity) == 1
    locked, release_claim = threading.Event(), threading.Event()

    def hold_claim_lock(conn, cursor, statement, parameters, context, executemany):
        if "ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED" in statement:
            locked.set()
            assert release_claim.wait(10)

    event.listen(scanner, "after_cursor_execute", hold_claim_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(claim_outbox, scanner, identity, "first-dispatcher")
            assert locked.wait(10)
            # First SELECT already holds the row lock; its transaction cannot commit.
            assert claim_outbox(controller, identity, "second-dispatcher") is None
            assert not first.done()
            release_claim.set()
            claim = first.result(timeout=10)
    finally:
        release_claim.set()
        event.remove(scanner, "after_cursor_execute", hold_claim_lock)
    assert claim is not None and claim.delivery_no == 1
    assert [(row.delivery_no, row.attempts) for row in _deliveries(db, task)] == [(0, 0), (1, 1)]

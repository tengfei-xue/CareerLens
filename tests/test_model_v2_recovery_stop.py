"""Independent recovery stop primitive, exercised against isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from cr_core.research.model_recovery import stop_model_publish_for_evidence
from cr_core.research.model_v2 import evidence_items, seal_evidence
from cr_core.research.tasks import FencedRunError, ResearchTaskError, claim_run, create_task
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import event, text
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_graph_adapter import prepare as prepare_operation
from test_model_v2_crash import expire_lease
from test_model_v2_publish_errors import invoke_publish, succeeded_unpublished_run
from test_model_v2_publish_lock_order import backend_pid, participant, wait_until
from test_model_v2_recovery import unknown_v2_run

pytestmark = pytest.mark.integration


def state(db, run):
    with db.owner.connect() as conn:
        return conn.execute(
            text("""SELECT to_jsonb(t),to_jsonb(r),
                (SELECT jsonb_agg(to_jsonb(e) ORDER BY seq)
                 FROM research_task_events e WHERE e.run_id=r.id)
                FROM research_tasks t JOIN research_runs r ON r.task_id=t.id
                WHERE r.id=:run"""),
            {"run": run.run_id},
        ).one()


def preserved(db, run):
    """Entire rows, including monetary counters, immutable bindings and timestamps."""
    tables = {
        "tool_operations": "run_id=:run",
        "tool_attempts": "operation_id IN (SELECT id FROM tool_operations WHERE run_id=:run)",
        "usage_ledger": "operation_id IN (SELECT id FROM tool_operations WHERE run_id=:run)",
        "model_run_budgets": "run_id=:run",
        "model_run_consents": "run_id=:run",
        "model_run_evidence_seals": "run_id=:run",
        "model_run_evidence_seal_items": "seal_id IN (SELECT id FROM model_run_evidence_seals WHERE run_id=:run)",
        "model_report_publications": "run_id=:run",
        "research_reports": "run_id=:run",
        "research_outbox_events": "run_id=:run",
        "model_budget_accounts": "id=:account",
    }
    with db.owner.connect() as conn:
        return {
            table: conn.scalar(
                text(
                    f"SELECT coalesce(jsonb_agg(v ORDER BY v::text),'[]'::jsonb) "
                    f"FROM (SELECT to_jsonb(x) v FROM {table} x WHERE {where}) s"
                ),
                {"run": run.run_id, "account": run.account_id},
            )
            for table, where in tables.items()
        }


def assert_denied(db, run, identity, lease, code, error_type=ResearchTaskError):
    before, ledger = state(db, run), preserved(db, run)
    with pytest.raises(error_type) as caught:
        stop_model_publish_for_evidence(db.app, identity, lease)
    assert caught.value.code == code
    assert state(db, run) == before
    assert preserved(db, run) == ledger


def test_stop_is_atomic_and_old_lease_cannot_stop_or_claim_again(db):
    run, prepared, transport = succeeded_unpublished_run(db)
    before, ledger = state(db, run), preserved(db, run)

    assert stop_model_publish_for_evidence(db.app, db.a.context, run.lease) is None

    task, current, events = state(db, run)
    assert task == {
        **before[0],
        "status": "retry_wait",
        "version": before[0]["version"] + 1,
        "updated_at": task["updated_at"],
    }
    assert current == {
        **before[1],
        "status": "retry_wait",
        "lease_owner": None,
        "lease_until": None,
        "finished_at": current["finished_at"],
        "error_code": "model_publish_evidence_unavailable",
    }
    assert current["finished_at"] is not None
    assert events[:-1] == before[2]
    assert events[-1]["event_type"] == "model_publish_blocked"
    assert events[-1]["seq"] == before[2][-1]["seq"] + 1
    assert events[-1]["payload"] == {
        "error_code": "model_publish_evidence_unavailable",
        "operation_id": str(prepared.operation_id),
    }
    assert preserved(db, run) == ledger
    assert transport.posts == 1  # Synthetic transport only; stop does no HTTP.
    assert_denied(db, run, db.a.context, run.lease, "run_fenced", FencedRunError)
    stopped = state(db, run)
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, run.run_id, "retry-wait-redelivery")
    assert state(db, run) == stopped
    assert preserved(db, run) == ledger


@pytest.mark.parametrize("invalid", ["expired", "fence", "worker", "run", "task"])
def test_invalid_lease_is_fenced_without_writes(db, invalid):
    run, _, _ = succeeded_unpublished_run(db)
    lease = run.lease
    if invalid == "expired":
        expire_lease(db, run.run_id)
    else:
        changes = {
            "fence": {"fencing_token": lease.fencing_token - 1},
            "worker": {"owner": "stale-worker"},
            "run": {"run_id": uuid4()},
            "task": {"task_id": uuid4()},
        }
        lease = replace(lease, **changes[invalid])
    assert_denied(db, run, db.a.context, lease, "run_fenced", FencedRunError)


@pytest.mark.parametrize("other", ["actor", "workspace"])
def test_other_identity_cannot_stop(db, other):
    run, _, _ = succeeded_unpublished_run(db)
    if other == "actor":
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) "
                    "VALUES (:id,:w,:u,'member')"
                ),
                {"id": uuid4(), "w": db.a.w, "u": db.b.u},
            )
        identity = WorkspaceContext(db.a.w, db.b.u)
        code, error_type = "task_not_found", ResearchTaskError
    else:
        identity = db.b.context
        code, error_type = "run_fenced", FencedRunError
    assert_denied(db, run, identity, run.lease, code, error_type)


@pytest.mark.parametrize(
    ("cancel", "pause", "code"),
    [(True, False, "task_cancelled"), (False, True, "task_paused"), (True, True, "task_cancelled")],
)
def test_control_flags_take_priority_without_writes(db, cancel, pause, code):
    run, _, _ = succeeded_unpublished_run(db)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_tasks SET cancel_requested=:cancel,pause_requested=:pause "
                "WHERE id=:task"
            ),
            {"cancel": cancel, "pause": pause, "task": run.task_id},
        )
    assert_denied(db, run, db.a.context, run.lease, code)


def test_prepared_operation_is_not_eligible(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepare_operation(db, run, items)
    assert_denied(db, run, db.a.context, run.lease, "model_publish_not_eligible")


def test_missing_operation_is_not_eligible(db):
    run = confirmed_run(db)
    assert_denied(db, run, db.a.context, run.lease, "model_publish_not_eligible")


def test_real_unknown_run_is_fenced_and_preserved(db):
    run, _ = unknown_v2_run(db)
    assert_denied(db, run, db.a.context, run.lease, "run_fenced", FencedRunError)


def test_published_run_is_fenced_and_preserved(db):
    run, prepared, _ = succeeded_unpublished_run(db)
    invoke_publish(db, run, prepared.operation_id)
    assert_denied(db, run, db.a.context, run.lease, "run_fenced", FencedRunError)


def test_legacy_run_is_not_eligible(db):
    from types import SimpleNamespace

    handle = create_task(db.app, db.a.context, "synthetic legacy stop negative")
    lease = claim_run(db.app, db.a.context, handle.run_id, "legacy-worker")
    run = SimpleNamespace(run_id=handle.run_id, account_id=uuid4())
    assert_denied(db, run, db.a.context, lease, "model_publish_not_eligible")


def test_event_insert_failure_rolls_back_both_state_updates(db):
    """Explicit SQLAlchemy fault injection, not an external service failure."""
    run, _, _ = succeeded_unpublished_run(db)
    before, ledger = state(db, run), preserved(db, run)
    observed = []

    def fail_blocked_event(conn, cursor, statement, parameters, context, executemany):
        if "INSERT INTO research_task_events" in statement and "model_publish_blocked" in statement:
            # Observe both earlier writes from this same uncommitted transaction.
            observed.append(
                tuple(
                    conn.execute(
                        text(
                            "SELECT t.status,r.status FROM research_tasks t "
                            "JOIN research_runs r ON r.task_id=t.id "
                            "WHERE r.id=:run"
                        ),
                        {"run": run.run_id},
                    ).one()
                )
            )
            raise RuntimeError("synthetic blocked event insert failure")

    event.listen(db.app, "before_cursor_execute", fail_blocked_event)
    try:
        with pytest.raises(RuntimeError, match="synthetic blocked event insert failure"):
            stop_model_publish_for_evidence(db.app, db.a.context, run.lease)
    finally:
        event.remove(db.app, "before_cursor_execute", fail_blocked_event)
    assert observed == [("retry_wait", "retry_wait")]
    assert state(db, run) == before
    assert preserved(db, run) == ledger


@pytest.mark.parametrize("locked_table", ["research_tasks", "research_runs"])
def test_lease_expiring_after_lock_wait_is_fenced(db, locked_table):
    """Server-observed blocking, with expiry later than the worker transaction start."""
    run, _, _ = succeeded_unpublished_run(db)
    engine = participant(db)
    pid = backend_pid(engine)
    holder_engine = participant(db)
    target = run.task_id if locked_table == "research_tasks" else run.run_id
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with workspace_session(holder_engine, db.a.context) as conn:
                holder = conn.scalar(text("SELECT pg_backend_pid()"))
                conn.execute(
                    text(f"SELECT id FROM {locked_table} WHERE id=:id FOR UPDATE"), {"id": target}
                )
                future = pool.submit(
                    stop_model_publish_for_evidence, engine, db.a.context, run.lease
                )

                def blocked():
                    if "pid" not in pid:
                        return False
                    with db.owner.connect() as observer:
                        return holder in observer.scalar(
                            text("SELECT pg_blocking_pids(:pid)"), {"pid": pid["pid"]}
                        )

                wait_until(blocked, message="stop worker never blocked on held row")
                expired = conn.scalar(
                    text(
                        "UPDATE research_runs SET lease_until=clock_timestamp() "
                        "WHERE id=:run RETURNING lease_until"
                    ),
                    {"run": run.run_id},
                )
                started = conn.scalar(
                    text("SELECT xact_start FROM pg_stat_activity WHERE pid=:pid"),
                    {"pid": pid["pid"]},
                )
                assert expired > started
                before, ledger = state(db, run), preserved(db, run)
            with pytest.raises(FencedRunError):
                future.result(timeout=30)
        # Snapshot before expiry UPDATE committed used the previous row, so compare
        # every field except the intentional lease expiry made by this test.
        after = state(db, run)
        assert after[0] == before[0] and after[2] == before[2]
        assert datetime.fromisoformat(after[1]["lease_until"]) == expired
        assert after[1] == {**before[1], "lease_until": after[1]["lease_until"]}
        assert preserved(db, run) == ledger
    finally:
        engine.dispose()
        holder_engine.dispose()

"""Fresh UNKNOWN classified during this run must project, never be masked by run_fenced.

The send in this run is what turns the operation UNKNOWN, so the authoritative
reconciling outcome is written by the same transaction that lost the result.
Only storage and the transport are doubles here: the ledger, the checkpoint saver
and its lease trigger are the production ones, so a checkpoint write after the
UNKNOWN commit really is rejected by migration 0009.
"""

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from cr_core.config import Settings
from cr_core.research import model_v2_runtime, workflow
from cr_core.research.generation import GenerationError
from cr_core.research.model_v2 import build_model_v2_graph, seal_evidence
from cr_core.research.model_v2_runtime import run_v2_once
from cr_core.research.tasks import (
    FencedRunError,
    ResearchTaskError,
    claim_run,
    request_cancel,
    request_pause,
    resume_task,
)
from cr_core.research.workflow import checkpoint_for
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_v2_recovery import unknown_v2_run

pytestmark = pytest.mark.integration


class EmptyGraph:
    """Checkpoint sink only; this unit never executes the business graph."""

    def get_state(self, config):
        return SimpleNamespace(values={}, next=())

    def invoke(self, state, config, **kwargs):
        return state

    def update_state(self, config, state, **kwargs):
        return None


class GraphBuilder:
    def compile(self, checkpointer):
        return EmptyGraph()


class FakeClient:
    def close(self):
        return None


class UnknownTransport:
    """The send commits START, then the response is lost: a fresh UNKNOWN."""

    def __init__(self):
        self.posts = 0

    async def send(self, payload, config):
        self.posts += 1
        raise GenerationError("model_timeout_unknown", outcome="unknown")


class RejectedTransport:
    """A definite rejection is not UNKNOWN and must keep its own error code."""

    def __init__(self):
        self.posts = 0

    async def send(self, payload, config):
        self.posts += 1
        raise GenerationError("model_output_rejected", outcome="rejected")


def settings_for(db):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )


def patch_storage(monkeypatch, db, transport):
    """Storage and transport doubles only; the saver stays whatever the test chose."""

    monkeypatch.setattr(workflow, "storage_client", lambda settings: FakeClient())
    monkeypatch.setattr(workflow, "SnapshotObjects", lambda client, bucket: object())
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", lambda: transport)
    monkeypatch.setattr(model_v2_runtime, "read_evidence", lambda *args, **kwargs: None)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))


def patch_boundary(monkeypatch, db, transport):
    """Storage, transport and a checkpoint sink double."""

    @contextmanager
    def fake_checkpoint_for(*args, **kwargs):
        yield object()

    monkeypatch.setattr(workflow, "checkpoint_for", fake_checkpoint_for)
    monkeypatch.setattr(workflow, "build_model_v2_graph", lambda: GraphBuilder())
    patch_storage(monkeypatch, db, transport)


def sealed_v2_run(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    return run


def run_state(db, run):
    with db.owner.connect() as conn:
        return conn.execute(
            text(
                "SELECT r.status AS run_status,t.status AS task_status,r.error_code,"
                "r.lease_owner,r.lease_until,o.status AS operation_status "
                "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
                "LEFT JOIN tool_operations o ON o.run_id=r.id "
                "AND o.operation_slot='report.generate.v1' "
                "WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()


def event_types(db, run):
    with db.owner.connect() as conn:
        return [
            row[0]
            for row in conn.execute(
                text("SELECT event_type FROM research_task_events WHERE run_id=:run ORDER BY seq"),
                {"run": run.run_id},
            )
        ]


def operation_id(db, run):
    with db.owner.connect() as conn:
        return conn.scalar(
            text("SELECT id FROM tool_operations WHERE run_id=:run"), {"run": run.run_id}
        )


def ledger_snapshot(db, run):
    """Operation/attempt/usage/budget/publication row for this run, if it exists."""
    with db.owner.connect() as conn:
        return conn.execute(
            text(
                "SELECT o.status AS operation_status,o.error_code AS operation_error,"
                "a.status AS attempt_status,a.attempt_no,a.error_code AS attempt_error,"
                "u.cost_status,u.held_cost_micro,u.settled_cost_micro,"
                "b.requests_committed,b.held_cost_micro AS budget_held,b.blocked,"
                "(SELECT count(*) FROM model_report_publications p WHERE p.run_id=o.run_id)"
                " AS publications,"
                "(SELECT count(*) FROM research_reports rr WHERE rr.run_id=o.run_id) AS reports,"
                "(SELECT count(*) FROM tool_attempts ta WHERE ta.operation_id=o.id)"
                " AS attempt_count "
                "FROM tool_operations o "
                "LEFT JOIN tool_attempts a ON a.operation_id=o.id AND a.attempt_no=1 "
                "LEFT JOIN usage_ledger u ON u.operation_id=o.id "
                "LEFT JOIN model_run_budgets b ON b.run_id=o.run_id "
                "WHERE o.run_id=:run AND o.operation_slot='report.generate.v1'"
            ),
            {"run": run.run_id},
        ).one_or_none()


def outbox_count(db, run):
    with db.owner.connect() as conn:
        return conn.scalar(
            text("SELECT count(*) FROM research_outbox_events WHERE run_id=:run"),
            {"run": run.run_id},
        )


def operation_count(db, run):
    with db.owner.connect() as conn:
        return conn.scalar(
            text("SELECT count(*) FROM tool_operations WHERE run_id=:run"), {"run": run.run_id}
        )


def forbidden(*args, **kwargs):
    pytest.fail("a committed UNKNOWN reached a send or storage boundary")


def checkpoint_step(db, run):
    config = {"configurable": {"thread_id": str(run.run_id), "checkpoint_ns": ""}}
    with checkpoint_for(settings_for(db), db.a.context, run.lease) as saver:
        graph = build_model_v2_graph().compile(checkpointer=saver)
        return graph.get_state(config).values.get("step_id")


def projection(db, run):
    return {
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "operation_id": str(operation_id(db, run)),
        "status": "reconciling",
        "error": "model_result_unknown",
    }


def test_fresh_unknown_projects_reconciling_instead_of_run_fenced(db, monkeypatch):
    run = sealed_v2_run(db)
    before_events = event_types(db, run)
    transport = UnknownTransport()
    patch_boundary(monkeypatch, db, transport)

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    # The authoritative UNKNOWN outcome is reported as reconciling, not as a
    # fencing failure and not as research success.
    assert result == projection(db, run)
    state = run_state(db, run)
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert state.operation_status == "UNKNOWN"
    assert state.lease_owner is state.lease_until is None
    # The UNKNOWN classification records its own ledger event, but no terminal
    # failure event: the stop is the classification itself.
    after_events = event_types(db, run)
    assert after_events[: len(before_events)] == before_events
    assert "model_operation_state" in after_events[len(before_events) :]
    assert not {"failed", "model_publish_blocked"} & set(after_events)
    assert transport.posts == 1


def test_fresh_unknown_checkpoint_fencing_failure_keeps_outcome(db, monkeypatch):
    """The real 0009 trigger rejects any post-UNKNOWN checkpoint; it must not mask it."""
    run = sealed_v2_run(db)
    before_outbox = outbox_count(db, run)
    transport = UnknownTransport()
    patch_storage(monkeypatch, db, transport)

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert result == projection(db, run)
    state = run_state(db, run)
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert state.operation_status == "UNKNOWN"
    assert state.lease_owner is state.lease_until is None

    ledger = ledger_snapshot(db, run)
    assert ledger.operation_status == ledger.attempt_status == ledger.cost_status == "UNKNOWN"
    assert ledger.attempt_no == ledger.attempt_count == 1
    # The hold is retained and never reverted or settled by the failure handling.
    assert ledger.held_cost_micro == ledger.budget_held > 0
    assert ledger.settled_cost_micro == 0
    assert ledger.requests_committed == 1 and ledger.blocked is True
    assert ledger.publications == ledger.reports == 0
    assert outbox_count(db, run) == before_outbox
    assert transport.posts == 1

    # The classification is never checkpointed: the last durable step is the send.
    assert checkpoint_step(db, run) == "invoke_model"


def test_control_after_committed_unknown_keeps_outcome(db, monkeypatch):
    """UNKNOWN commits first; a cancel lands before the worker returns."""
    run = sealed_v2_run(db)
    transport = UnknownTransport()
    patch_boundary(monkeypatch, db, transport)
    real_unknown = model_v2_runtime.unknown_operation

    def unknown_then_cancel(engine, identity, lease, permit, error_code):
        real_unknown(engine, identity, lease, permit, error_code)
        request_cancel(engine, identity, lease.task_id)

    monkeypatch.setattr(model_v2_runtime, "unknown_operation", unknown_then_cancel)

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    # The commit order decides: the recorded cancel must not hide the outcome.
    assert result == projection(db, run)
    state = run_state(db, run)
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert state.lease_owner is state.lease_until is None
    ledger = ledger_snapshot(db, run)
    assert ledger.operation_status == ledger.cost_status == "UNKNOWN"
    assert ledger.held_cost_micro == ledger.budget_held > 0
    assert ledger.settled_cost_micro == 0
    assert ledger.publications == ledger.reports == 0
    assert transport.posts == 1
    events = event_types(db, run)
    assert "cancel_requested" in events
    assert not {"cancelled", "paused", "failed"} & set(events)


def test_cancel_recorded_after_unknown_is_projected_without_side_effects(db, monkeypatch):
    """A redelivery of an UNKNOWN run that already recorded a cancel stays reconciling."""
    run, prepared = unknown_v2_run(db)
    request_cancel(db.app, db.a.context, run.task_id)
    before = ledger_snapshot(db, run)
    before_events = event_types(db, run)
    before_outbox = outbox_count(db, run)
    monkeypatch.setattr(workflow, "storage_client", forbidden)
    monkeypatch.setattr(workflow, "checkpoint_for", forbidden)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", forbidden)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert result == {
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "operation_id": str(prepared.operation_id),
        "status": "reconciling",
        "error": "model_result_unknown",
    }
    state = run_state(db, run)
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert state.lease_owner is state.lease_until is None
    # Nothing about the ledger, hold, attempt or budget changed.
    assert ledger_snapshot(db, run) == before
    assert outbox_count(db, run) == before_outbox
    assert event_types(db, run) == before_events
    # The recorded cancel can neither pause, retry nor reopen the run.
    with pytest.raises(ResearchTaskError, match="task_not_pausable"):
        request_pause(db.app, db.a.context, run.task_id)
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, run.run_id, "cancel-after-unknown")
    with pytest.raises(ResearchTaskError, match="task_not_resumable"):
        resume_task(db.app, db.a.context, run.task_id)
    assert ledger_snapshot(db, run) == before
    assert run_state(db, run).run_status == "reconciling"


@pytest.mark.parametrize(
    ("control", "error", "terminal"),
    ((request_cancel, "task_cancelled", "cancelled"), (request_pause, "task_paused", "paused")),
    ids=("cancel", "pause"),
)
def test_control_before_send_wins_without_model_post(db, monkeypatch, control, error, terminal):
    """Control commits first: its semantics win and no model request is sent."""
    run = sealed_v2_run(db)
    control(db.app, db.a.context, run.task_id)
    transport = UnknownTransport()
    patch_boundary(monkeypatch, db, transport)

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert result["error"] == error
    state = run_state(db, run)
    assert state.run_status == state.task_status == terminal
    assert state.error_code == error
    assert state.lease_owner is state.lease_until is None
    assert transport.posts == 0
    assert operation_count(db, run) == 0
    assert ledger_snapshot(db, run) is None
    events = event_types(db, run)
    # The control's own terminal event is the outcome; nothing was sent.
    assert terminal in events
    assert "model_operation_state" not in events


def test_pause_after_committed_unknown_is_refused_and_keeps_state(db):
    """A committed UNKNOWN can never be turned into paused/queued by a pause."""
    run, prepared = unknown_v2_run(db)
    before = ledger_snapshot(db, run)
    state = run_state(db, run)

    with pytest.raises(ResearchTaskError, match="task_not_pausable"):
        request_pause(db.app, db.a.context, run.task_id)

    assert ledger_snapshot(db, run) == before
    assert run_state(db, run) == state
    assert run_state(db, run).run_status == "reconciling"
    assert "pause_requested" not in event_types(db, run)
    assert prepared.operation_id is not None


def test_in_run_unknown_branch_never_writes_a_classification_checkpoint(db, monkeypatch):
    """The in-run UNKNOWN branch returns the ledger outcome before checkpointing.

    Reaching this branch means the entry projection read the ledger before the
    UNKNOWN commit and the in-run read saw it afterwards. Only that first read is
    forced to miss; the state is the real committed one, and the recorded
    callback is a plain list, so this pins that no classification step is
    attempted rather than that a real write was rejected.
    """
    run, prepared = unknown_v2_run(db)
    real_lookup = model_v2_runtime.existing_unknown_operation
    reads = []

    def miss_entry_read(*args):
        reads.append(1)
        return None if len(reads) == 1 else real_lookup(*args)

    monkeypatch.setattr(model_v2_runtime, "existing_unknown_operation", miss_entry_read)
    steps = []
    transport = UnknownTransport()

    result = asyncio.run(
        run_v2_once(
            db.app,
            db.a.context,
            run.lease,
            transport,
            checkpoint=lambda step, state: steps.append(step),
        )
    )

    assert len(reads) == 1
    assert result.status == "reconciling"
    assert result.error_code == "model_result_unknown"
    assert result.operation_id == prepared.operation_id
    assert "classify_unknown" not in steps
    assert transport.posts == 0


def test_fenced_finish_racing_a_late_unknown_still_projects_the_ledger(db, monkeypatch):
    """UNKNOWN committing between the first projection read and the finish wins.

    Only the first read is forced to miss, with the real function behind it, so
    the second read is a genuine read-only query against the real ledger. The
    finish is refused by a double because the race is otherwise timing
    dependent; the checkpoint lease trigger is not on this path.
    """
    run = sealed_v2_run(db)
    transport = UnknownTransport()
    patch_boundary(monkeypatch, db, transport)
    real_projection = workflow._unknown_projection
    reads = []

    def first_read_misses(*args):
        reads.append(1)
        return None if len(reads) == 1 else real_projection(*args)

    def refuse(*args, **kwargs):
        raise FencedRunError()

    monkeypatch.setattr(workflow, "_unknown_projection", first_read_misses)
    monkeypatch.setattr(workflow, "mark_run_finished", refuse)

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert len(reads) == 2
    assert result == projection(db, run)
    state = run_state(db, run)
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert transport.posts == 1


def test_committed_unknown_keeps_authority_over_real_checkpoint_and_finish(db, monkeypatch):
    """Real saver and real finish both lose to the committed UNKNOWN.

    Storage and the transport are doubles; the checkpoint saver is the production
    PostgresSaver. Runtime skips the post-UNKNOWN checkpoint write on this path, so
    the 0009 lease trigger is not exercised here. The first two projection reads
    are forced to miss so the run reaches the production mark_run_finished, which
    the ledger really refuses because the run is no longer running. That is a
    control-flow injection, not a fake ledger: the third read is a real query and
    the finish refusal is real.
    """
    run = sealed_v2_run(db)
    transport = UnknownTransport()
    patch_storage(monkeypatch, db, transport)
    attempts = []
    real_finish = workflow.mark_run_finished
    real_projection = workflow._unknown_projection
    reads = []

    def miss_twice(*args):
        reads.append(1)
        return None if len(reads) <= 2 else real_projection(*args)

    def record_finish(*args, **kwargs):
        attempts.append(args[3])
        return real_finish(*args, **kwargs)

    monkeypatch.setattr(workflow, "_unknown_projection", miss_twice)
    monkeypatch.setattr(workflow, "mark_run_finished", record_finish)

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert len(reads) == 3
    assert result == projection(db, run)
    # The production finish ran once, was fenced by the ledger, and was never
    # retried with a different status.
    assert attempts == ["failed"]
    state = run_state(db, run)
    assert state.run_status == state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert state.lease_owner is state.lease_until is None
    ledger = ledger_snapshot(db, run)
    assert ledger.operation_status == ledger.attempt_status == ledger.cost_status == "UNKNOWN"
    assert ledger.held_cost_micro == ledger.budget_held > 0
    assert ledger.settled_cost_micro == 0
    assert ledger.publications == ledger.reports == 0
    assert transport.posts == 1
    # The checkpoint stopped at the send: the classification was never written.
    assert checkpoint_step(db, run) == "invoke_model"


def test_unreadable_ledger_keeps_the_original_failure(db, monkeypatch):
    """The projection never replaces a real failure with its own read error."""
    run = sealed_v2_run(db)
    patch_boundary(monkeypatch, db, RejectedTransport())
    original = DBAPIError("SELECT 1", {}, Exception("ledger read failed"))
    monkeypatch.setattr(
        workflow,
        "existing_unknown_operation",
        lambda *args, **kwargs: (_ for _ in ()).throw(original),
    )

    with pytest.raises(DBAPIError) as caught:
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert caught.value is original


def test_ordinary_v2_failure_still_records_its_own_error_code(db, monkeypatch):
    """The projection must not swallow unrelated failures into reconciling."""
    run = sealed_v2_run(db)
    transport = RejectedTransport()
    patch_boundary(monkeypatch, db, transport)

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert result["error"] == "model_output_rejected"
    state = run_state(db, run)
    assert state.run_status == state.task_status == "failed"
    assert state.error_code == "model_output_rejected"
    assert state.operation_status == "FAILED"

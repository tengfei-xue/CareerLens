"""R1/UNKNOWN recovery-denial boundary at the production workflow entry (real PostgreSQL).

R1 must stay recoverable: a revocation discovered while re-reading the seal is not a
terminal failure when the run already holds a SUCCEEDED model result. read_evidence is
the real function; only storage/checkpoint are doubles.
"""

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from cr_core.config import Settings
from cr_core.research import cli, workflow
from cr_core.research.model_resume import resume_model_publish
from cr_core.research.model_v2 import evidence_items, seal_evidence
from cr_core.research.model_v2_runtime import run_v2_once
from cr_core.research.tasks import (
    FencedRunError,
    ResearchTaskError,
    claim_run,
    dispatch_one,
    request_cancel,
    request_pause,
)
from cr_core.sources.snapshot import SourceError
from sqlalchemy import text
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_graph_adapter import prepare as prepare_operation
from test_model_v2_crash import expire_lease
from test_model_v2_publish_errors import publish_state, succeeded_unpublished_run
from test_model_v2_publish_race import sealed_source
from test_model_v2_recovery import reconciling_state, unknown_v2_run
from test_model_v2_runtime import StaticTransport

pytestmark = pytest.mark.integration


class EmptyGraph:
    """Checkpoint sink only: this unit never executes the graph."""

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


class RiggedObjects:
    """Record every object read; either forbid it or raise a chosen SourceError."""

    def __init__(self, load_code=None):
        self.load_code = load_code
        self.calls = []

    def load(self, identity, reference):
        self.calls.append(reference)
        if self.load_code is None:
            raise AssertionError("objects.load must not be reached: DB authorization precedes it")
        raise SourceError(self.load_code)


def settings_for(db):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )


def patch_boundary(monkeypatch, db, load_code=None):
    """Storage/checkpoint doubles only; read_evidence stays the production function."""
    objects = RiggedObjects(load_code)

    @contextmanager
    def fake_checkpoint_for(*args, **kwargs):
        yield object()

    monkeypatch.setattr(workflow, "checkpoint_for", fake_checkpoint_for)
    monkeypatch.setattr(workflow, "build_model_v2_graph", lambda: GraphBuilder())
    monkeypatch.setattr(workflow, "storage_client", lambda settings: FakeClient())
    monkeypatch.setattr(workflow, "SnapshotObjects", lambda client, bucket: objects)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))
    return objects


def set_source_status(db, source_id, status):
    with db.owner.begin() as conn:
        assert (
            conn.execute(
                text("UPDATE sources SET status=:status WHERE id=:source"),
                {"status": status, "source": source_id},
            ).rowcount
            == 1
        )


def run_state(db, run):
    with db.owner.connect() as conn:
        return conn.execute(
            text(
                "SELECT r.status AS run_status,t.status AS task_status,r.error_code,"
                "r.lease_owner,r.lease_until,r.fencing_token "
                "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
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


def ledger_state(db, run):
    """Operation/usage snapshot that also works before the first model attempt."""
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT o.status,u.cost_status,u.held_cost_micro,u.settled_cost_micro,"
                    "(SELECT count(*) FROM model_report_publications p WHERE p.run_id=o.run_id) "
                    "FROM tool_operations o "
                    "LEFT JOIN usage_ledger u ON u.operation_id=o.id "
                    "WHERE o.run_id=:run AND o.operation_slot='report.generate.v1'"
                ),
                {"run": run.run_id},
            ).one()
        )


def report_counts(db, run):
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM research_reports WHERE run_id=:run),"
                    "(SELECT count(*) FROM model_report_publications WHERE run_id=:run),"
                    "(SELECT count(*) FROM tool_attempts a JOIN tool_operations o "
                    "ON o.id=a.operation_id WHERE o.run_id=:run)"
                ),
                {"run": run.run_id},
            ).one()
        )


def test_succeeded_run_evidence_denial_stops_for_explicit_recovery(db, monkeypatch, capsys):
    """R1: real evidence denial moves only an unpublished SUCCEEDED v2 run to retry_wait."""
    run, prepared, transport = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    before_ledger = publish_state(db, run)
    before_state = run_state(db, run)
    before_events = event_types(db, run)
    assert before_ledger[0] == "SUCCEEDED" and before_ledger[4] == 0
    assert before_state.run_status == before_state.task_status == "running"
    assert report_counts(db, run) == (0, 0, 1)

    objects = patch_boundary(monkeypatch, db)
    set_source_status(db, source_id, "disabled")
    with pytest.raises(SourceError) as caught:
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert caught.value.code == "evidence_unavailable"
    assert objects.calls == []
    assert transport.posts == 1

    # The SUCCEEDED result remains intact; only the explicit stop transition/event is added.
    stopped = run_state(db, run)
    assert stopped.run_status == stopped.task_status == "retry_wait"
    assert stopped.lease_owner is stopped.lease_until is None
    assert stopped.error_code == "model_publish_evidence_unavailable"
    assert stopped.fencing_token == before_state.fencing_token
    assert event_types(db, run) == [*before_events, "model_publish_blocked"]
    assert publish_state(db, run) == before_ledger
    assert report_counts(db, run) == (0, 0, 1)

    # Submit the initial message through the real dispatcher to a local sink (no broker).
    initial = []
    assert dispatch_one(db.app, db.a.context, initial.append, owner="r1-integration-dispatch")
    assert len(initial[0]) == 5
    # D2 recovery dispatch after source restoration claims the same run/result.
    set_source_status(db, source_id, "active")
    monkeypatch.setattr(cli, "_identity", lambda: db.a.context)
    monkeypatch.setattr(cli, "get_settings", lambda: settings_for(db))
    monkeypatch.setattr(cli, "create_db_engine", lambda _: db.app)
    original_resume = cli.resume_task
    lost = {"once": True}

    def lose_response(*args, **kwargs):
        original_resume(*args, **kwargs)
        if lost["once"]:
            lost["once"] = False
            raise RuntimeError("synthetic CLI response loss after commit")

    monkeypatch.setattr(cli, "resume_task", lose_response)
    assert cli.main(["resume", str(run.task_id)]) == 1
    assert "resume_key_required" in capsys.readouterr().err
    assert run_state(db, run).run_status == "retry_wait"
    args = ["resume", str(run.task_id), "--resume-key", "stable-r1-test-key"]
    assert cli.main(args) == 1
    assert "research_cli_failed" in capsys.readouterr().err
    monkeypatch.setattr(cli, "resume_task", original_resume)
    assert cli.main(args) == 0
    assert '"resumed":true' in capsys.readouterr().out
    dispatched = resume_model_publish(
        db.app, db.a.context, run.task_id, run.run_id, "stable-r1-test-key"
    )
    assert dispatched["resume_no"] == 1
    sent = []
    assert dispatch_one(db.app, db.a.context, sent.append, owner="r1-integration-dispatch")
    assert sent[0]["resume_no"] == 1 and len(sent[0]) == 6
    recovered = claim_run(
        db.app, db.a.context, run.run_id, "r1-recovery-worker", expected_resume_no=1
    )
    assert recovered.fencing_token > before_state.fencing_token
    retry = StaticTransport("unused")
    result = asyncio.run(run_v2_once(db.app, db.a.context, recovered, retry, objects=None))

    assert result.status == "succeeded"
    assert result.operation_id == prepared.operation_id
    # objects=None keeps this at the SQL/synthetic-storage boundary: no model call.
    assert retry.posts == 0
    after_ledger = publish_state(db, run)
    assert after_ledger[:4] == before_ledger[:4]
    assert after_ledger[4] == 1
    assert report_counts(db, run) == (1, 1, 1)
    assert run_state(db, run).run_status == "succeeded"
    assert transport.posts == 1


def test_real_account_revocation_stops_for_explicit_recovery(db, monkeypatch):
    """Real SQL account revocation; object rereads/checkpoints are explicit doubles."""
    from sqlalchemy.exc import DBAPIError
    from test_model_v2_publish_workflow import patch_boundary as patch_publish_boundary

    run, prepared, transport = succeeded_unpublished_run(db)
    before = publish_state(db, run)
    patch_publish_boundary(monkeypatch, db)
    # Supported one-way maintenance revocation; no immutable consent edits.
    with db.owner.begin() as conn:
        assert (
            conn.execute(
                text(
                    "UPDATE model_budget_accounts SET enabled=false,version=version+1 WHERE id=:account"
                ),
                {"account": run.account_id},
            ).rowcount
            == 1
        )
    with pytest.raises(DBAPIError) as caught:
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert caught.value.orig.sqlstate == "42501"
    assert caught.value.orig.diag.message_primary == "model publish authorization denied"
    assert transport.posts == 1
    stopped = run_state(db, run)
    assert stopped.run_status == stopped.task_status == "retry_wait"
    assert stopped.error_code == "model_publish_evidence_unavailable"
    assert publish_state(db, run) == before
    assert prepared.operation_id is not None


def test_prepared_operation_denial_still_fails_the_run(db, monkeypatch):
    """Only a SUCCEEDED result is protected; a PREPARED operation keeps the old branch."""
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepared = prepare_operation(db, run, items)
    before_ledger = ledger_state(db, run)
    before_events = event_types(db, run)
    assert before_ledger[0] == "PREPARED"
    # PREPARED has no usage row yet; only the publication count is meaningful here.
    assert before_ledger[4] == 0

    objects = patch_boundary(monkeypatch, db)
    set_source_status(db, source.refs[0].source_id, "disabled")

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert result == {
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "error": "evidence_unavailable",
    }
    assert objects.calls == []
    after_state = run_state(db, run)
    assert after_state.run_status == after_state.task_status == "failed"
    assert after_state.error_code == "evidence_unavailable"
    assert after_state.lease_owner is None and after_state.lease_until is None
    assert event_types(db, run) == [*before_events, "failed"]
    assert ledger_state(db, run) == before_ledger
    assert report_counts(db, run) == (0, 0, 0)
    assert prepared.operation_id is not None


def test_other_source_error_is_not_preserved(db, monkeypatch):
    """Fault injection only: a mismatched code must not borrow the SUCCEEDED exemption."""
    run, prepared, transport = succeeded_unpublished_run(db)
    before_ledger = publish_state(db, run)
    before_events = event_types(db, run)

    objects = patch_boundary(monkeypatch, db, load_code="evidence_version_mismatch")

    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    assert result == {
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "error": "evidence_version_mismatch",
    }
    # The object read was reached: this is an injected code, not real byte tampering.
    assert len(objects.calls) == 1
    assert transport.posts == 1
    after_state = run_state(db, run)
    assert after_state.run_status == after_state.task_status == "failed"
    assert after_state.error_code == "evidence_version_mismatch"
    assert event_types(db, run) == [*before_events, "failed"]
    assert publish_state(db, run) == before_ledger
    assert report_counts(db, run) == (0, 0, 1)
    assert prepared.operation_id is not None


def test_unknown_run_evidence_denial_keeps_reconciling_state(db, monkeypatch):
    """UNKNOWN: seal re-read denial must not be written over the reconciling outcome."""
    run, prepared = unknown_v2_run(db)
    _, source_id = sealed_source(db, run)
    before = reconciling_state(db, run)
    assert before[0] == before[1] == "reconciling"
    assert before[2] == "model_result_unknown"
    assert before[3] is None and before[4] is None
    assert before[6] == before[8] == "UNKNOWN"
    before_ledger = publish_state(db, run)
    before_events = event_types(db, run)
    assert before_ledger[0] == "UNKNOWN"

    objects = patch_boundary(monkeypatch, db)
    set_source_status(db, source_id, "disabled")

    # Existing UNKNOWN must project before any source/object/checkpoint side effects.
    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert result == {
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "operation_id": str(prepared.operation_id),
        "status": "reconciling",
        "error": "model_result_unknown",
    }

    assert objects.calls == []
    # The authoritative UNKNOWN/reconciling outcome survives unchanged: no overwrite,
    # no new event, no new attempt, no repost.
    assert reconciling_state(db, run) == before
    assert event_types(db, run) == before_events
    assert publish_state(db, run) == before_ledger
    assert report_counts(db, run) == (0, 0, 1)

    # Viewing the outcome does not grant a new lease or enable recovery.
    with pytest.raises(ResearchTaskError, match="model_result_unknown"):
        claim_run(db.app, db.a.context, run.run_id, "unknown-after-restore")
    assert reconciling_state(db, run) == before
    assert prepared.operation_id is not None


@pytest.mark.parametrize("boundary", ["source", "publish"])
@pytest.mark.parametrize("controls", [("pause",), ("cancel",), ("pause", "cancel")])
def test_control_arriving_at_stop_takes_precedence(db, monkeypatch, boundary, controls):
    """Scheduling injection at stop entry; requests and DB transitions are real."""
    from test_model_v2_publish_workflow import patch_boundary as patch_publish_boundary

    run, _, transport = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    before = publish_state(db, run)
    if boundary == "source":
        patch_boundary(monkeypatch, db)
    else:
        patch_publish_boundary(monkeypatch, db)
    set_source_status(db, source_id, "disabled")
    real_stop = workflow.stop_model_publish_for_evidence

    def stop_after_control(*args):
        for control in controls:
            action = request_cancel if control == "cancel" else request_pause
            action(db.app, db.a.context, run.task_id)
        return real_stop(*args)

    monkeypatch.setattr(workflow, "stop_model_publish_for_evidence", stop_after_control)
    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    expected = "task_cancelled" if "cancel" in controls else "task_paused"
    assert result["error"] == expected
    state = run_state(db, run)
    assert (
        state.run_status == state.task_status == ("cancelled" if "cancel" in controls else "paused")
    )
    assert state.lease_owner is state.lease_until is None
    assert "model_publish_blocked" not in event_types(db, run)
    assert publish_state(db, run) == before
    assert transport.posts == 1 and report_counts(db, run) == (0, 0, 1)


def test_resumed_run_stops_again_when_evidence_remains_disabled(db, monkeypatch):
    run, _, transport = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    patch_boundary(monkeypatch, db)
    set_source_status(db, source_id, "disabled")
    before = publish_state(db, run)
    with pytest.raises(SourceError, match="evidence_unavailable"):
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    resume_model_publish(db.app, db.a.context, run.task_id, run.run_id, "still-disabled")
    lease = claim_run(db.app, db.a.context, run.run_id, "second-denial", expected_resume_no=1)
    with pytest.raises(SourceError, match="evidence_unavailable"):
        workflow.execute_claimed_run(db.app, db.a.context, lease)
    state = run_state(db, run)
    assert state.run_status == state.task_status == "retry_wait"
    assert state.lease_owner is state.lease_until is None
    assert event_types(db, run).count("model_publish_blocked") == 2
    assert publish_state(db, run) == before
    assert transport.posts == 1 and report_counts(db, run) == (0, 0, 1)


@pytest.mark.parametrize(
    ("message", "sqlstate"),
    [("model publish evidence unavailable", "23514"), ("other denial", "42501")],
)
def test_unrelated_database_errors_do_not_stop(db, monkeypatch, message, sqlstate):
    """Explicit synthetic DB exception injection tests the exact classifier only."""
    import psycopg
    from sqlalchemy.exc import DBAPIError

    run, _, _ = succeeded_unpublished_run(db)
    before, events = run_state(db, run), event_types(db, run)
    # A diagnostic-bearing driver exception from a test-only DO statement.
    with pytest.raises(DBAPIError) as caught:
        with db.owner.connect() as conn:
            conn.execute(
                text(
                    "DO $$ BEGIN RAISE EXCEPTION '"
                    + message
                    + "' USING ERRCODE='"
                    + sqlstate
                    + "'; END $$"
                )
            )
    denial = caught.value
    assert isinstance(denial.orig, psycopg.Error)

    def raise_denial(*args):
        raise denial

    monkeypatch.setattr(workflow, "_execute_model_v2_claimed_run", raise_denial)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))
    with pytest.raises(DBAPIError) as propagated:
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert propagated.value is denial
    assert run_state(db, run) == before
    assert event_types(db, run) == events


def test_cancel_between_stop_decision_and_finish_is_returned(db, monkeypatch):
    """Inject cancel after stop has chosen pause, before the real finish lock."""
    run, _, transport = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    patch_boundary(monkeypatch, db)
    set_source_status(db, source_id, "disabled")
    before = publish_state(db, run)
    request_pause(db.app, db.a.context, run.task_id)
    real_finish = workflow.mark_run_finished

    def cancel_then_finish(*args):
        request_cancel(db.app, db.a.context, run.task_id)
        return real_finish(*args)

    monkeypatch.setattr(workflow, "mark_run_finished", cancel_then_finish)
    result = workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert run_state(db, run).run_status == "cancelled"
    assert result["error"] == "task_cancelled"
    assert publish_state(db, run) == before
    assert transport.posts == 1


def test_crashed_finalize_window_stops_when_recovered_lease_finds_revoked_evidence(db, monkeypatch):
    """R1 across a real crash window: the recovering lease must stop, not publish.

    The model result is already SUCCEEDED and unpublished when the worker dies
    before publishing; the lease expires and a *new* owner/fence claims the run
    through the production entry. Evidence was revoked meanwhile, so the
    recovery must stop for explicit recovery instead of succeeding or failing.
    """

    run, _, transport = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    before_ledger = publish_state(db, run)
    before_state = run_state(db, run)
    before_events = event_types(db, run)
    assert before_ledger[0] == "SUCCEEDED" and before_ledger[4] == 0
    assert before_state.run_status == before_state.task_status == "running"
    assert report_counts(db, run) == (0, 0, 1)

    # The worker died before publishing: its lease is abandoned, not released.
    expire_lease(db, run.run_id)
    recovered = claim_run(db.app, db.a.context, run.run_id, "stop-crash-recovery")
    assert recovered.owner != run.lease.owner
    assert recovered.fencing_token > before_state.fencing_token
    # claim_run appends its own event; the stop must add exactly one more.
    reclaimed_events = event_types(db, run)
    assert reclaimed_events == [*before_events, "running"]

    objects = patch_boundary(monkeypatch, db)
    set_source_status(db, source_id, "disabled")
    with pytest.raises(SourceError) as caught:
        workflow.execute_claimed_run(db.app, db.a.context, recovered)
    assert caught.value.code == "evidence_unavailable"
    assert objects.calls == []
    assert transport.posts == 1

    stopped = run_state(db, run)
    assert stopped.run_status == stopped.task_status == "retry_wait"
    assert stopped.lease_owner is stopped.lease_until is None
    assert stopped.error_code == "model_publish_evidence_unavailable"
    assert stopped.fencing_token == recovered.fencing_token
    assert event_types(db, run) == [*reclaimed_events, "model_publish_blocked"]
    assert publish_state(db, run) == before_ledger
    assert report_counts(db, run) == (0, 0, 1)

    # The dead worker's lease cannot write anything after the stop.
    with pytest.raises(FencedRunError):
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert run_state(db, run) == stopped
    assert event_types(db, run) == [*reclaimed_events, "model_publish_blocked"]
    assert publish_state(db, run) == before_ledger
    assert report_counts(db, run) == (0, 0, 1)


def test_transient_blob_read_after_a_successful_call_can_publish_without_another_post(
    db, monkeypatch
):
    run, prepared, transport = succeeded_unpublished_run(db)
    before = publish_state(db, run)
    objects = patch_boundary(monkeypatch, db, load_code="object_read_unavailable")
    with pytest.raises(SourceError, match="object_read_unavailable"):
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)
    assert len(objects.calls) == 1 and run_state(db, run).task_status == "retry_wait"
    assert publish_state(db, run) == before
    resume_model_publish(db.app, db.a.context, run.task_id, run.run_id, "retry-temporary-storage")
    lease = claim_run(db.app, db.a.context, run.run_id, "resumed-worker", expected_resume_no=1)
    result = asyncio.run(run_v2_once(db.app, db.a.context, lease, transport))
    assert result.status == "succeeded" and result.operation_id == prepared.operation_id
    assert transport.posts == 1

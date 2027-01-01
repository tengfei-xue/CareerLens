"""Worker recovery checks that preserve an existing evidence seal."""

import asyncio
import time
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from cr_core.research import model_v2_runtime, workflow
from cr_core.research.ledger_coordinator import start_operation, unknown_operation
from cr_core.research.model_planning import ModelPlanSnapshot, model_plan_digest
from cr_core.research.model_v2 import checkpoint_state, evidence_items, seal_evidence
from cr_core.research.model_v2_runtime import (
    V2ExecutionResult,
    _prepare,
    execute_v2_once,
    restore_from_seal,
    run_v2_once,
    sealed_evidence_id,
)
from cr_core.research.tasks import (
    FencedRunError,
    ResearchTaskError,
    claim_run,
    fail_expired_run,
    renew_lease,
)
from cr_core.tenancy import workspace_session
from pg_commit_ack_loss_proxy import PgCommitAckLossProxy
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_graph_adapter import prepare as prepare_operation
from test_model_v2_crash import (
    CountingTransport,
    expire_lease,
    report_children,
    started_crash_run,
    wait_for_network_deadline,
)
from test_model_v2_runtime import StaticTransport

pytestmark = pytest.mark.integration


def test_worker_reuses_seal_when_checkpoint_is_missing(monkeypatch, db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_id = seal_evidence(db.app, db.a.context, run.lease, source.refs)

    class EmptyGraph:
        def get_state(self, config):
            return SimpleNamespace(values={}, next=())

    class GraphBuilder:
        def compile(self, checkpointer):
            return EmptyGraph()

    @contextmanager
    def fake_checkpoint_for(*args, **kwargs):
        yield object()

    async def fake_run_v2_once(engine, identity, lease, transport, **kwargs):
        # The worker hands the runtime a lazily invoked `collect` callback plus the
        # object store; `references` is optional and is not passed on this path.
        assert kwargs["objects"] is not None
        assert callable(kwargs["collect"])
        # The evidence comes from the committed seal, not from a re-acquisition:
        # recovering it must never call the failing `acquire_markdown`.
        seal = sealed_evidence_id(engine, identity, lease.run_id)
        assert seal is not None
        sealed = restore_from_seal(engine, identity, seal, None)
        assert {ref.chunk_id for ref in sealed} == {source.refs[0].chunk_id}
        return V2ExecutionResult(None, None, "reconciling", "model_result_unknown")

    monkeypatch.setattr(workflow, "checkpoint_for", fake_checkpoint_for)
    monkeypatch.setattr(workflow, "build_model_v2_graph", lambda: GraphBuilder())

    class FakeClient:
        def close(self):
            return None

    monkeypatch.setattr(workflow, "storage_client", lambda settings: FakeClient())
    monkeypatch.setattr(workflow, "SnapshotObjects", lambda client, bucket: object())
    monkeypatch.setattr(model_v2_runtime, "read_evidence", lambda *args, **kwargs: None)
    monkeypatch.setattr(workflow, "run_v2_once", fake_run_v2_once)
    monkeypatch.setattr(
        workflow,
        "acquire_markdown",
        lambda *args, **kwargs: pytest.fail("sealed evidence must not be reacquired"),
    )

    result = workflow._execute_model_v2_claimed_run(
        db.app,
        db.a.context,
        run.lease,
        SimpleNamespace(minio_bucket="synthetic"),
    )

    assert result["status"] == "reconciling"
    assert result["error"] == "model_result_unknown"
    assert seal_id is not None


def test_expired_started_v2_run_becomes_unknown_without_worker_lost(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    _, items = evidence_items(db.app, db.a.context, source.refs)
    prepared = prepare_operation(db, run, items)
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)

    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE id=:run"
            ),
            {"run": run.run_id},
        )

    time.sleep(31)
    assert fail_expired_run(db.app, db.a.context, run.run_id) is True
    with db.owner.connect() as conn:
        state = conn.execute(
            text(
                "SELECT r.status AS run_status,t.status AS task_status,r.error_code,"
                "o.status AS operation_status,a.attempt_no,m.held_cost_micro "
                "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
                "JOIN tool_operations o ON o.run_id=r.id "
                "JOIN tool_attempts a ON a.operation_id=o.id "
                "JOIN model_budget_accounts m ON m.id=o.account_id "
                "WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()

    assert state.run_status == "reconciling"
    assert state.task_status == "reconciling"
    assert state.error_code == "model_result_unknown"
    assert state.operation_status == "UNKNOWN"
    assert state.attempt_no == 1
    assert state.held_cost_micro > 0


def test_worker_rejects_checkpoint_with_mismatched_plan_binding(monkeypatch, db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    seal_id = seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    invalid = checkpoint_state(
        workspace_id=str(db.a.w),
        task_id=str(run.task_id),
        run_id=str(run.run_id),
        plan_revision=snapshot.plan.revision,
        plan_digest="0" * 64,
        source_version_ids=[str(source.refs[0].source_version_id)],
        evidence_set_id=str(seal_id),
        evidence_chunk_ids=[str(source.refs[0].chunk_id)],
        step_id="seal_evidence",
    )

    class ExistingGraph:
        def get_state(self, config):
            return SimpleNamespace(values=invalid, next=("validate_checkpoint",))

    class GraphBuilder:
        def compile(self, checkpointer):
            return ExistingGraph()

    @contextmanager
    def fake_checkpoint_for(*args, **kwargs):
        yield object()

    class FakeClient:
        def close(self):
            return None

    monkeypatch.setattr(workflow, "checkpoint_for", fake_checkpoint_for)
    monkeypatch.setattr(workflow, "build_model_v2_graph", lambda: GraphBuilder())
    monkeypatch.setattr(workflow, "storage_client", lambda settings: FakeClient())
    monkeypatch.setattr(workflow, "SnapshotObjects", lambda client, bucket: object())

    with pytest.raises(ResearchTaskError, match="model_checkpoint_incompatible"):
        workflow._execute_model_v2_claimed_run(
            db.app,
            db.a.context,
            run.lease,
            SimpleNamespace(minio_bucket="synthetic"),
        )


@pytest.mark.parametrize(
    "binding", ["seal", "source", "chunk", "chunk_order", "operation", "report"]
)
def test_worker_rejects_checkpoint_seal_mismatch(monkeypatch, db, binding):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0], chunks=2)
    seal_id = seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    invalid = checkpoint_state(
        workspace_id=str(db.a.w),
        task_id=str(run.task_id),
        run_id=str(run.run_id),
        plan_revision=snapshot.plan.revision,
        plan_digest=model_plan_digest(snapshot),
        source_version_ids=[str(source.refs[0].source_version_id)],
        evidence_set_id=str(seal_id),
        evidence_chunk_ids=[str(ref.chunk_id) for ref in source.refs],
        step_id="seal_evidence",
    )
    if binding == "seal":
        invalid["evidence_set_id"] = str(uuid4())
    elif binding == "source":
        invalid["source_version_ids"] = [str(uuid4())]
    elif binding == "chunk":
        invalid["evidence_chunk_ids"] = [str(uuid4())]
    elif binding == "chunk_order":
        invalid["evidence_chunk_ids"].reverse()
    elif binding == "operation":
        invalid["model_operation_id"] = invalid["result_operation_id"] = str(uuid4())
    else:
        invalid["report_id"] = str(uuid4())

    class ExistingGraph:
        def get_state(self, config):
            return SimpleNamespace(values=invalid, next=("validate_checkpoint",))

    class GraphBuilder:
        def compile(self, checkpointer):
            return ExistingGraph()

    @contextmanager
    def fake_checkpoint_for(*args, **kwargs):
        yield object()

    class FakeClient:
        def close(self):
            return None

    monkeypatch.setattr(workflow, "checkpoint_for", fake_checkpoint_for)
    monkeypatch.setattr(workflow, "build_model_v2_graph", lambda: GraphBuilder())
    monkeypatch.setattr(workflow, "storage_client", lambda settings: FakeClient())
    monkeypatch.setattr(workflow, "SnapshotObjects", lambda client, bucket: object())
    monkeypatch.setattr(
        workflow, "acquire_markdown", lambda *args, **kwargs: pytest.fail("mismatch must stop")
    )
    monkeypatch.setattr(
        model_v2_runtime,
        "read_evidence",
        lambda *args, **kwargs: pytest.fail("mismatched checkpoint reached object read"),
    )

    with pytest.raises(ResearchTaskError, match="model_checkpoint_incompatible"):
        workflow._execute_model_v2_claimed_run(
            db.app,
            db.a.context,
            run.lease,
            SimpleNamespace(minio_bucket="synthetic"),
        )


def unknown_v2_run(db):
    """Drive the production UNKNOWN entry so run/task become reconciling."""
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    _, items = evidence_items(db.app, db.a.context, source.refs)
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    prepared = prepare_operation(db, run, items)
    permit = start_operation(
        db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared
    )
    unknown_operation(db.app, db.a.context, run.lease, permit, "model_result_unknown")
    return run, prepared


def reconciling_state(db, run):
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT r.status,t.status,r.error_code,r.lease_owner,r.lease_until,"
                    "r.fencing_token,o.status,o.error_code,a.status,a.attempt_no,"
                    "u.cost_status,u.held_cost_micro "
                    "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
                    "JOIN tool_operations o ON o.run_id=r.id "
                    "JOIN tool_attempts a ON a.operation_id=o.id AND a.attempt_no=1 "
                    "JOIN usage_ledger u ON u.operation_id=o.id WHERE r.id=:run"
                ),
                {"run": run.run_id},
            ).one()
        )


def test_claim_refuses_unknown_reconciling_run_and_keeps_state(db):
    run, prepared = unknown_v2_run(db)
    before = reconciling_state(db, run)
    assert before[0] == before[1] == "reconciling"
    assert before[2] == "model_result_unknown"
    assert before[3] is None and before[4] is None
    assert before[6] == before[8] == "UNKNOWN"
    assert before[10] == "UNKNOWN" and before[11] > 0

    # The production redelivery entry must be refused repeatedly: no new lease,
    # no fence bump, no state reopen and no ledger change.
    for attempt in range(2):
        with pytest.raises(ResearchTaskError, match="model_result_unknown"):
            claim_run(db.app, db.a.context, run.run_id, f"reconciling-claim-{attempt}")
        assert reconciling_state(db, run) == before
    assert prepared.operation_id is not None


def test_claim_still_accepts_queued_and_expired_running_runs(db):
    queued_run = confirmed_run(db)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET status='queued',lease_owner=NULL,lease_until=NULL "
                "WHERE id=:run"
            ),
            {"run": queued_run.run_id},
        )
    queued = claim_run(db.app, db.a.context, queued_run.run_id, "queued-worker")
    assert queued.fencing_token > queued_run.lease.fencing_token
    assert queued.owner == "queued-worker"

    expired_run = confirmed_run(db)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE id=:run"
            ),
            {"run": expired_run.run_id},
        )
    expired = claim_run(db.app, db.a.context, expired_run.run_id, "expired-worker")
    assert expired.fencing_token > expired_run.lease.fencing_token
    assert expired.owner == "expired-worker"


def test_claim_lease_outlives_the_consented_model_deadline(db):
    # The ledger refuses to start a call whose lease ends before
    # total_timeout + 5s; a fixed 240s claim silently failed every 300s run.
    run = started_crash_run(
        db, "v2-long-deadline-" + uuid4().hex + ".md", total_timeout_ms=300000, running=False
    )
    lease = claim_run(db.app, db.a.context, run.run_id, "long-deadline-worker")
    with db.owner.connect() as conn:
        remaining = conn.scalar(
            text("SELECT extract(epoch FROM lease_until-now()) FROM research_runs WHERE id=:r"),
            {"r": lease.run_id},
        )
    assert remaining >= 355


def prepared_v2(db, *, total_timeout_ms=None):
    """Real prepared v2 operation; optional short consent deadline for bounded waits."""
    if total_timeout_ms is None:
        run = confirmed_run(db)
        urls = run.urls
    else:
        run = started_crash_run(
            db, "v2-start-ack-" + uuid4().hex + ".md", total_timeout_ms=total_timeout_ms
        )
        urls = run.urls
    source = add_source(db, urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, prepared_report, config, _ = _prepare(
        db.app, db.a.context, run.lease, snapshot, source.refs
    )
    return run, source, prepared, prepared_report, config


def ledger_state(db, run):
    with db.owner.connect() as conn:
        row = conn.execute(
            text(
                "SELECT o.status,a.status,a.attempt_no,u.cost_status,u.held_cost_micro,"
                "b.requests_committed,b.held_cost_micro,b.blocked "
                "FROM tool_operations o "
                "LEFT JOIN tool_attempts a ON a.operation_id=o.id AND a.attempt_no=1 "
                "LEFT JOIN usage_ledger u ON u.operation_id=o.id "
                "LEFT JOIN model_run_budgets b ON b.run_id=o.run_id "
                "WHERE o.run_id=:run"
            ),
            {"run": run.run_id},
        ).one()
    return tuple(row)


def test_start_commit_ack_loss_keeps_started_and_never_posts(db, monkeypatch):
    # 8s, not 1s: the successor lease below must be taken while the send deadline
    # is still live, otherwise convergence (covered by the test after this one)
    # is the correct outcome and this assertion would be measuring the wrong thing.
    run, source, prepared, prepared_report, config = prepared_v2(db, total_timeout_ms=8000)
    real_start = start_operation

    def committed_then_lost(*args, **kwargs):
        real_start(*args, **kwargs)  # The real START transaction commits here.
        raise DBAPIError(
            "SELECT * FROM cr_model_start_operation(:run,:operation,:owner,:fence)",
            {},
            psycopg.OperationalError("synthetic commit acknowledgement lost"),
        )

    monkeypatch.setattr(model_v2_runtime, "start_operation", committed_then_lost)
    transport = CountingTransport()
    with pytest.raises(DBAPIError):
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
    assert transport.posts == 0
    started = ledger_state(db, run)
    assert started[0] == started[1] == "STARTED"
    assert started[2] == 1
    assert started[3] == "RESERVED" and started[4] > 0
    assert started[5] == 1 and started[6] == started[4]
    assert started[7] is False

    # A new lease must read the committed STARTED state and stay read-only.
    expire_lease(db, run.run_id)
    newer = claim_run(db.app, db.a.context, run.run_id, "start-ack-recovery")
    retry = CountingTransport()
    result = asyncio.run(run_v2_once(db.app, db.a.context, newer, retry))
    assert result.status == "started"
    assert result.operation_id == prepared.operation_id
    assert retry.posts == 0
    assert ledger_state(db, run) == started

    # Deadline expiry classifies the unknown outcome; the claim gate stays closed.
    expire_lease(db, run.run_id)
    wait_for_network_deadline(db, prepared.operation_id)
    assert fail_expired_run(db.app, db.a.context, run.run_id) is True
    unknown = ledger_state(db, run)
    assert unknown[0] == unknown[1] == "UNKNOWN"
    assert unknown[3] == "UNKNOWN"
    assert unknown[4] == started[4]
    assert unknown[7] is True
    with pytest.raises(ResearchTaskError, match="model_result_unknown"):
        claim_run(db.app, db.a.context, run.run_id, "start-ack-after-unknown")
    assert ledger_state(db, run) == unknown


def test_reclaimed_started_run_past_deadline_converges_without_repost(db):
    """A successor lease must close an abandoned STARTED send, not report 'started' forever."""
    run, _, prepared, _, _ = prepared_v2(db, total_timeout_ms=1000)
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)
    started = ledger_state(db, run)
    assert started[0] == started[1] == "STARTED"

    expire_lease(db, run.run_id)
    successor = claim_run(db.app, db.a.context, run.run_id, "successor-worker")
    wait_for_network_deadline(db, prepared.operation_id)

    transport = CountingTransport()
    result = asyncio.run(run_v2_once(db.app, db.a.context, successor, transport))

    assert transport.posts == 0, "an abandoned STARTED send must never be repeated"
    assert result.status == "reconciling"
    assert result.error_code == "model_result_unknown"
    assert result.operation_id == prepared.operation_id
    unknown = ledger_state(db, run)
    assert unknown[0] == unknown[1] == "UNKNOWN"
    assert unknown[3] == "UNKNOWN"
    assert unknown[4] == started[4], "the hold must survive classification"
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT status FROM research_runs WHERE id=:run"), {"run": run.run_id}
            ).scalar_one()
            == "reconciling"
        )
        assert (
            conn.execute(
                text("SELECT status FROM research_tasks WHERE id=:task"), {"task": run.task_id}
            ).scalar_one()
            == "reconciling"
        )
    with pytest.raises(ResearchTaskError, match="model_result_unknown"):
        claim_run(db.app, db.a.context, run.run_id, "after-reconcile")


def test_start_not_committed_allows_exactly_one_first_send(db, monkeypatch):
    run, source, prepared, prepared_report, config = prepared_v2(db)

    def failed_before_commit(*args, **kwargs):
        raise DBAPIError(
            "SELECT * FROM cr_model_start_operation(:run,:operation,:owner,:fence)",
            {},
            psycopg.OperationalError("synthetic connection lost before commit"),
        )

    monkeypatch.setattr(model_v2_runtime, "start_operation", failed_before_commit)
    transport = CountingTransport()
    with pytest.raises(DBAPIError):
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
    assert transport.posts == 0
    # Uncommitted START leaves PREPARED with no attempt, usage or hold.
    assert ledger_state(db, run) == ("PREPARED", None, None, None, None, 0, 0, False)

    monkeypatch.setattr(model_v2_runtime, "start_operation", start_operation)
    expire_lease(db, run.run_id)
    newer = claim_run(db.app, db.a.context, run.run_id, "start-retry")
    send = StaticTransport(source.refs[0].text)
    result = asyncio.run(run_v2_once(db.app, db.a.context, newer, send))
    assert result.status == "succeeded"
    assert result.operation_id == prepared.operation_id
    assert send.posts == 1
    final = ledger_state(db, run)
    assert final[0] == final[1] == "SUCCEEDED"
    assert final[2] == 1
    assert final[5] == 1


def test_start_commit_ack_loss_over_real_socket_keeps_started_and_never_posts(db):
    """A real COMMIT that is durable while its acknowledgement is lost.

    The injected failure is at the protocol layer, not by raising from Python:
    a loopback proxy observes the server's ``CommandComplete('COMMIT')`` frame
    (which PostgreSQL emits only after ``XLogFlush`` made the transaction
    durable), withholds it and the following ``ReadyForQuery``, and closes the
    client socket. So the server-side commit is a fact, and the client cannot
    confirm it. Nothing in the product code, the migrations or the server
    configuration is changed.
    """

    # See the note in test_start_commit_ack_loss_keeps_started_and_never_posts.
    run, source, prepared, prepared_report, config = prepared_v2(db, total_timeout_ms=8000)

    with PgCommitAckLossProxy(db.app.url) as proxy:
        proxy_engine = proxy.engine(pool_size=1, max_overflow=0)
        transport = CountingTransport()
        try:
            with pytest.raises(DBAPIError):
                asyncio.run(
                    execute_v2_once(
                        proxy_engine,
                        db.a.context,
                        run.lease,
                        prepared,
                        prepared_report,
                        config,
                        transport,
                        restore_quote=lambda ref: ref.text,
                    )
                )
            assert proxy.commit_seen is True, "proxy never observed a flushed COMMIT"
        finally:
            proxy_engine.dispose()

    assert transport.posts == 0
    # The durable ledger is authoritative: the server committed the START even
    # though the client never received the acknowledgement.
    started = ledger_state(db, run)
    assert started[0] == started[1] == "STARTED"
    assert started[2] == 1
    assert started[3] == "RESERVED" and started[4] > 0
    assert started[5] == 1 and started[6] == started[4]
    assert started[7] is False

    # A new lease must read the committed STARTED state and stay read-only.
    expire_lease(db, run.run_id)
    newer = claim_run(db.app, db.a.context, run.run_id, "start-ack-socket-recovery")
    retry = CountingTransport()
    result = asyncio.run(run_v2_once(db.app, db.a.context, newer, retry))
    assert result.status == "started"
    assert result.operation_id == prepared.operation_id
    assert retry.posts == 0
    assert ledger_state(db, run) == started

    # Deadline expiry classifies the unknown outcome; the hold is never released
    # and the claim gate stays closed.
    expire_lease(db, run.run_id)
    wait_for_network_deadline(db, prepared.operation_id)
    assert fail_expired_run(db.app, db.a.context, run.run_id) is True
    unknown = ledger_state(db, run)
    assert unknown[0] == unknown[1] == "UNKNOWN"
    assert unknown[3] == "UNKNOWN"
    assert unknown[4] == started[4], "hold must not be released by classification"
    assert unknown[7] is True
    with pytest.raises(ResearchTaskError, match="model_result_unknown"):
        claim_run(db.app, db.a.context, run.run_id, "start-ack-socket-after-unknown")
    assert ledger_state(db, run) == unknown


def lease_seconds_left(db, run_id):
    """Read the real lease countdown; nothing in this test rewrites lease_until."""
    with db.owner.connect() as conn:
        return float(
            conn.scalar(
                text(
                    "SELECT extract(epoch FROM lease_until - clock_timestamp()) "
                    "FROM research_runs WHERE id=:run"
                ),
                {"run": run_id},
            )
        )


def natural_lease_run(db, *, lease_seconds=2, total_timeout_ms=1000):
    """Confirmed v2 run leased through the production claim gate, never by UPDATE."""
    run = started_crash_run(
        db,
        "v2-natural-lease-" + uuid4().hex + ".md",
        total_timeout_ms=total_timeout_ms,
        running=False,
    )
    lease = claim_run(
        db.app, db.a.context, run.run_id, "natural-lease-worker", lease_seconds=lease_seconds
    )
    return SimpleNamespace(
        task_id=lease.task_id,
        run_id=lease.run_id,
        lease=lease,
        urls=run.urls,
    )


def wait_for_lease_expiry(db, run_id, *, timeout=15):
    limit = time.monotonic() + timeout
    while time.monotonic() < limit:
        if lease_seconds_left(db, run_id) <= 0:
            return
        time.sleep(0.1)
    raise AssertionError("lease did not expire on its own")


def test_natural_lease_expiry_fences_a_concurrent_claim(db):
    run = natural_lease_run(db)
    # The lease is still live, so this proves the countdown was never injected.
    assert lease_seconds_left(db, run.run_id) > 0
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, run.run_id, "concurrent-worker")

    wait_for_lease_expiry(db, run.run_id)
    successor = claim_run(db.app, db.a.context, run.run_id, "successor-worker")
    assert successor.fencing_token > run.lease.fencing_token
    assert successor.owner == "successor-worker"
    assert lease_seconds_left(db, run.run_id) > 0


def test_natural_lease_expiry_after_start_classifies_unknown(db):
    # cr_model_start_operation requires lease_until >= network_deadline + 5s, so a
    # 1s consent deadline needs a 6s+ lease. The lease still expires by wall clock.
    run = natural_lease_run(db, lease_seconds=8)
    source = add_source(db, run.urls[0])
    seal_evidence(db.app, db.a.context, run.lease, source.refs)
    snapshot = ModelPlanSnapshot.model_validate(run.lease.input_snapshot)
    prepared, _, config, _ = _prepare(db.app, db.a.context, run.lease, snapshot, source.refs)
    # One consent record feeds the runtime timeouts and the durable config digest.
    assert config.total_timeout == 1.0
    assert config.total_timeout * 1000 == prepared.config["total_timeout_ms"]
    # Match the production pre-send renewal. Setup time is not part of the
    # network deadline. The renewed lease must still expire naturally.
    assert lease_seconds_left(db, run.run_id) > 0
    renew_lease(db.app, db.a.context, run.lease, lease_seconds=8)
    assert lease_seconds_left(db, run.run_id) >= config.total_timeout + 5
    start_operation(db.app, db.a.context, run.lease, prepared.operation_id, prepared=prepared)
    started = ledger_state(db, run)
    assert started[0] == started[1] == "STARTED"
    assert started[2] == 1
    assert started[3] == "RESERVED" and started[4] > 0
    assert started[5] == 1

    wait_for_lease_expiry(db, run.run_id)
    wait_for_network_deadline(db, prepared.operation_id)
    assert fail_expired_run(db.app, db.a.context, run.run_id) is True
    unknown = ledger_state(db, run)
    assert unknown[0] == unknown[1] == "UNKNOWN"
    assert unknown[2] == 1
    assert unknown[3] == "UNKNOWN"
    assert unknown[4] == started[4], "natural expiry must not release the hold"
    assert unknown[5] == 1
    assert report_children(db, run.run_id) == (0, 0)
    with pytest.raises(ResearchTaskError, match="model_result_unknown"):
        claim_run(db.app, db.a.context, run.run_id, "after-unknown")

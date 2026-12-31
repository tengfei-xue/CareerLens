"""v2 process kill/restart with real PostgreSQL/checkpoints and loopback HTTP."""

import asyncio
import json
import multiprocessing
import os
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cr_core.research.model_planning import ConsentConfig
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_v2_runtime import run_v2_once
from cr_core.research.planning import ProfileInput
from cr_core.research.tasks import ResearchTaskError, claim_run, fail_expired_run
from cr_core.sources.publication import publish_bundle
from cr_core.tenancy import workspace_session
from ledger_crash_process import http_process
from model_v2_crash_process import run_process
from sqlalchemy import text
from test_database import db as db
from test_model_graph_adapter import confirmed_run, make_running, make_url
from test_model_ledger_crash import receive, snapshot
from test_model_plan_consent import add_account, quota
from test_model_planning import synthetic_config
from test_model_v2_runtime import StaticTransport
from test_research_planning import profile_input
from test_source_publication import artifact as artifact
from test_source_retrieval import reference
from test_source_retrieval import store as store

pytestmark = pytest.mark.integration


@pytest.fixture
def tmp_path():
    path = Path(__file__).resolve().parents[1] / ".local" / ("v2-crash-" + uuid4().hex)
    path.mkdir(parents=True)
    return path


def expire_lease(db, run_id):
    # Explicit test-only clock injection, not proof that no HTTP was sent.
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=:run"
            ),
            {"run": run_id},
        )


@pytest.mark.parametrize(
    "window", ["seal_evidence", "invoke_model", "finalize", "return_published"]
)
def test_v2_process_kill_recovers_without_duplicate_send(db, artifact, store, tmp_path, window):
    ctx = multiprocessing.get_context("spawn")
    record = {"window": window, "worker_events": [], "recovery_events": [], "http_events": []}
    processes, channels = [], []
    server_channel = None
    try:
        path = "v2-crash-" + uuid4().hex + ".md"
        run = confirmed_run(db, paths=[path])
        published = publish_bundle(
            artifact("SYNTHETIC v2 crash evidence", path=path, max_chars=100)[0],
            db.app,
            db.a.context,
            store,
        )
        ref = reference(db, published)
        response = asyncio.run(
            StaticTransport(ref.text).send(b"", SimpleNamespace(model="deepseek-flash"))
        )
        server_channel, child = ctx.Pipe()
        channels.append(server_channel)
        server = ctx.Process(target=http_process, args=(child,))
        server.start()
        child.close()
        processes.append(("http", server))
        server_channel.send({"hold_response": False, "response": response})
        listening = receive(server_channel, "listening", record["http_events"])
        setup = {
            "app_url": db.app.url.render_as_string(hide_password=False),
            "identity": db.a.context,
            "lease": run.lease,
            "objects": store.client.data,
            "references": (ref,),
            "port": listening["port"],
            "window": window,
        }
        expire_lease(db, run.run_id)
        worker_channel, child = ctx.Pipe()
        channels.append(worker_channel)
        worker = ctx.Process(target=run_process, args=(child,))
        worker.start()
        child.close()
        processes.append(("worker", worker))
        worker_channel.send({**setup, "mode": "worker"})
        claimed = receive(worker_channel, "claimed", record["worker_events"])
        barrier = receive(worker_channel, window, record["worker_events"])
        assert barrier["object_reads"] >= 3
        state = barrier["state"]
        operation = state["model_operation_id"]
        before = record["before"] = snapshot(db, operation) if operation else None
        server_channel.send("snapshot")
        first_posts = receive(server_channel, "posts", record["http_events"])["hashes"]
        assert len(first_posts) == int(window in ("finalize", "return_published"))
        if before:
            assert before["status"] == ("PREPARED" if window == "invoke_model" else "SUCCEEDED")
            assert first_posts == [before["payload_sha256"]] * len(first_posts)
            if window == "invoke_model":
                assert before["attempts"] == before["usage"] == []
                for label in ("account", "run_budget"):
                    assert before[label]["requests_committed"] == 0
                    assert before[label]["held_cost_micro"] == 0
        else:
            with db.owner.connect() as conn:
                assert (
                    conn.scalar(
                        text("SELECT count(*) FROM tool_operations WHERE run_id=:run"),
                        {"run": run.run_id},
                    )
                    == 0
                )
        assert worker.is_alive()
        worker.terminate()  # Hard kill: no finally block or graceful ledger cleanup.
        worker.join(10)
        assert not worker.is_alive() and worker.exitcode != 0
        record["worker_exit"] = worker.exitcode
        if before:
            assert snapshot(db, operation) == before
        if window != "return_published":
            expire_lease(db, run.run_id)
        recovery_channel, child = ctx.Pipe()
        channels.append(recovery_channel)
        recovery = ctx.Process(target=run_process, args=(child,))
        recovery.start()
        child.close()
        processes.append(("recovery", recovery))
        recovery_channel.send({**setup, "mode": "recover"})
        reclaimed = receive(recovery_channel, "claimed", record["recovery_events"])
        restored = receive(recovery_channel, "recovered", record["recovery_events"])
        recovery.join(10)
        assert recovery.exitcode == 0
        assert len({os.getpid(), server.pid, worker.pid, recovery.pid}) == 4
        if window == "return_published":
            assert reclaimed["published_fast_path"]
            assert restored["object_reads"] == 0
        else:
            assert not reclaimed["published_fast_path"]
            assert reclaimed["fence"] > claimed["fence"]
            assert reclaimed["owner"] != claimed["owner"]
            assert reclaimed["pg_backend_pid"] != claimed["pg_backend_pid"]
            # One sealed-evidence verification costs exactly three object reads
            # (manifest.json + snapshot.bin + chunks.json). Resuming before
            # `invoke_model` verifies the seal and then restores each quote for
            # the send (6); resuming at `finalize` continues at `reuse`, so the
            # send is never re-entered and only the seal is verified (3). Pinning
            # the exact count keeps a silent extra read or a lost verification
            # from hiding behind a lower bound.
            expected_reads = 3 if window == "finalize" else 6
            assert restored["object_reads"] == expected_reads
        result = restored["result"]
        if window == "return_published":
            assert result["report_id"] == state["report_id"]
        final = record["final"] = snapshot(db, result["operation_id"])
        assert final["status"] == "SUCCEEDED"
        assert final["run_status"] == final["task_status"] == "succeeded"
        assert final["operations"] == final["reports"] == 1
        assert len(final["attempts"]) == len(final["usage"]) == 1
        assert final["attempts"][0]["attempt_no"] == 1
        assert (
            final["account"]["requests_committed"] == final["run_budget"]["requests_committed"] == 1
        )
        assert final["account"]["held_cost_micro"] == final["run_budget"]["held_cost_micro"] > 0
        if before:
            assert final["id"] == before["id"]
            if first_posts:
                for key in (
                    "account",
                    "run_budget",
                    "attempts",
                    "usage",
                    "result_sha256",
                    "draft_sha256",
                ):
                    assert final[key] == before[key]
        with db.owner.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM model_report_publications WHERE run_id=:run"),
                    {"run": run.run_id},
                )
                == 1
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT count(*) FROM model_run_evidence_seals WHERE run_id=:run AND id=:seal"
                    ),
                    {"run": run.run_id, "seal": state["evidence_set_id"]},
                )
                == 1
            )
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM source_versions WHERE source_id=:source"),
                    {"source": ref.source_id},
                )
                == 1
            )
            # Publication atomicity: a report row without its claims and citations
            # would still satisfy the report count above, so pin all three. The
            # scripted transport submits exactly one extract claim citing e1.
            assert report_children(db, run.run_id) == (1, 1)
        server_channel.send("snapshot")
        hashes = receive(server_channel, "posts", record["http_events"])["hashes"]
        assert hashes == [final["payload_sha256"]]
        record["passed"] = True
    finally:
        if server_channel is not None:
            try:
                server_channel.send("stop")
            except (BrokenPipeError, EOFError, OSError):
                pass
        record["cleanup"] = {}
        for label, process in reversed(processes):
            process.join(5)
            forced = process.is_alive()
            if forced:
                process.terminate()
                process.join(5)
            record["cleanup"][label] = {
                "pid": process.pid,
                "exit": process.exitcode,
                "forced": forced,
            }
        for channel in channels:
            channel.close()
        (tmp_path / "result.json").write_text(
            json.dumps(record, default=str, indent=2), encoding="utf-8"
        )
        if record.get("passed"):
            assert record["cleanup"]["http"]["exit"] == 0
            assert not any(item["forced"] for item in record["cleanup"].values())


def started_crash_run(db, path, *, total_timeout_ms, running=True):
    """Confirmed v2 run whose network deadline is short enough for a bounded test.

    ``running=False`` leaves the confirmed run queued so callers can take a short
    natural lease with ``claim_run(..., lease_seconds=...)`` instead of rewriting
    ``lease_until``.
    """
    config = ConsentConfig.model_validate(
        {
            **synthetic_config().model_dump(mode="json"),
            "total_timeout_ms": total_timeout_ms,
            "connect_timeout_ms": 500,
            "io_timeout_ms": 500,
        }
    )
    request_data = profile_input()
    request_data["source_urls"] = [make_url(path)]
    request = ProfileInput.model_validate(request_data)
    account_id = add_account(db)
    task_id = uuid4()
    draft = create_model_plan(db.app, db.a.context, task_id, request, account_id, config, quota())
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        config,
    )
    lease = make_running(db, task_id, draft, confirmed) if running else None
    return SimpleNamespace(
        task_id=task_id,
        run_id=lease.run_id if lease is not None else UUID(confirmed["run_id"]),
        lease=lease,
        urls=request_data["source_urls"],
    )


def report_children(db, run_id):
    """Count claims and citations owned by this run's published report."""
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT "
                    "(SELECT count(*) FROM research_claims c JOIN research_reports r "
                    "ON r.workspace_id=c.workspace_id AND r.id=c.report_id WHERE r.run_id=:run),"
                    "(SELECT count(*) FROM research_citations q JOIN research_reports r "
                    "ON r.workspace_id=q.workspace_id AND r.id=q.report_id WHERE r.run_id=:run)"
                ),
                {"run": run_id},
            ).one()
        )


def operation_for_run(db, run_id):
    with db.owner.connect() as conn:
        return conn.scalar(
            text("SELECT id FROM tool_operations WHERE run_id=:run"), {"run": run_id}
        )


def publication_count(db, run_id):
    with db.owner.connect() as conn:
        return conn.scalar(
            text("SELECT count(*) FROM model_report_publications WHERE run_id=:run"),
            {"run": run_id},
        )


def wait_for_network_deadline(db, operation, *, timeout=15):
    # The attempt deadline is authoritative; waiting on it avoids sleeping for the
    # full 30s consent default and never edits the deadline itself.
    limit = time.monotonic() + timeout
    with db.owner.connect() as conn:
        while time.monotonic() < limit:
            remaining = conn.scalar(
                text(
                    "SELECT extract(epoch FROM (SELECT network_deadline FROM tool_attempts "
                    "WHERE operation_id=:op AND attempt_no=1) - clock_timestamp())"
                ),
                {"op": operation},
            )
            if remaining is not None and float(remaining) <= 0:
                return
            time.sleep(0.1)
    raise AssertionError("network deadline did not pass")


class CountingTransport:
    """Any send after UNKNOWN is a regression; the counter makes that explicit."""

    def __init__(self):
        self.posts = 0

    async def send(self, payload, config):
        self.posts += 1
        raise AssertionError("UNKNOWN operation must never be resent")


def test_v2_started_inflight_crash_classifies_unknown_without_repost(db, artifact, store, tmp_path):
    ctx = multiprocessing.get_context("spawn")
    record = {
        "window": "post_received",
        "worker_events": [],
        "recovery_events": [],
        "http_events": [],
    }
    processes, channels = [], []
    server_channel = None
    try:
        path = "v2-started-crash-" + uuid4().hex + ".md"
        # Spawned process startup plus the three seal reads must fit inside the
        # send window; 1s made the deadline expire before POST and the guard
        # correctly refused. Keep it below wait_for_network_deadline's 15s.
        run = started_crash_run(db, path, total_timeout_ms=8000)
        published = publish_bundle(
            artifact("SYNTHETIC v2 started crash evidence", path=path, max_chars=100)[0],
            db.app,
            db.a.context,
            store,
        )
        ref = reference(db, published)
        response = asyncio.run(
            StaticTransport(ref.text).send(b"", SimpleNamespace(model="deepseek-flash"))
        )
        server_channel, child = ctx.Pipe()
        channels.append(server_channel)
        server = ctx.Process(target=http_process, args=(child,))
        server.start()
        child.close()
        processes.append(("http", server))
        # Hold the response so the worker is killed after POST is on the wire but
        # before any response bytes or ledger FINISH exist.
        server_channel.send({"hold_response": True, "response": response})
        listening = receive(server_channel, "listening", record["http_events"])
        setup = {
            "app_url": db.app.url.render_as_string(hide_password=False),
            "identity": db.a.context,
            "lease": run.lease,
            "objects": store.client.data,
            "references": (ref,),
            "port": listening["port"],
            "window": "post_received",
        }
        expire_lease(db, run.run_id)
        worker_channel, child = ctx.Pipe()
        channels.append(worker_channel)
        worker = ctx.Process(target=run_process, args=(child,))
        worker.start()
        child.close()
        processes.append(("worker", worker))
        worker_channel.send({**setup, "mode": "worker"})
        claimed = receive(worker_channel, "claimed", record["worker_events"])
        record["worker_owner"] = claimed["owner"]
        record["worker_fence"] = claimed["fence"]
        record["worker_backend_pid"] = claimed["pg_backend_pid"]
        posted = receive(server_channel, "post_received", record["http_events"])
        assert worker.is_alive()
        operation = record["operation"] = operation_for_run(db, run.run_id)
        before = record["before"] = snapshot(db, operation)
        assert posted["hash"] == before["payload_sha256"]
        assert before["status"] == "STARTED"
        assert before["run_status"] == before["task_status"] == "running"
        assert len(before["attempts"]) == len(before["usage"]) == 1
        assert before["attempts"][0]["attempt_no"] == 1
        assert before["attempts"][0]["status"] == "STARTED"
        assert before["usage"][0]["cost_status"] == "RESERVED"
        assert before["usage"][0]["held_cost_micro"] > 0
        for label in ("account", "run_budget"):
            assert before[label]["requests_committed"] == 1
            assert before[label]["held_cost_micro"] > 0
            assert before[label]["blocked"] is False
        assert before["operations"] == 1 and before["reports"] == 0
        assert publication_count(db, run.run_id) == 0

        worker.terminate()  # Hard kill while blocked on the held HTTP response.
        worker.join(10)
        assert not worker.is_alive() and worker.exitcode != 0
        record["worker_exit"] = worker.exitcode
        assert snapshot(db, operation) == before
        server_channel.send("release")
        server_channel.send("snapshot")
        posts = receive(server_channel, "posts", record["http_events"])["hashes"]
        assert posts == [before["payload_sha256"]]

        expire_lease(db, run.run_id)
        wait_for_network_deadline(db, operation)
        assert fail_expired_run(db.app, db.a.context, run.run_id) is True
        classified = record["after_classification"] = snapshot(db, operation)
        assert classified["status"] == "UNKNOWN"
        assert classified["attempts"][0]["status"] == "UNKNOWN"
        assert classified["usage"][0]["cost_status"] == "UNKNOWN"
        assert classified["run_status"] == classified["task_status"] == "reconciling"
        assert classified["operations"] == 1 and classified["reports"] == 0
        assert publication_count(db, run.run_id) == 0
        # No report exists, so no claim or citation may exist either: an orphaned
        # child row would mean the publication was not atomic.
        assert report_children(db, run.run_id) == (0, 0)
        assert classified["attempts"][0]["attempt_no"] == 1
        assert classified["attempts"][0]["owner"] == before["attempts"][0]["owner"]
        # UNKNOWN freezes the run, not the account: the next run may still be
        # confirmed, while this run keeps its hold and stays reconciling.
        assert classified["account"]["blocked"] is False
        assert classified["run_budget"]["blocked"] is True
        for label in ("account", "run_budget"):
            assert classified[label]["requests_committed"] == 1
            assert classified[label]["held_cost_micro"] == before[label]["held_cost_micro"]
        assert classified["usage"][0]["held_cost_micro"] == before["usage"][0]["held_cost_micro"]
        with db.owner.connect() as conn:
            run_row = conn.execute(
                text(
                    "SELECT r.status,t.status,r.error_code,r.lease_owner,r.lease_until "
                    "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
                    "WHERE r.id=:run"
                ),
                {"run": run.run_id},
            ).one()
        assert run_row.error_code == "model_result_unknown"
        assert run_row.lease_owner is None and run_row.lease_until is None

        # A stale lease reading the ledger must return the conservative outcome
        # without any transport call and without touching run/task state.
        stale = CountingTransport()
        stale_result = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, stale))
        assert stale_result.status == "reconciling"
        assert stale_result.operation_id == operation
        assert stale_result.error_code == "model_result_unknown"
        assert stale.posts == 0
        assert snapshot(db, operation) == classified

        # The redelivery claim is the production recovery entry. UNKNOWN/reconciling
        # is authoritative: the claim must be refused twice with no new lease,
        # fence bump, state reopen or ledger change.
        for attempt in range(2):
            with pytest.raises(ResearchTaskError, match="model_result_unknown"):
                claim_run(db.app, db.a.context, run.run_id, f"v2-started-recovery-{attempt}")
            assert snapshot(db, operation) == classified
        final = record["after_recovery"] = snapshot(db, operation)
        assert final["status"] == "UNKNOWN"
        assert final["attempts"] == classified["attempts"]
        assert final["usage"] == classified["usage"]
        assert final["run_status"] == final["task_status"] == "reconciling"
        assert (
            final["lease_owner"] is None and final["fencing_token"] == classified["fencing_token"]
        )
        assert final["operations"] == 1 and final["reports"] == 0
        assert publication_count(db, run.run_id) == 0
        assert final["account"]["blocked"] is False
        assert final["run_budget"]["blocked"] is True
        for label in ("account", "run_budget"):
            assert final[label]["held_cost_micro"] == classified[label]["held_cost_micro"]
        with db.owner.connect() as conn:
            record["post_claim_error_code"] = conn.scalar(
                text("SELECT error_code FROM research_runs WHERE id=:run"),
                {"run": run.run_id},
            )
        assert record["post_claim_error_code"] == "model_result_unknown"
        record["post_claim_run_status"] = final["run_status"]
        record["post_claim_task_status"] = final["task_status"]

        server_channel.send("snapshot")
        hashes = receive(server_channel, "posts", record["http_events"])["hashes"]
        assert hashes == [before["payload_sha256"]]
        record["passed"] = True
    finally:
        if server_channel is not None:
            try:
                server_channel.send("stop")
            except (BrokenPipeError, EOFError, OSError):
                pass
        record["cleanup"] = {}
        for label, process in reversed(processes):
            process.join(5)
            forced = process.is_alive()
            if forced:
                process.terminate()
                process.join(5)
            record["cleanup"][label] = {
                "pid": process.pid,
                "exit": process.exitcode,
                "forced": forced,
            }
        for channel in channels:
            channel.close()
        (tmp_path / "result.json").write_text(
            json.dumps(record, default=str, indent=2), encoding="utf-8"
        )
        if record.get("passed"):
            assert record["cleanup"]["http"]["exit"] == 0
            assert not any(item["forced"] for item in record["cleanup"].values())

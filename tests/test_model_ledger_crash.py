"""R1c bounded crash windows: real PG/cr_app and independent synthetic HTTP/worker."""

import json
import multiprocessing
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4, uuid5

import pytest
from cr_core.research.generation import GenerationBudget, GenerationConfig
from cr_core.research.ledger_coordinator import generation_binding
from cr_core.research.ledger_json import canonical_sha256
from cr_core.sources.publication import publish_bundle
from ledger_crash_process import http_process, run_process
from sqlalchemy import text
from test_database import db as db
from test_model_ledger_schema import seed
from test_report_generation import encoded, envelope, output
from test_source_publication import artifact as artifact
from test_source_retrieval import reference
from test_source_retrieval import store as store

pytestmark = pytest.mark.integration
WINDOWS = [("M01", 1)] + [(f"M{n:02}", i) for n in range(2, 9) for i in range(1, 6)]
STAGES = {
    "M01": "prepare_committed",
    "M02": "start_written_before_commit",
    "M03": "start_committed_confirmation_lost",
    "M04": "start_confirmed_before_transport",
    "M05": "post_received",
    "M06": "response_received_before_finish",
    "M07": "finish_written_before_commit",
    "M08": "finish_committed_before_next_step",
}


@pytest.fixture(scope="module")
def evidence_root():
    path = (
        Path(__file__).resolve().parents[1]
        / ".local"
        / ("ledger-r1c-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6])
    )
    path.mkdir(parents=True, exist_ok=False)
    return path


@pytest.fixture
def tmp_path(evidence_root):
    # Keep all synthetic source bytes in ignored .local, including artifact fixtures.
    path = evidence_root / "artifacts" / uuid4().hex
    path.mkdir(parents=True)
    return path


def receive(channel, stage, history, *, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert channel.poll(max(0, deadline - time.monotonic())), f"missing barrier {stage}"
        value = channel.recv()
        history.append(value)
        assert value["stage"] != "error", value
        if value["stage"] == stage:
            return value
    raise AssertionError(f"missing stage {stage}")


def snapshot(db, operation):
    # Independent connection/transaction; never reads through the worker engine.
    with db.owner.connect() as conn:
        row = (
            conn.execute(
                text("""SELECT o.id,o.task_id,o.run_id,o.account_id,o.status,o.payload_sha256,
            o.result_sha256,o.result_json->'draft' AS draft,
            t.status AS task_status,t.current_run_id,t.cancel_requested,t.pause_requested,
            r.status AS run_status,r.lease_owner,r.fencing_token,r.lease_until,
            (SELECT count(*) FROM research_reports p WHERE p.run_id=o.run_id) AS reports,
            (SELECT count(*) FROM tool_operations x WHERE x.task_id=o.task_id) AS operations,
            (SELECT count(*) FROM tool_operation_evidence e WHERE e.operation_id=o.id) AS evidence
            FROM tool_operations o JOIN research_tasks t ON t.id=o.task_id
            JOIN research_runs r ON r.id=o.run_id WHERE o.id=:op"""),
                {"op": operation},
            )
            .mappings()
            .one()
        )
        result = dict(row)
        draft = result.pop("draft")
        result["draft_sha256"] = canonical_sha256(draft) if draft is not None else None
        result["claim_ids"] = [c["id"] for c in draft["claims"]] if draft else []
        for label, table, condition, key in (
            ("account", "model_budget_accounts", "id", row.account_id),
            ("run_budget", "model_run_budgets", "run_id", row.run_id),
        ):
            result[label] = dict(
                conn.execute(
                    text(
                        f"SELECT requests_committed,input_tokens_committed,output_tokens_committed,held_cost_micro,settled_cost_micro,blocked,breached FROM {table} WHERE {condition}=:key"
                    ),
                    {"key": key},
                )
                .mappings()
                .one()
            )
        result["attempts"] = [
            dict(r)
            for r in conn.execute(
                text(
                    "SELECT attempt_no,owner,fencing_token,status,network_deadline FROM tool_attempts WHERE operation_id=:op"
                ),
                {"op": operation},
            ).mappings()
        ]
        result["usage"] = [
            dict(r)
            for r in conn.execute(
                text(
                    "SELECT request_units,reserved_input_tokens,reserved_output_tokens,reserved_cost_micro,held_cost_micro,settled_cost_micro,cost_status,reported_input_tokens,reported_output_tokens,reported_estimate_micro FROM usage_ledger WHERE operation_id=:op"
                ),
                {"op": operation},
            ).mappings()
        ]
        # Validate safe event metadata without copying source/response contents into evidence.
        events = (
            conn.execute(
                text("SELECT payload FROM research_task_events WHERE task_id=:task"),
                {"task": row.task_id},
            )
            .scalars()
            .all()
        )
        serialized = json.dumps(events)
        assert "synthetic-loopback-only" not in serialized
        assert "SYNTHETIC crash source" not in serialized
        assert "tool_calls" not in serialized and "Authorization" not in serialized
        result["event_count"] = len(events)
        return result


def assert_counters(state, started):
    expected = (1, 1000, 20, 2080, 0) if started else (0, 0, 0, 0, 0)
    for label in ("account", "run_budget"):
        assert (
            tuple(
                state[label][k]
                for k in (
                    "requests_committed",
                    "input_tokens_committed",
                    "output_tokens_committed",
                    "held_cost_micro",
                    "settled_cost_micro",
                )
            )
            == expected
        )
    assert len(state["attempts"]) == len(state["usage"]) == int(started)
    assert state["operations"] == 1 and state["evidence"] == 1 and state["reports"] == 0
    if started:
        usage = state["usage"][0]
        assert tuple(
            usage[k]
            for k in (
                "request_units",
                "reserved_input_tokens",
                "reserved_output_tokens",
                "reserved_cost_micro",
                "held_cost_micro",
                "settled_cost_micro",
            )
        ) == (1, 1000, 20, 2080, 2080, 0)
        assert state["attempts"][0]["attempt_no"] == 1


@pytest.mark.parametrize("window,repetition", WINDOWS, ids=[f"{w}-{n}" for w, n in WINDOWS])
def test_independent_process_crash_window(db, artifact, store, evidence_root, window, repetition):
    ctx = multiprocessing.get_context("spawn")
    record = {
        "window": window,
        "repetition": repetition,
        "parent_pid": os.getpid(),
        "worker_events": [],
        "http_events": [],
        "recovery_events": [],
        "cleanup": {},
    }
    services = []
    channels = []
    server_channel = None
    try:
        published = publish_bundle(
            artifact(f"SYNTHETIC crash source {uuid4()}", max_chars=100)[0],
            db.app,
            db.a.context,
            store,
        )
        ref = reference(db, published)
        config = GenerationConfig(
            allow_network=True,
            api_key="synthetic-loopback-only",
            max_tokens=20,
            total_timeout=3,
            connect_timeout=3,
            io_timeout=3,
        )
        budget = GenerationBudget(max_requests=1, max_input_bytes=65536, max_output_tokens=20)
        cfg = generation_binding(config, budget)
        seeded = seed(
            db,
            with_operation=False,
            budget_changes={"config_json": cfg, "config_sha256": canonical_sha256(cfg)},
        )
        response = envelope(output(ref))
        response["usage"] = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        server_channel, child = ctx.Pipe()
        channels.append(server_channel)
        server = ctx.Process(target=http_process, args=(child,))
        server.start()
        child.close()
        services.append(("http", server))
        server_channel.send({"hold_response": window == "M05", "response": encoded(response)})
        listening = receive(server_channel, "listening", record["http_events"])
        prefix = published.object_key.removesuffix("manifest.json")
        setup = {
            "app_url": db.app.url.render_as_string(hide_password=False),
            "workspace": str(db.a.w),
            "actor": str(db.a.u),
            "run": str(seeded.run),
            "chunks": [str(ref.chunk_id)],
            "port": listening["port"],
            "objects": {
                key: value for key, value in store.client.data.items() if key.startswith(prefix)
            },
            "window": window,
            "mode": "worker",
        }
        worker_channel, child = ctx.Pipe()
        channels.append(worker_channel)
        worker = ctx.Process(target=run_process, args=(child,))
        worker.start()
        child.close()
        services.append(("worker", worker))
        worker_channel.send(setup)
        claimed = receive(worker_channel, "claimed", record["worker_events"])
        prepared = receive(worker_channel, "prepared", record["worker_events"])
        operation = prepared["operation"]
        from uuid import UUID

        operation = UUID(operation)
        if window == "M05":
            receive(server_channel, STAGES[window], record["http_events"])
        else:
            receive(worker_channel, STAGES[window], record["worker_events"])
        assert worker.is_alive() and server.is_alive()
        before = record["before_crash"] = snapshot(db, operation)
        server_channel.send("snapshot")
        first_posts = receive(server_channel, "posts", record["http_events"])["hashes"]
        expected_posts = 0 if window in ("M01", "M02", "M03", "M04") else 1
        assert first_posts == [prepared["payload_sha256"]] * expected_posts
        assert before["status"] == (
            "PREPARED"
            if window in ("M01", "M02")
            else "SUCCEEDED"
            if window == "M08"
            else "STARTED"
        )
        assert_counters(before, window not in ("M01", "M02"))
        worker_channel.send("crash")
        worker.join(10)
        record["worker_exit"] = worker.exitcode
        assert worker.exitcode == 86
        server_channel.send("release")
        after = record["after_crash"] = snapshot(db, operation)
        assert after == before  # Includes FINISH's usage/result transaction rollback.
        if window != "M08":
            assert after["result_sha256"] is None and after["draft_sha256"] is None
            if after["usage"]:
                assert after["usage"][0]["cost_status"] == "RESERVED"
                assert after["usage"][0]["reported_input_tokens"] is None
        else:
            assert after["result_sha256"] and after["draft_sha256"]
            assert after["claim_ids"] == [str(uuid5(operation, "1"))]
            assert after["task_status"] == "running"
        # Explicit test-only lease expiry, not evidence that the request was unexecuted.
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=:r"
                ),
                {"r": seeded.run},
            )
        record["lease_expiry_injected"] = True
        if after["status"] == "STARTED":
            deadline = time.monotonic() + 8
            while True:
                with db.owner.connect() as conn:
                    elapsed = conn.scalar(
                        text(
                            "SELECT network_deadline<=clock_timestamp() FROM tool_attempts WHERE operation_id=:op"
                        ),
                        {"op": operation},
                    )
                if elapsed:
                    break
                assert time.monotonic() < deadline
                threading.Event().wait(0.05)
            record["real_pg_deadline_elapsed"] = True
        recovery_channel, child = ctx.Pipe()
        channels.append(recovery_channel)
        recovery = ctx.Process(target=run_process, args=(child,))
        recovery.start()
        child.close()
        services.append(("recovery", recovery))
        recovery_channel.send({**setup, "mode": "recover"})
        new = receive(recovery_channel, "claimed", record["recovery_events"])
        action = receive(recovery_channel, "recovered", record["recovery_events"])
        recovery.join(10)
        record["recovery_exit"] = recovery.exitcode
        assert recovery.exitcode == 0
        assert len({os.getpid(), worker.pid, server.pid, recovery.pid}) == 4
        assert new["owner"] != claimed["owner"] and new["fence"] > claimed["fence"]
        assert new["pg_backend_pid"] != claimed["pg_backend_pid"]
        assert new["config_sha256"] == claimed["config_sha256"] == canonical_sha256(cfg)
        assert new["account"] == claimed["account"] == str(seeded.account["id"])
        final = record["after_recovery"] = snapshot(db, operation)
        assert_counters(final, True)
        assert final["task_status"] != "succeeded" and final["run_status"] != "succeeded"
        assert not final["cancel_requested"] and not final["pause_requested"]
        attempt_owner = new if window in ("M01", "M02") else claimed
        assert final["attempts"][0]["owner"] == attempt_owner["owner"]
        assert final["attempts"][0]["fencing_token"] == attempt_owner["fence"]
        expected_action = (
            "first_send" if window in ("M01", "M02") else "reuse" if window == "M08" else "unknown"
        )
        assert action["action"] == expected_action
        if expected_action == "unknown":
            assert final["status"] == final["usage"][0]["cost_status"] == "UNKNOWN"
            # 0077: an UNKNOWN outcome freezes only this run; the account stays usable.
            assert final["run_budget"]["blocked"]
            assert not final["account"]["blocked"] and not final["account"]["breached"]
            assert final["draft_sha256"] is None and final["result_sha256"] is None
            assert final["usage"][0]["reported_input_tokens"] is None
            assert final["task_status"] == final["run_status"] == "reconciling"
        else:
            assert final["status"] == "SUCCEEDED"
            assert final["usage"][0]["cost_status"] == "REPORTED"
            assert final["usage"][0]["reported_estimate_micro"] == 40
            assert action["object_reads"] >= 6  # Actual full manifest/bundle/raw rereads.
            assert action["draft_sha256"] == final["draft_sha256"]
            assert action["claim_ids"] == final["claim_ids"] == [str(uuid5(operation, "1"))]
            if window == "M08":
                assert after["draft_sha256"] == final["draft_sha256"]
                assert after["result_sha256"] == final["result_sha256"]
                assert after["usage"] == final["usage"]
        server_channel.send("snapshot")
        final_posts = receive(server_channel, "posts", record["http_events"])["hashes"]
        assert final_posts == [prepared["payload_sha256"]] * (
            1 if window not in ("M03", "M04") else 0
        )
        assert len(final_posts) - len(first_posts) == int(window in ("M01", "M02"))
        record["passed"] = True
    finally:
        if server_channel is not None:
            try:
                server_channel.send("stop")
            except (BrokenPipeError, EOFError, OSError):
                pass
        for label, process in reversed(services):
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
        destination = evidence_root / f"{window}-{repetition}.json"
        destination.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
        )
        if record.get("passed"):
            assert record["cleanup"]["http"]["exit"] == 0
            assert not any(item["forced"] for item in record["cleanup"].values())

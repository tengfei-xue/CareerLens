"""Test-only Celery app: the production worker with a short visibility timeout.

Real worker semantics are unchanged; only the broker visibility window is shortened
so a message left unacknowledged by a killed worker becomes visible to the next
consumer within seconds instead of the production default of one hour.
"""

import os
import time
from pathlib import Path

from cr_worker.app import app

if snapshot_dir := os.environ.get("BROKER_E2E_RECORDED_SNAPSHOT"):
    import cr_core.research.workflow as workflow
    from cr_core.sources.snapshot import load_snapshot

    recorded_snapshot = load_snapshot(Path(snapshot_dir))
    assert (
        recorded_snapshot.metadata.content_sha256
        == "3a13e257af1216962d53d72414a7f44ac1fc5cea34d994bdff60ea2a3b045933"
    )
    workflow.acquire_markdown = lambda _: recorded_snapshot

if graph_marker := os.environ.get("BROKER_E2E_GRAPH_CHECKPOINT"):
    import json

    import cr_core.research.workflow as workflow

    def stop_after_graph_checkpoint(graph, initial_input, config):
        graph.invoke(initial_input, config, durability="sync", interrupt_after=["retrieve"])
        state = graph.get_state(config)
        assert state.next == ("verify_evidence",) and state.values["references"]
        Path(graph_marker).write_text(json.dumps(state.config["configurable"]), encoding="utf-8")
        while True:
            time.sleep(1)

    workflow._invoke_from_checkpoint = stop_after_graph_checkpoint

elif graph_marker := os.environ.get("BROKER_E2E_GRAPH_RESUME"):
    import json

    import cr_core.research.workflow as workflow

    invoke_from_checkpoint = workflow._invoke_from_checkpoint

    def resume_graph_checkpoint(graph, initial_input, config):
        state = graph.get_state(config)
        assert state.next == ("verify_evidence",) and state.values["references"]

        def forbid_retrieval(*args, **kwargs):
            raise AssertionError("resumed graph repeated the completed retrieve node")

        workflow.search_hybrid = forbid_retrieval
        result = invoke_from_checkpoint(graph, initial_input, config)
        assert result["report"] and not graph.get_state(config).next
        Path(graph_marker).write_text(json.dumps(state.config["configurable"]), encoding="utf-8")
        return result

    workflow._invoke_from_checkpoint = resume_graph_checkpoint

if marker := os.environ.get("BROKER_E2E_CLAIM_MARKER"):
    # Keep the production task, claim, message UUID and late-ack configuration.
    # Interrupt only after the claim, before business execution.
    import cr_core.research.workflow as workflow

    def crash_after_claim(engine, identity, lease):
        if os.environ.get("BROKER_E2E_CHECKPOINT") == "1":
            from cr_core.config import get_settings

            with workflow.checkpoint_for(get_settings(), identity, lease) as saver:
                saver.put(
                    {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}},
                    {
                        "v": 1,
                        "ts": "2026-11-08T00:00:00Z",
                        "id": "persisted-before-kill",
                        "channel_values": {"task_id": str(lease.task_id)},
                        "channel_versions": {},
                        "versions_seen": {},
                    },
                    {"source": "input", "step": 0, "writes": {}, "parents": {}},
                    {},
                )
        Path(marker).write_text(str(lease.fencing_token), encoding="utf-8")
        while True:
            time.sleep(1)

    workflow.execute_claimed_run = crash_after_claim
elif marker := os.environ.get("BROKER_E2E_REPORT_MARKER"):
    import cr_core.research.workflow as workflow

    execute_claimed_run = workflow.execute_claimed_run

    def crash_after_report(*args, **kwargs):
        outcome = execute_claimed_run(*args, **kwargs)
        Path(marker).write_text(outcome["report_id"], encoding="utf-8")
        while True:
            time.sleep(1)

    workflow.execute_claimed_run = crash_after_report

elif marker := os.environ.get("BROKER_E2E_CHECKPOINT_READBACK"):
    import cr_core.research.workflow as workflow

    execute_claimed_run = workflow.execute_claimed_run

    def recover_checkpoint(engine, identity, lease):
        from cr_core.config import get_settings

        with workflow.checkpoint_for(get_settings(), identity, lease) as saver:
            saved = saver.get_tuple(
                {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}}
            )
        assert saved is not None
        assert saved.checkpoint["id"] == "persisted-before-kill"
        assert saved.checkpoint["channel_values"]["task_id"] == str(lease.task_id)
        Path(marker).write_text(str(lease.fencing_token), encoding="utf-8")
        return execute_claimed_run(engine, identity, lease)

    workflow.execute_claimed_run = recover_checkpoint


app.conf.update(
    result_backend_transport_options={
        "global_keyprefix": os.environ.get("BROKER_E2E_KEY_PREFIX", ""),
    },
    broker_transport_options={
        "socket_connect_timeout": 3,
        "socket_timeout": 5,
        "visibility_timeout": 3,
        "global_keyprefix": os.environ.get("BROKER_E2E_KEY_PREFIX", ""),
    },
)

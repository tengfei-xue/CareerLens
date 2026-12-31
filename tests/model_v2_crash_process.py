"""Test-only v2 worker process; real saver/DB and explicit synthetic transports."""

import asyncio
import http.client
import os
import threading
from types import SimpleNamespace
from unittest.mock import patch

import cr_core.config as config_module
from cr_core.config import Settings
from cr_core.research import model_v2_runtime, workflow
from cr_core.research.model_v2 import build_model_v2_graph
from cr_core.research.model_v2_runtime import published_v2_result, run_v2_once
from cr_core.research.tasks import claim_run
from cr_core.sources.publication import SnapshotObjects
from cr_core.tenancy import workspace_session
from ledger_crash_process import PipeObjects
from sqlalchemy import create_engine, text


def run_process(channel):
    setup = channel.recv()  # Ephemeral DB credentials stay in the memory pipe.
    engine = create_engine(setup["app_url"], hide_parameters=True, pool_size=1, max_overflow=0)
    identity = setup["identity"]
    old_lease = setup["lease"]
    settings = Settings(
        _env_file=None,
        database_url=setup["app_url"],
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    # The child must not pick up a developer's .env chat model: the synthetic
    # response was built for the model in the explicit test settings.
    config_module.get_settings = lambda: settings
    model_v2_runtime.get_settings = lambda: settings
    client = PipeObjects(setup["objects"], engine)
    objects = SnapshotObjects(client, "synthetic-private-bucket")

    class LoopbackTransport:
        async def send(self, payload, config):
            assert engine.pool.checkedout() == 0
            connection = http.client.HTTPConnection("127.0.0.1", setup["port"], timeout=5)
            try:
                connection.request("POST", "/synthetic-v2", body=payload)
                response = connection.getresponse()
                assert response.status == 200
                body = response.read(config.max_response_bytes + 1)
                assert len(body) <= config.max_response_bytes
                return body
            finally:
                connection.close()

    try:
        published = published_v2_result(engine, identity, old_lease.run_id)
        lease = (
            old_lease
            if published is not None
            else claim_run(
                engine, identity, old_lease.run_id, f"v2-crash-{os.getpid()}", lease_seconds=90
            )
        )
        with workspace_session(engine, identity) as session:
            backend = session.scalar(text("SELECT pg_backend_pid()"))
        channel.send(
            {
                "stage": "claimed",
                "pid": os.getpid(),
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "pg_backend_pid": backend,
                "published_fast_path": published is not None,
            }
        )
        if setup["mode"] == "recover":
            # Exercise the production worker's checkpoint validation, seal-only
            # restoration and publication fast path without any external service.
            with (
                patch.object(
                    workflow, "storage_client", return_value=SimpleNamespace(close=lambda: None)
                ),
                patch.object(workflow, "SnapshotObjects", return_value=objects),
                patch.object(workflow, "DeepSeekHTTPTransport", LoopbackTransport),
                patch.object(
                    workflow, "acquire_markdown", side_effect=AssertionError("seal reacquired")
                ),
            ):
                result = workflow._execute_model_v2_claimed_run(engine, identity, lease, settings)
            channel.send({"stage": "recovered", "result": result, "object_reads": client.reads})
        else:
            with workflow.checkpoint_for(settings, identity, lease) as saver:
                graph = build_model_v2_graph().compile(checkpointer=saver)
                config = {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}}

                def checkpoint(step, state):
                    # Publication releases the lease: kill before the expected
                    # refused final checkpoint write, leaving finalize durable.
                    if step != "return_published":
                        if graph.get_state(config).values:
                            graph.update_state(config, state, as_node="validate_checkpoint")
                        else:
                            graph.invoke(state, config, durability="sync")
                    if step == setup["window"]:
                        persisted = graph.get_state(config).values
                        assert persisted["step_id"] == (
                            "finalize" if step == "return_published" else step
                        )
                        if step != "return_published":
                            assert persisted == state
                        channel.send({"stage": step, "state": state, "object_reads": client.reads})
                        assert threading.Event().wait(45), "parent failed to kill worker"

                asyncio.run(
                    run_v2_once(
                        engine,
                        identity,
                        lease,
                        LoopbackTransport(),
                        references=setup["references"],
                        objects=objects,
                        checkpoint=checkpoint,
                    )
                )
                raise AssertionError("worker missed crash barrier")
    except BaseException as exc:
        channel.send({"stage": "error", "type": type(exc).__name__})
        raise
    finally:
        engine.dispose()
        channel.close()

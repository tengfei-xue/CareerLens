"""Test-only real processes/barriers. No product fault switches or external services."""

import asyncio
import hashlib
import io
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID


class PipeObjects:
    """Explicit synthetic bytes, independent copies in each child; never MinIO."""

    def __init__(self, data, engine):
        self.data = data
        self.engine = engine
        self.reads = 0

    def get_object(self, *, Bucket, Key):
        assert self.engine.pool.checkedout() == 0
        self.reads += 1
        return {"Body": io.BytesIO(self.data[Key])}


def http_process(channel):
    """Keeps only POST hashes/counts; response is synthetic and passed in memory."""
    setup = channel.recv()
    hashes = []
    released = threading.Event()
    if not setup["hold_response"]:
        released.set()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            digest = hashlib.sha256(body).hexdigest()
            del body
            hashes.append(digest)
            channel.send({"stage": "post_received", "pid": os.getpid(), "hash": digest})
            assert released.wait(45), "synthetic response barrier timed out"
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(setup["response"])))
                self.end_headers()
                self.wfile.write(setup["response"])
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass  # Expected after a deliberately killed request process.

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    channel.send({"stage": "listening", "pid": os.getpid(), "port": server.server_port})
    try:
        while True:
            command = channel.recv()
            if command == "snapshot":
                channel.send({"stage": "posts", "hashes": list(hashes)})
            elif command == "release":
                released.set()
            elif command == "stop":
                break
            else:
                raise AssertionError("invalid server command")
    finally:
        released.set()
        server.shutdown()
        server.server_close()
        thread.join(5)
        channel.close()


def run_process(channel):
    """New engine/lease each time. Recovery chooses its action from PG state."""
    # The synthetic HTTP child must not initialize model/native runtime libraries.
    from cr_core.models import Chunk, SourceVersion
    from cr_core.research import ledger_coordinator as ledger
    from cr_core.research import model_http
    from cr_core.research.generation import GenerationBudget, GenerationConfig, prepare_report
    from cr_core.research.tasks import claim_run
    from cr_core.sources.publication import SnapshotObjects
    from cr_core.sources.retrieval import EvidenceReference
    from cr_core.tenancy import WorkspaceContext, workspace_session
    from model_loopback import loopback_route
    from sqlalchemy import create_engine, event, select, text

    setup = channel.recv()  # Credentials only in this controlled memory pipe.
    engine = create_engine(setup.pop("app_url"), hide_parameters=True, pool_size=1, max_overflow=0)
    identity = WorkspaceContext(UUID(setup["workspace"]), UUID(setup["actor"]))
    run = UUID(setup["run"])
    config = GenerationConfig(
        allow_network=True,
        api_key="synthetic-loopback-only",
        max_tokens=20,
        total_timeout=3,
        connect_timeout=3,
        io_timeout=3,
    )
    budget = GenerationBudget(max_requests=1, max_input_bytes=65536, max_output_tokens=20)
    client = PipeObjects(setup.pop("objects"), engine)
    objects = SnapshotObjects(client, "synthetic-private-bucket")
    model_http._route = loopback_route(setup["port"], "/synthetic")
    send_lock = threading.Lock()

    def emit(value):
        with send_lock:
            channel.send(value)

    def terminate_on_command():
        assert channel.recv() == "crash"
        os._exit(86)

    def barrier(stage):
        emit({"stage": stage, "pid": os.getpid()})
        threading.Event().wait(45)
        os._exit(87)  # A missed parent command is a failure, never a graceful crash.

    try:
        lease = claim_run(
            engine, identity, run, f"r1c-{setup['mode']}-{os.getpid()}", lease_seconds=90
        )
        with workspace_session(engine, identity) as session:
            backend_pid = session.scalar(text("SELECT pg_backend_pid()"))
            refs = tuple(
                EvidenceReference(
                    source_id=session.scalar(
                        select(SourceVersion.source_id).where(
                            SourceVersion.id == row.source_version_id
                        )
                    ),
                    source_version_id=row.source_version_id,
                    chunk_id=row.id,
                    text=row.text,
                    locator=row.locator_json,
                )
                for row in session.scalars(
                    select(Chunk).where(Chunk.id.in_([UUID(x) for x in setup["chunks"]]))
                ).all()
            )
            authorization = session.execute(
                text("SELECT account_id,config_sha256 FROM model_run_budgets WHERE run_id=:r"),
                {"r": run},
            ).one()
        assert len(refs) == len(setup["chunks"]) > 0
        emit(
            {
                "stage": "claimed",
                "pid": os.getpid(),
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "pg_backend_pid": backend_pid,
                "account": str(authorization.account_id),
                "config_sha256": authorization.config_sha256,
            }
        )

        if setup["mode"] == "recover":
            with workspace_session(engine, identity) as session:
                op = session.execute(
                    text(
                        "SELECT id,status,binding_json,operation_config_json,payload_sha256 FROM tool_operations WHERE task_id=:t"
                    ),
                    {"t": lease.task_id},
                ).one()
            emit({"stage": "recovery_read", "operation": str(op.id), "status": op.status})
            if op.status == "SUCCEEDED":
                report = prepare_report(lease.goal, refs, config, budget)
                draft = ledger.reuse_result(
                    engine,
                    identity,
                    op.id,
                    binding=op.binding_json,
                    config=op.operation_config_json,
                    payload=report.payload,
                    lease=lease,
                    report=report,
                    objects=objects,
                )
                assert draft is not None
                result = {
                    "action": "reuse",
                    "draft_sha256": ledger.canonical_sha256(draft.body),
                    "claim_ids": [str(c.claim_id) for c in draft.claims],
                }
            elif op.status == "STARTED":
                # No permit is reconstructed; use the restricted cleanup SQL entry.
                with workspace_session(engine, identity) as session:
                    deadline_elapsed = session.scalar(
                        text(
                            "SELECT network_deadline<=clock_timestamp() FROM tool_attempts WHERE operation_id=:op"
                        ),
                        {"op": op.id},
                    )
                    assert deadline_elapsed
                    assert session.scalar(
                        text(
                            "SELECT cr_model_unknown_operation(:op,:owner,:fence,'model_result_unknown')"
                        ),
                        {"op": op.id, "owner": lease.owner, "fence": lease.fencing_token},
                    )
                result = {"action": "unknown", "deadline_elapsed": bool(deadline_elapsed)}
            elif op.status == "PREPARED":
                prepared = ledger.prepare_generation(
                    engine, identity, lease, config, budget, refs, objects
                )
                assert prepared.operation_id == op.id and prepared.reused
                draft = asyncio.run(
                    ledger.execute_once(
                        engine,
                        identity,
                        lease,
                        prepared,
                        model_http.DeepSeekHTTPTransport(),
                        config,
                        budget,
                        objects=objects,
                    )
                )
                result = {
                    "action": "first_send",
                    "draft_sha256": ledger.canonical_sha256(draft.body),
                    "claim_ids": [str(c.claim_id) for c in draft.claims],
                }
            else:
                raise AssertionError("unexpected recovery state")
            emit({"stage": "recovered", "pid": os.getpid(), "object_reads": client.reads, **result})
            return

        threading.Thread(target=terminate_on_command, daemon=True).start()
        prepared = ledger.prepare_generation(engine, identity, lease, config, budget, refs, objects)
        emit(
            {
                "stage": "prepared",
                "operation": str(prepared.operation_id),
                "payload_sha256": ledger.payload_sha256(prepared.payload),
                "object_reads": client.reads,
            }
        )
        window = setup["window"]
        if window == "M01":
            barrier("prepare_committed")
        armed = None
        original_commit = engine.dialect.do_commit

        def after_statement(conn, cursor, statement, parameters, context, many):
            nonlocal armed

            def written_state():
                row = (
                    conn.execute(
                        text("""SELECT o.status,u.cost_status,o.result_sha256 IS NOT NULL AS has_result,
                    a.requests_committed,a.held_cost_micro FROM tool_operations o
                    JOIN usage_ledger u ON u.operation_id=o.id
                    JOIN model_budget_accounts a ON a.id=o.account_id WHERE o.id=:op"""),
                        {"op": prepared.operation_id},
                    )
                    .mappings()
                    .one()
                )
                emit({"stage": "transaction_written", **dict(row)})
                return row

            if statement.startswith("SELECT * FROM cr_model_start_operation"):
                if window == "M02":
                    row = written_state()
                    assert tuple(row.values()) == ("STARTED", "RESERVED", False, 1, 2080)
                    barrier("start_written_before_commit")
                armed = "start"
            elif statement.startswith("SELECT cr_model_finish_operation"):
                if window == "M07":
                    row = written_state()
                    assert tuple(row.values()) == ("SUCCEEDED", "REPORTED", True, 1, 2080)
                    barrier("finish_written_before_commit")
                armed = "finish"

        def commit(raw):
            nonlocal armed
            original_commit(raw)  # Actual PG commit, before the application sees confirmation.
            phase, armed = armed, None
            if phase == "start" and window == "M03":
                barrier("start_committed_confirmation_lost")
            if phase == "finish" and window == "M08":
                barrier("finish_committed_before_next_step")

        event.listen(engine, "after_cursor_execute", after_statement)
        engine.dialect.do_commit = commit
        original_transport = model_http.DeepSeekHTTPTransport()

        class TransportBarrier:
            async def send(self, payload, cfg):
                if window == "M04":
                    barrier("start_confirmed_before_transport")
                response = await original_transport.send(payload, cfg)
                if window == "M06":
                    barrier("response_received_before_finish")
                return response

        asyncio.run(
            ledger.execute_once(
                engine,
                identity,
                lease,
                prepared,
                TransportBarrier(),
                config,
                budget,
                objects=objects,
            )
        )
        raise AssertionError("worker escaped crash window")
    except BaseException as exc:
        # Stable class/code only; never serialize DB URLs, SQL parameters or response text.
        emit(
            {
                "stage": "error",
                "pid": os.getpid(),
                "class": type(exc).__name__,
                "code": getattr(exc, "code", None),
            }
        )
        raise RuntimeError("synthetic child failed; inspect safe stage evidence") from None
    finally:
        engine.dispose()
        channel.close()

"""Real Redis brokered redelivery for a worker hard-killed mid-consumption.

Boundary actually proven (nothing wider):

* a real Celery worker pulls the message off a disposable loopback Redis and
  leaves it in the Redis ``unacked`` hash, then is hard-killed (no ack);
* once the broker's visibility window has elapsed the unacknowledged message is
  re-enqueued with ``redelivered=True`` (kombu's own ``restore_visible``, invoked
  explicitly here so the 3s window does not race celery's 10s restore timer) and
  a second real worker consumes and executes it;
* the CR ledger shows exactly one claim (``fencing_token`` 1), exactly one
  ``running`` task event owned by the second worker, one outbox event, no
  report, and no tool operation - so the abandoned delivery produced no
  duplicated durable side effect.

Not claimed: model/MinIO/public-network behaviour, or recovery of an operation
that a killed worker had already STARTED.

Isolation: new loopback Redis on a random port with its data under
``.local/<run>/redis-data`` and persistence disabled; the worker runs with
``cwd`` set to an empty scratch directory under ``.local`` - so no ``.env`` is
discoverable - and with an explicit environment allowlist that supplies every
required ``CR_`` setting.
"""

import json
import os
import socket
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from broker_test_isolation import broker_client
from broker_test_isolation import broker_key_prefix as broker_key_prefix
from cr_core.research.tasks import create_task, get_task
from sqlalchemy import text
from test_database import db as db

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[1]
REDIS_SERVER = Path(os.environ.get("BROKER_E2E_REDIS_SERVER", r"D:\soft\Redis\redis-server.exe"))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_until(predicate, message: str, timeout: float = 90.0, interval: float = 0.2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    pytest.fail(message)


def ping(client) -> bool:
    try:
        return bool(client.ping())
    except Exception:
        return False


@pytest.fixture
def broker(tmp_path_factory, broker_key_prefix):
    """Disposable loopback Redis; never the default port or any existing server."""
    redis_url = os.environ.get("BROKER_E2E_REDIS_URL")
    run_dir = os.environ.get("BROKER_E2E_RUN_DIR")
    if redis_url and not run_dir:
        pytest.fail("BROKER_E2E_RUN_DIR is required with an external Redis broker")
    base = (
        Path(run_dir).resolve() / ("broker-redelivery-" + uuid.uuid4().hex)
        if run_dir
        else ROOT / ".local" / ("broker-redelivery-" + uuid.uuid4().hex)
    )
    base.mkdir(parents=True)
    if redis_url:
        client = broker_client(redis_url, broker_key_prefix)
        try:
            wait_until(
                lambda: ping(client), "isolated Redis never accepted connections", timeout=20
            )
            yield SimpleNamespace(url=redis_url, client=client, base=base)
        finally:
            client.close()
        return
    if not REDIS_SERVER.exists():
        pytest.skip(f"real Redis server missing: {REDIS_SERVER}")
    data = base / "redis-data"
    data.mkdir(parents=True)
    port = free_port()
    assert port != 6379, "must never touch the default Redis port"
    log = (base / "redis.log").open("wb")
    process = subprocess.Popen(
        [
            str(REDIS_SERVER),
            "--bind",
            "127.0.0.1",
            "--port",
            str(port),
            "--dir",
            str(data),
            "--save",
            "",
            "--appendonly",
            "no",
            "--protected-mode",
            "yes",
        ],
        cwd=base,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    client = broker_client(f"redis://127.0.0.1:{port}/0", broker_key_prefix)
    try:
        wait_until(lambda: ping(client), "isolated Redis never accepted connections", timeout=20)
        yield SimpleNamespace(url=f"redis://127.0.0.1:{port}/0", client=client, base=base)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        log.close()
        client.close()
    assert process.returncode is not None


def worker_env(db, broker, cwd: Path, *, claim_marker: Path | None = None) -> dict:
    """Explicit allowlist; the empty cwd guarantees no project `.env` is read."""
    assert not (cwd / ".env").exists()
    env = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.pathsep.join(
            (
                str(ROOT / "packages/core/src"),
                str(ROOT / "apps/worker/src"),
                str(ROOT / "tests"),
            )
        ),
        "PYTHONIOENCODING": "utf-8",
        "database_url": db.app.url.render_as_string(hide_password=False),
        "redis_url": broker.url,
        "BROKER_E2E_KEY_PREFIX": os.environ["BROKER_E2E_KEY_PREFIX"],
        "minio_endpoint": "http://127.0.0.1:1",
        "minio_access_key": "synthetic",
        "minio_secret_key": "synthetic",
        "minio_bucket": "cr-synthetic-broker-test",
    }
    if claim_marker is not None:
        env["BROKER_E2E_CLAIM_MARKER"] = str(claim_marker)
    return env


def start_worker(
    broker, cwd: Path, env: dict, hostname: str, *, app_name: str = "broker_redelivery_app"
):
    cwd.mkdir(parents=True, exist_ok=True)
    assert not (cwd / ".env").exists()
    # Keep the worker log beside the scratch cwd so a redelivery failure stays
    # diagnosable instead of being guessed at.
    log = (cwd.parent / (cwd.name + ".log")).open("wb")
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            app_name,
            "worker",
            "--pool=solo",
            "--concurrency=1",
            "--loglevel=INFO",
            "--without-gossip",
            "--without-mingle",
            "--without-heartbeat",
            "-n",
            hostname,
        ],
        cwd=cwd,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )


def stop_worker(process, *, kill: bool):
    if process.poll() is not None:
        return process.returncode
    if kill:
        process.kill()
    else:
        process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)
    return process.returncode


def unacked(client) -> int:
    return int(client.hlen("unacked"))


def queue_depth(client) -> int:
    return int(client.llen("cr-infrastructure"))


def worker_log(cwd: Path) -> Path:
    return cwd.parent / (cwd.name + ".log")


def read_log(cwd: Path) -> str:
    try:
        return worker_log(cwd).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def test_redelivered_task_after_worker_kill_has_no_duplicated_side_effect(db, broker):
    """A worker killed while holding an unacked message must not duplicate work."""
    from celery import Celery

    task = create_task(db.app, db.a.context, "合成 broker 重投", task_id=uuid.uuid4())
    with db.owner.begin() as conn:
        payload = conn.execute(
            text("SELECT payload FROM research_outbox_events WHERE run_id=:run"),
            {"run": task.run_id},
        ).scalar_one()
        # Keep the outbox dispatcher out of this test: the message is sent below.
        conn.execute(
            text("UPDATE research_outbox_events SET published_at=now() WHERE published_at IS NULL")
        )
    assert payload["generation"] == 1

    producer = Celery(
        "cr-producer",
        broker=broker.url,
        backend=broker.url,
        result_backend_transport_options={
            "global_keyprefix": os.environ["BROKER_E2E_KEY_PREFIX"],
        },
        broker_transport_options={
            "global_keyprefix": os.environ["BROKER_E2E_KEY_PREFIX"],
            "socket_connect_timeout": 3,
            "socket_timeout": 5,
            "visibility_timeout": 3,
        },
    )
    cwd1 = broker.base / "worker1-cwd"
    cwd2 = broker.base / "worker2-cwd"
    first = None
    second = None
    try:
        # Hold the run row: the first worker consumes the message but cannot
        # commit a claim, so it stays in flight with the message unacknowledged.
        with db.owner.begin() as conn:
            conn.execute(
                text("SELECT 1 FROM research_runs WHERE id=:run FOR UPDATE"),
                {"run": task.run_id},
            )
            first = start_worker(broker, cwd1, worker_env(db, broker, cwd1), "w1@localhost")
            producer.send_task("cr.research.run", args=[payload], queue="cr-infrastructure")
            wait_until(
                lambda: unacked(broker.client) == 1,
                "the first worker never held an unacknowledged delivery",
            )
            assert queue_depth(broker.client) == 0
            assert get_task(db.app, db.a.context, task.task_id)["status"] == "queued"
            killed = stop_worker(first, kill=True)
        assert killed != 0, "the worker must die from the kill, not exit cleanly"
        assert unacked(broker.client) == 1, "the broker must still hold the unacked message"

        # The killed consumer left the message unacknowledged.  Once the
        # visibility window has elapsed the broker re-enqueues it; that restore is
        # driven from here because celery only runs its own restore timer every
        # 10s, which would make a 3s window a race.  Consumption below is still a
        # real second worker process.
        second = start_worker(broker, cwd2, worker_env(db, broker, cwd2), "w2@localhost")
        wait_until(
            lambda: "ready" in read_log(cwd2),
            "the second worker never became ready",
        )
        # ``restore_visible`` is a no-op until the window elapses, so keep asking
        # until the second worker logs the receipt (the banner lists the task name,
        # hence the "Task ...[" form).
        with producer.connection_for_read() as consumer:
            channel = consumer.channel()
            try:

                def redelivered() -> bool:
                    channel.qos.restore_visible()
                    return "Task cr.research.run[" in read_log(cwd2)

                wait_until(redelivered, "the second worker never consumed the redelivered message")
            finally:
                channel.close()
        wait_until(
            lambda: (
                get_task(db.app, db.a.context, task.task_id)["status"] in {"failed", "succeeded"}
            ),
            "the redelivered message was never processed by the second worker",
            timeout=180,
        )
        state = get_task(db.app, db.a.context, task.task_id)
        assert state["status"] == "failed"
        assert state["error_code"] == "model_unavailable"

        with db.owner.connect() as conn:
            run = conn.execute(
                text(
                    "SELECT status,error_code,fencing_token,lease_owner FROM research_runs "
                    "WHERE id=:run"
                ),
                {"run": task.run_id},
            ).one()
            events = conn.execute(
                text(
                    "SELECT event_type,payload FROM research_task_events "
                    "WHERE task_id=:task ORDER BY seq"
                ),
                {"task": task.task_id},
            ).all()
            counts = conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM research_outbox_events WHERE run_id=:run),"
                    "(SELECT count(*) FROM research_reports r JOIN research_runs x "
                    "ON x.task_id=r.task_id AND x.workspace_id=r.workspace_id WHERE x.id=:run),"
                    "(SELECT count(*) FROM tool_operations WHERE run_id=:run)"
                ),
                {"run": task.run_id},
            ).one()

        # Exactly one committed claim, taken by the second worker after redelivery.
        assert run.fencing_token == 1
        assert run.status == "failed" and run.error_code == "model_unavailable"
        assert run.lease_owner is None
        running = [event for event in events if event.event_type == "running"]
        assert len(running) == 1, f"duplicate claims produced {len(running)} running events"
        assert running[0].payload["owner"].startswith("w2@")
        assert [event.event_type for event in events].count("queued") == 1
        # No duplicated durable side effect from the abandoned delivery.
        assert counts[0] == 1, "the outbox event must not be duplicated"
        assert counts[1] == 0, "a killed delivery must not publish a report"
        assert counts[2] == 0, "a killed delivery must not start a tool operation"
        assert unacked(broker.client) == 0
    finally:
        producer.close()
        if first is not None:
            stop_worker(first, kill=True)
        if second is not None:
            stop_worker(second, kill=True)

    assert not (cwd1 / ".env").exists() and not (cwd2 / ".env").exists()


@pytest.mark.parametrize("crash_window", ["before_send", "after_send"])
def test_dispatcher_restart_replays_pending_publication_with_one_claim(db, broker, crash_window):
    from cr_core.research.tasks import FencedRunError, claim_run, mark_run_finished

    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    task = create_task(db.app, db.a.context, "synthetic dispatcher crash window")
    queue = "s4-dispatch-" + uuid.uuid4().hex
    marker = broker.base / "dispatch-marker"
    cwd = broker.base / "dispatcher-cwd"
    cwd.mkdir()
    env = worker_env(db, broker, cwd)
    env.update(
        TEST_DISPATCH_WORKSPACE=str(db.a.w),
        TEST_DISPATCH_ACTOR=str(db.a.u),
        TEST_DISPATCH_QUEUE=queue,
        TEST_DISPATCH_MARKER=str(marker),
        TEST_DISPATCH_WINDOW=crash_window,
    )
    script = textwrap.dedent("""
        import os, threading, time
        from pathlib import Path
        from uuid import UUID
        from cr_core.tenancy import WorkspaceContext
        from broker_redelivery_app import app
        from cr_worker.tasks import engine
        from cr_worker.dispatcher import run_dispatch_loop
        stop = threading.Event()
        window = os.environ.get('TEST_DISPATCH_WINDOW')
        def hold():
            Path(os.environ['TEST_DISPATCH_MARKER']).write_text(window)
            while True:
                time.sleep(1)
        def send(payload):
            if window == 'before_send':
                hold()
            app.send_task('cr.research.run', args=[payload],
                queue=os.environ['TEST_DISPATCH_QUEUE'], retry=False)
            if window == 'after_send':
                hold()
            stop.set()
        identity = WorkspaceContext(UUID(os.environ['TEST_DISPATCH_WORKSPACE']),
            UUID(os.environ['TEST_DISPATCH_ACTOR']))
        run_dispatch_loop(engine(), identity, 'crash-window-dispatcher', send, stop)
    """)
    first = subprocess.Popen([sys.executable, "-c", script], cwd=cwd, env=env)
    second = None
    try:
        wait_until(lambda: marker.exists(), "dispatcher never reached its crash barrier")
        assert broker.client.llen(queue) == (crash_window == "after_send")
        assert stop_worker(first, kill=True) != 0
        with db.owner.begin() as conn:
            pending = conn.execute(
                text(
                    "SELECT id,payload,published_at,attempts FROM research_outbox_events "
                    "WHERE run_id=:run"
                ),
                {"run": task.run_id},
            ).one()
            assert pending.published_at is None and pending.attempts == 1
            conn.execute(
                text(
                    "UPDATE research_outbox_events SET claim_until=now()-interval '1 second' "
                    "WHERE id=:event"
                ),
                {"event": pending.id},
            )
        env.pop("TEST_DISPATCH_WINDOW")
        second = subprocess.Popen([sys.executable, "-c", script], cwd=cwd, env=env)
        assert second.wait(timeout=30) == 0
        messages = [json.loads(value) for value in broker.client.lrange(queue, 0, -1)]
        assert len(messages) == (2 if crash_window == "after_send" else 1)
        assert len({message["headers"]["id"] for message in messages}) == len(messages)
        import base64

        payloads = [json.loads(base64.b64decode(message["body"]))[0][0] for message in messages]
        assert payloads == [pending.payload] * len(messages)
        lease = claim_run(db.app, db.a.context, task.run_id, "one-business-winner")
        for _ in messages[1:]:
            with pytest.raises(FencedRunError):
                claim_run(db.app, db.a.context, task.run_id, "duplicate-business-loser")
        mark_run_finished(db.app, db.a.context, lease, "failed", "synthetic_stop")
        with db.owner.connect() as conn:
            published = conn.execute(
                text(
                    "SELECT id,payload,published_at,attempts FROM research_outbox_events "
                    "WHERE run_id=:run"
                ),
                {"run": task.run_id},
            ).one()
            assert published.id == pending.id and published.payload == pending.payload
            assert published.published_at is not None and published.attempts == 2
            assert (
                conn.execute(
                    text("SELECT fencing_token FROM research_runs WHERE id=:run"),
                    {"run": task.run_id},
                ).scalar_one()
                == 1
            )
            assert (
                conn.execute(
                    text(
                        "SELECT count(*) FROM research_task_events WHERE run_id=:run "
                        "AND event_type='running'"
                    ),
                    {"run": task.run_id},
                ).scalar_one()
                == 1
            )
    finally:
        stop_worker(first, kill=True)
        if second is not None:
            stop_worker(second, kill=True)


@pytest.mark.parametrize("persist_checkpoint", [False, True])
def test_claimed_run_recovers_through_real_dispatcher_and_higher_fence(
    db, broker, persist_checkpoint
):
    """A worker loss after claim is recovered as a new durable delivery epoch."""
    from celery import Celery
    from cr_core.research.tasks import dispatch_one, schedule_expired_research_deliveries

    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_outbox_events SET published_at=now() WHERE published_at IS NULL")
        )
    task = create_task(db.app, db.a.context, "已 claim 后恢复", task_id=uuid.uuid4())
    with db.owner.begin() as conn:
        original = conn.execute(
            text("SELECT id,payload FROM research_outbox_events WHERE run_id=:run"),
            {"run": task.run_id},
        ).one()
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE id=:event"
            ),
            {"event": original.id},
        )

    # The first real Celery process calls production claim_run and then blocks,
    # leaving a durable lease/fence while its broker delivery remains unacked.
    marker = broker.base / "claimed.fence"
    first_cwd = broker.base / "claimed-worker-cwd"
    first_env = worker_env(db, broker, first_cwd, claim_marker=marker)
    if persist_checkpoint:
        first_env["BROKER_E2E_CHECKPOINT"] = "1"
    first = start_worker(
        broker,
        first_cwd,
        first_env,
        "claimed@localhost",
        app_name="broker_redelivery_app",
    )
    producer = Celery(
        "cr-recovery-producer",
        broker=broker.url,
        backend=broker.url,
        result_backend_transport_options={
            "global_keyprefix": os.environ["BROKER_E2E_KEY_PREFIX"],
        },
        broker_transport_options={
            "visibility_timeout": 3,
            "global_keyprefix": os.environ["BROKER_E2E_KEY_PREFIX"],
        },
    )
    second = None
    second_cwd = broker.base / "recovery-worker-cwd"
    try:
        wait_until(lambda: "ready" in read_log(first_cwd), "claim worker never became ready")
        original_message = producer.send_task(
            "cr.research.run", args=[original.payload], queue="cr-infrastructure"
        )
        wait_until(lambda: marker.exists(), "worker did not persist its claim marker")
        first_fence = int(marker.read_text(encoding="utf-8"))
        with db.owner.connect() as conn:
            claimed = conn.execute(
                text("SELECT status,fencing_token,lease_owner FROM research_runs WHERE id=:run"),
                {"run": task.run_id},
            ).one()
        assert claimed.status == "running" and claimed.fencing_token == first_fence
        assert claimed.lease_owner.startswith("claimed@localhost:")
        wait_until(lambda: unacked(broker.client) == 1, "claimed delivery was not late-acked")
        assert stop_worker(first, kill=True) != 0
        assert unacked(broker.client) == 1

        if persist_checkpoint:
            with db.owner.connect() as conn:
                assert (
                    conn.execute(
                        text("SELECT checkpoint_id FROM checkpoints WHERE thread_id=:run"),
                        {"run": str(task.run_id)},
                    ).scalar_one()
                    == "persisted-before-kill"
                )

        # A just-expired lease remains inside the production 30-second grace.
        # Age only this isolated run beyond that grace before recovery; the
        # original published event and production lease/fencing rules stay intact.
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"
                ),
                {"run": task.run_id},
            )
        identity = db.a.context
        assert schedule_expired_research_deliveries(db.app, identity) == 0
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_runs SET lease_until=now()-interval '31 seconds' WHERE id=:run"
                ),
                {"run": task.run_id},
            )
        assert schedule_expired_research_deliveries(db.app, identity) == 1
        sent = []
        with db.owner.connect() as conn:
            outbox = conn.execute(
                text(
                    "SELECT id,event_type,delivery_no,published_at,payload "
                    "FROM research_outbox_events "
                    "WHERE run_id=:run ORDER BY delivery_no"
                ),
                {"run": task.run_id},
            ).all()
        assert [(row.event_type, row.delivery_no) for row in outbox] == [
            ("research.run", 0),
            ("research.run.delivery", 1),
        ]
        recovery_payload = outbox[1].payload
        assert outbox[0].published_at is not None and outbox[1].published_at is None

        # Restore the original late-acked message through Kombu, rather than
        # publishing a lookalike. Inspect its UUID and redelivery flag before
        # starting the next consumer, so receipt cannot race this assertion.
        with producer.connection_for_read() as consumer:
            channel = consumer.channel()
            try:

                def restored() -> bool:
                    channel.qos.restore_visible()
                    return queue_depth(broker.client) == 1

                wait_until(restored, "claimed message was not restored by Redis transport")
            finally:
                channel.close()
        restored_message = json.loads(broker.client.lindex("cr-infrastructure", 0))
        assert restored_message["headers"]["id"] == original_message.id
        assert restored_message["headers"]["task"] == "cr.research.run"
        assert restored_message["properties"]["delivery_info"]["redelivered"] is True
        assert unacked(broker.client) == 0
        second = start_worker(
            broker, second_cwd, worker_env(db, broker, second_cwd), "recovered@localhost"
        )
        wait_until(lambda: "ready" in read_log(second_cwd), "recovery worker never became ready")
        wait_until(
            lambda: (
                (
                    f"Task cr.research.run[{original_message.id}] retry: Retry in 30s: "
                    "FencedRunError('run_fenced')"
                )
                in read_log(second_cwd)
            ),
            "recovery worker never consumed the stale delivery",
        )
        with db.owner.connect() as conn:
            after_stale = conn.execute(
                text("SELECT status,fencing_token,lease_owner FROM research_runs WHERE id=:run"),
                {"run": task.run_id},
            ).one()
        assert after_stale.status == "running"
        assert after_stale.fencing_token == first_fence
        assert after_stale.lease_owner == claimed.lease_owner
        assert stop_worker(second, kill=True) != 0
        second = None
        # Pending stale retries may remain in Redis, so all later observations
        # are correlated to their own message UUID.

        second_cwd = broker.base / "recovery-worker-cwd-final"
        recovered_checkpoint = broker.base / "recovered-checkpoint.fence"
        final_env = worker_env(db, broker, second_cwd)
        if persist_checkpoint:
            final_env["BROKER_E2E_CHECKPOINT_READBACK"] = str(recovered_checkpoint)
        second = start_worker(
            broker,
            second_cwd,
            final_env,
            "recovered-final@localhost",
            app_name="broker_redelivery_app",
        )
        wait_until(
            lambda: "ready" in read_log(second_cwd), "final recovery worker never became ready"
        )

        def publish_recovery(payload):
            sent.append(payload)
            producer.send_task("cr.research.run", args=[payload], queue="cr-infrastructure")

        assert dispatch_one(db.app, identity, publish_recovery, owner="test-recovery-dispatcher")
        assert sent == [recovery_payload]
        with db.owner.connect() as conn:
            published = conn.execute(
                text(
                    "SELECT published_at FROM research_outbox_events WHERE delivery_no=1 AND run_id=:run"
                ),
                {"run": task.run_id},
            ).scalar_one()
        assert published is not None
        wait_until(
            lambda: (
                get_task(db.app, db.a.context, task.task_id)["status"] in {"failed", "succeeded"}
            ),
            "recovery delivery was not processed",
            timeout=180,
        )
        with db.owner.connect() as conn:
            recovered = conn.execute(
                text(
                    "SELECT status,error_code,fencing_token,lease_owner FROM research_runs WHERE id=:run"
                ),
                {"run": task.run_id},
            ).one()
            events = conn.execute(
                text(
                    "SELECT event_type,payload FROM research_task_events WHERE task_id=:task ORDER BY seq"
                ),
                {"task": task.task_id},
            ).all()
            side_effects = conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM research_outbox_events WHERE run_id=:run),"
                    "(SELECT count(*) FROM research_reports r JOIN research_runs x "
                    "ON x.task_id=r.task_id AND x.workspace_id=r.workspace_id WHERE x.id=:run),"
                    "(SELECT count(*) FROM tool_operations WHERE run_id=:run)"
                ),
                {"run": task.run_id},
            ).one()
        assert recovered.fencing_token > first_fence
        if persist_checkpoint:
            assert int(recovered_checkpoint.read_text()) == recovered.fencing_token
        assert recovered.status == "failed" and recovered.error_code == "model_unavailable"
        assert recovered.lease_owner is None
        running = [event for event in events if event.event_type == "running"]
        assert len(running) == 2
        assert running[0].payload["owner"] == claimed.lease_owner
        assert running[1].payload["owner"].startswith("recovered-final@localhost:")
        assert tuple(side_effects) == (2, 0, 0)
        assert outbox[0].event_type == "research.run"
        recovery_fence = recovered.fencing_token
        duplicate = producer.send_task("cr.research.run", args=[sent[0]], queue="cr-infrastructure")
        wait_until(
            lambda: (
                (
                    f"Task cr.research.run[{duplicate.id}] raised unexpected: "
                    "ResearchTaskError('run_fenced')"
                )
                in read_log(second_cwd)
            ),
            "duplicate did not settle after the production retry bound",
            timeout=180,
        )
        with db.owner.connect() as conn:
            after_duplicate = conn.execute(
                text("SELECT status,fencing_token,lease_owner FROM research_runs WHERE id=:run"),
                {"run": task.run_id},
            ).one()
            duplicate_counts = conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM research_task_events WHERE run_id=:run "
                    "AND event_type='running'),"
                    "(SELECT count(*) FROM research_reports r JOIN research_runs x "
                    "ON x.task_id=r.task_id AND x.workspace_id=r.workspace_id WHERE x.id=:run),"
                    "(SELECT count(*) FROM tool_operations WHERE run_id=:run)"
                ),
                {"run": task.run_id},
            ).one()
        assert after_duplicate.status == recovered.status == "failed"
        assert after_duplicate.fencing_token == recovery_fence
        assert after_duplicate.lease_owner is None
        assert tuple(duplicate_counts) == (2, 0, 0)
    finally:
        producer.close()
        if first.poll() is None:
            stop_worker(first, kill=True)
        if second is not None:
            stop_worker(second, kill=True)
    assert not (first_cwd / ".env").exists() and not (second_cwd / ".env").exists()

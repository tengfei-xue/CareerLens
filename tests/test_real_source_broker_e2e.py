"""Real Redis/Celery broker worker E2E for the fixed public source acquisition.

Boundary actually proven (nothing wider):

* a real Celery worker *process* pulls ``cr.research.run`` off a disposable
  loopback Redis broker, claims the run through the production ``claim_run``
  path, and executes ``execute_claimed_run`` itself - the test never calls
  ``execute_claimed_run`` directly, so broker consumption is real;
* the original cases fetch the fixed public GitHub raw commit URL over the
  real network; recorded-* cases instead load the hash-verified public snapshot
  to isolate crash/recovery assertions from external network availability;
* snapshot/chunks/publication land in a filesystem-backed synthetic object
  store (never MinIO) and the ledger rows are written to a disposable
  loopback PostgreSQL;
* the API readback path is exercised in-process afterwards for the same run.

The crash-before-ACK case also restores the original delivery through Kombu,
then proves that a second real consumer cannot republish the committed report.
Not claimed: real MinIO/S3, real model vendor or model-quality.
"""

import json
import os
import pathlib
import subprocess
import sys
import time
import uuid

import pytest
from broker_test_isolation import broker_client
from broker_test_isolation import broker_key_prefix as broker_key_prefix
from cr_core.research.tasks import (
    create_task,
    dispatch_one,
    get_task,
    schedule_expired_research_deliveries,
)
from sqlalchemy import text
from test_database import db as db

pytestmark = pytest.mark.integration

# The isolated runner mounts the HEAD archive at /workspace but executes this
# driver from /case, so derive ROOT from the mounted sources rather than from
# this file's location. The local default stays the repository root.
CONTAINER_ROOT = pathlib.Path("/workspace")
ROOT = (
    CONTAINER_ROOT
    if (CONTAINER_ROOT / "packages" / "core" / "src").is_dir()
    else pathlib.Path(__file__).resolve().parents[1]
)
FIXED_URL = (
    "https://raw.githubusercontent.com/langchain-ai/langgraph/"
    "a24fc97778fca67cfac4cd3fc63e508ee1d29f59/README.md"
)
EXPECTED_CONTENT_SHA256 = "3a13e257af1216962d53d72414a7f44ac1fc5cea34d994bdff60ea2a3b045933"


def wait_until(predicate, message: str, timeout: float = 180.0, interval: float = 0.3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    pytest.fail(message)


def read_log(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


@pytest.mark.parametrize(
    "delivery_case",
    [
        "success",
        "report-before-ack",
        "recorded-report-before-ack",
        "recorded-checkpoint-before-report",
        "lost-before-claim",
    ],
)
def test_real_broker_worker_acquires_fixed_public_snapshot(db, delivery_case, broker_key_prefix):
    crash_before_ack = delivery_case in {"report-before-ack", "recorded-report-before-ack"}
    crash_after_checkpoint = delivery_case == "recorded-checkpoint-before-report"
    run_root = os.environ.get("BROKER_E2E_RUN_DIR")
    if not all(
        (
            run_root,
            os.environ.get("SYNTHETIC_STORE_DIR"),
            os.environ.get("BROKER_E2E_SHIM"),
            os.environ.get("BROKER_E2E_REDIS_URL"),
            os.environ.get("local_embedding_dir"),
        )
    ):
        pytest.skip("真实 broker/embedding 集成门禁未就绪")
    run_dir = pathlib.Path(os.environ["BROKER_E2E_RUN_DIR"]) / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    store_dir = pathlib.Path(os.environ["SYNTHETIC_STORE_DIR"])
    shim = pathlib.Path(os.environ["BROKER_E2E_SHIM"])
    redis_url = os.environ["BROKER_E2E_REDIS_URL"]
    model_dir = os.environ["local_embedding_dir"]

    # 1. a real durable run + outbox payload (production create_task path)
    task = create_task(
        db.app,
        db.a.context,
        "LangGraph",
        task_id=uuid.uuid4(),
        input_snapshot={"goal": "LangGraph", "source_urls": [FIXED_URL]},
    )
    with db.owner.begin() as conn:
        payload = conn.execute(
            text("SELECT payload FROM research_outbox_events WHERE run_id=:run"),
            {"run": task.run_id},
        ).scalar_one()
        # Keep the outbox dispatcher out of this test: the message is sent below.
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-"
                "(CAST(:seconds AS integer) * interval '1 second') WHERE published_at IS NULL"
            ),
            {
                "seconds": 360
                if delivery_case == "lost-before-claim" or crash_after_checkpoint
                else 0
            },
        )
    assert payload["generation"] == 1

    client = broker_client(redis_url, broker_key_prefix)
    assert client.ping()
    from celery import Celery

    producer = Celery(
        "cr-producer",
        broker=redis_url,
        backend=redis_url,
        result_backend_transport_options={"global_keyprefix": broker_key_prefix},
        broker_transport_options={
            "global_keyprefix": broker_key_prefix,
            "socket_connect_timeout": 3,
            "socket_timeout": 5,
            "visibility_timeout": 3,
        },
    )
    if delivery_case == "lost-before-claim":
        with db.owner.connect() as conn:
            original = conn.execute(
                text(
                    "SELECT id,payload,published_at FROM research_outbox_events WHERE run_id=:run"
                ),
                {"run": task.run_id},
            ).one()
        lost = producer.send_task("cr.research.run", args=[payload], queue="cr-infrastructure")
        # No consumer exists yet: physically remove the accepted broker message
        # to simulate broker data loss after the immutable publication fact.
        accepted = json.loads(client.rpop("cr-infrastructure"))
        assert accepted["headers"]["id"] == lost.id
        assert client.llen("cr-infrastructure") == client.hlen("unacked") == 0
        assert get_task(db.app, db.a.context, task.task_id)["status"] == "queued"
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
        sent = []

        def publish_recovery(recovery_payload):
            sent.append(recovery_payload)
            producer.send_task(
                "cr.research.run", args=[recovery_payload], queue="cr-infrastructure"
            )

        assert dispatch_one(db.app, db.a.context, publish_recovery, owner="lost-message-dispatcher")
        assert len(sent) == 1 and sent[0]["delivery_no"] == 1
        assert {key: value for key, value in sent[0].items() if key != "delivery_no"} == payload
        assert client.llen("cr-infrastructure") == 1

    # 2. real Celery worker *process*; sitecustomize installs the object shim
    site_dir = run_dir / "worker-site"
    site_dir.mkdir(parents=True, exist_ok=True)
    (site_dir / "sitecustomize.py").write_text(shim.read_text(encoding="utf-8"), encoding="utf-8")
    cwd = run_dir / "worker-cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    assert not (cwd / ".env").exists(), "the worker must not discover a project .env"

    worker_env = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.pathsep.join(
            (
                str(site_dir),
                str(ROOT / "packages/core/src"),
                str(ROOT / "apps/api/src"),
                str(ROOT / "apps/worker/src"),
                str(ROOT / "tests"),
            )
        ),
        "PYTHONIOENCODING": "utf-8",
        "database_url": db.app.url.render_as_string(hide_password=False),
        "redis_url": redis_url,
        "BROKER_E2E_KEY_PREFIX": broker_key_prefix,
        "minio_endpoint": "http://127.0.0.1:1",
        "minio_access_key": "synthetic",
        "minio_secret_key": "synthetic",
        "minio_bucket": "cr-synthetic-broker-e2e",
        "research_model_dir": model_dir,
        "SYNTHETIC_STORE_DIR": str(store_dir),
    }
    log_path = run_dir / "worker.log"
    marker = run_dir / "committed-report.id"
    if crash_before_ack:
        worker_env["BROKER_E2E_REPORT_MARKER"] = str(marker)
    if delivery_case.startswith("recorded-"):
        snapshot_dir = ROOT / ".local/live-source-02/downloaded-live-snapshot"
        assert (snapshot_dir / "snapshot.bin").is_file(), (
            "recorded crash test requires pinned assets"
        )
        worker_env["BROKER_E2E_RECORDED_SNAPSHOT"] = str(snapshot_dir)
    graph_marker = run_dir / "graph-checkpoint.json"
    resume_marker = run_dir / "graph-resume.json"
    if crash_after_checkpoint:
        worker_env["BROKER_E2E_GRAPH_CHECKPOINT"] = str(graph_marker)
    log = log_path.open("wb")
    worker = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "broker_redelivery_app",
            "worker",
            "--pool=solo",
            "--concurrency=1",
            "--loglevel=INFO",
            "--without-gossip",
            "--without-mingle",
            "--without-heartbeat",
            "-n",
            "realsrc@localhost",
        ],
        cwd=cwd,
        env=worker_env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_until(lambda: "ready" in read_log(log_path), "the worker never became ready")

        if delivery_case != "lost-before-claim":
            message = producer.send_task(
                "cr.research.run", args=[payload], queue="cr-infrastructure"
            )

        if crash_after_checkpoint:
            wait_until(lambda: graph_marker.exists(), "graph checkpoint barrier was not reached")
            worker.kill()
            worker.wait(timeout=15)
            assert worker.returncode != 0
            with db.owner.begin() as conn:
                assert (
                    conn.execute(
                        text("SELECT count(*) FROM checkpoints WHERE thread_id=:run"),
                        {"run": str(task.run_id)},
                    ).scalar_one()
                    > 0
                )
                assert (
                    conn.execute(
                        text("SELECT count(*) FROM research_reports WHERE run_id=:run"),
                        {"run": task.run_id},
                    ).scalar_one()
                    == 0
                )
                conn.execute(
                    text(
                        "UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"
                    ),
                    {"run": task.run_id},
                )
            assert schedule_expired_research_deliveries(db.app, db.a.context) == 0
            with db.owner.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE research_runs SET lease_until=now()-interval '31 seconds' WHERE id=:run"
                    ),
                    {"run": task.run_id},
                )
            assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
            assert dispatch_one(
                db.app,
                db.a.context,
                lambda recovery: producer.send_task(
                    "cr.research.run", args=[recovery], queue="cr-infrastructure"
                ),
                owner="graph-checkpoint-recovery",
            )
            worker_env.pop("BROKER_E2E_GRAPH_CHECKPOINT")
            worker_env["BROKER_E2E_GRAPH_RESUME"] = str(resume_marker)
            worker = subprocess.Popen(
                worker.args, cwd=cwd, env=worker_env, stdout=log, stderr=subprocess.STDOUT
            )

        # 3. the run must reach a terminal state *through the broker consumer*
        wait_until(
            lambda: (
                get_task(db.app, db.a.context, task.task_id)["status"] in {"succeeded", "failed"}
            ),
            "the worker never finished the brokered run",
            timeout=300,
        )
        status = get_task(db.app, db.a.context, task.task_id)["status"]
        assert status == "succeeded", read_log(log_path)[-2000:]

        # 4. the worker log proves a real consumer executed the task. The ledger
        # flips to succeeded inside the task while Celery writes its own
        # "succeeded in Ns" line just after, so wait for the consumer line instead
        # of racing it.
        if crash_before_ack:
            wait_until(lambda: marker.exists(), "worker never reached the report commit barrier")
            wait_until(lambda: client.hlen("unacked") == 1, "committed delivery was not unacked")
            worker.kill()
            worker.wait(timeout=15)
            assert worker.returncode != 0
            assert client.hlen("unacked") == 1
        else:
            wait_until(
                lambda: "succeeded in" in read_log(log_path).lower(),
                "the worker never logged a successful task result",
                timeout=60,
            )
        log_text = read_log(log_path)
        assert "Task cr.research.run[" in log_text, "the worker never received the task"
        if not crash_before_ack:
            assert "succeeded in" in log_text.lower()

        # 5. Live or explicitly recorded acquisition landed the pinned public bytes.
        with db.owner.connect() as conn:
            version = (
                conn.execute(
                    text(
                        "SELECT id,commit_sha,content_hash,storage_format,manifest_sha256,index_status "
                        "FROM source_versions WHERE workspace_id=:w AND commit_sha=:commit"
                    ),
                    {"w": db.a.w, "commit": "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"},
                )
                .mappings()
                .one()
            )
            chunks = conn.execute(
                text("SELECT count(*) FROM chunks WHERE workspace_id=:w AND source_version_id=:v"),
                {"w": db.a.w, "v": version["id"]},
            ).scalar_one()
        assert version["commit_sha"] == "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
        assert version["content_hash"] == EXPECTED_CONTENT_SHA256
        assert version["storage_format"] == "sha256-v1"
        assert version["manifest_sha256"] and len(version["manifest_sha256"]) == 64
        assert version["index_status"] == "ready"
        assert chunks > 0

        # 6. the object store was written by the worker process, not this process
        keys = (store_dir / "keys.jsonl").read_text(encoding="utf-8").splitlines()
        ops = [json.loads(line) for line in keys]
        assert any(op["op"] == "put" and op["key"].endswith("manifest.json") for op in ops)
        assert any(op["op"] == "put" and op["key"].endswith("snapshot.bin") for op in ops)
        assert any(op["op"] == "get" for op in ops), "publication must read back its own writes"

        # 7. the report is readable through the production readback path. This run is
        # research-v1 (deterministic), so its report lives in research_reports rather
        # than model_report_publications; load_task_report routes by graph version.
        from cr_core.research.report import load_task_report

        report = load_task_report(db.app, db.a.context, task.task_id)
        assert report["body_json"]["goal"] == "LangGraph"
        assert report["citations"]
        if crash_after_checkpoint:
            assert json.loads(resume_marker.read_text()) == json.loads(graph_marker.read_text())
            with db.owner.connect() as conn:
                state = conn.execute(
                    text("SELECT status,fencing_token FROM research_runs WHERE id=:run"),
                    {"run": task.run_id},
                ).one()
                reports = conn.execute(
                    text("SELECT count(*) FROM research_reports WHERE run_id=:run"),
                    {"run": task.run_id},
                ).scalar_one()
            assert tuple(state) == ("succeeded", 2) and reports == 1
        if delivery_case == "lost-before-claim":
            with db.owner.connect() as conn:
                outbox = conn.execute(
                    text(
                        "SELECT id,payload,published_at FROM research_outbox_events "
                        "WHERE run_id=:run ORDER BY delivery_no"
                    ),
                    {"run": task.run_id},
                ).all()
                state = conn.execute(
                    text("SELECT status,fencing_token FROM research_runs WHERE id=:run"),
                    {"run": task.run_id},
                ).one()
                recovery_events = (
                    conn.execute(
                        text(
                            "SELECT payload FROM research_task_events WHERE run_id=:run "
                            "AND event_type='research_delivery_scheduled'"
                        ),
                        {"run": task.run_id},
                    )
                    .scalars()
                    .all()
                )
            assert len(outbox) == 2 and tuple(outbox[0]) == tuple(original)
            assert outbox[1].payload == sent[0] and outbox[1].published_at is not None
            assert tuple(state) == ("succeeded", 1)
            assert recovery_events == [{"delivery_no": 1, "event_id": str(outbox[1].id)}]
        if crash_before_ack:
            assert str(report["id"]) == marker.read_text(encoding="utf-8")

            def publication_state():
                with db.owner.connect() as conn:
                    run = conn.execute(
                        text(
                            "SELECT status,fencing_token,lease_owner,finished_at,error_code "
                            "FROM research_runs WHERE id=:run"
                        ),
                        {"run": task.run_id},
                    ).one()
                    events = conn.execute(
                        text(
                            "SELECT event_type,payload FROM research_task_events "
                            "WHERE run_id=:run ORDER BY seq"
                        ),
                        {"run": task.run_id},
                    ).all()
                    reports = conn.execute(
                        text("SELECT count(*) FROM research_reports WHERE task_id=:task"),
                        {"task": task.task_id},
                    ).scalar_one()
                return tuple(run), [tuple(event) for event in events], reports

            before = publication_state()
            assert before[0][:3] == ("succeeded", 1, None)
            assert before[2] == 1
            assert [event[0] for event in before[1]].count("running") == 1
            assert [event[0] for event in before[1]].count("succeeded") == 1
            with producer.connection_for_read() as consumer:
                channel = consumer.channel()
                try:

                    def restored():
                        channel.qos.restore_visible()
                        return client.llen("cr-infrastructure") == 1

                    wait_until(restored, "original committed delivery was not restored", timeout=30)
                finally:
                    channel.close()
            restored_message = json.loads(client.lindex("cr-infrastructure", 0))
            assert restored_message["headers"]["id"] == message.id
            assert restored_message["properties"]["delivery_info"]["redelivered"] is True
            assert client.hlen("unacked") == 0
            worker_env.pop("BROKER_E2E_REPORT_MARKER")
            recovery_log_path = run_dir / "recovery-worker.log"
            recovery_log = recovery_log_path.open("wb")
            try:
                worker = subprocess.Popen(
                    worker.args,
                    cwd=cwd,
                    env=worker_env,
                    stdout=recovery_log,
                    stderr=subprocess.STDOUT,
                )
                wait_until(
                    lambda: (
                        (
                            f"Task cr.research.run[{message.id}] raised unexpected: "
                            "ResearchTaskError('run_fenced')"
                        )
                        in read_log(recovery_log_path)
                    ),
                    "original committed delivery did not settle at the production retry bound",
                    timeout=210,
                )
                assert publication_state() == before
                assert load_task_report(db.app, db.a.context, task.task_id) == report
                wait_until(lambda: client.hlen("unacked") == 0, "duplicate was not settled")
                assert client.llen("cr-infrastructure") == 0
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait(timeout=15)
                recovery_log.close()
        producer.close()
    finally:
        log.close()
        if worker.poll() is None:
            worker.terminate()
            try:
                worker.wait(timeout=15)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=15)

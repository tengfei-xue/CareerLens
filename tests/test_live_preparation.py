"""Explicit opt-in. Real embedding, S3, broker, worker and one paid preparation."""

import os
from contextlib import contextmanager
from uuid import UUID

import pytest
from broker_test_isolation import broker_key_prefix as broker_key_prefix
from celery import Celery
from cr_api.main import create_app
from cr_core.config import Settings
from cr_core.preparation_budget import GrantTerms
from cr_core.research.tasks import dispatch_one, get_task
from cr_core.research.user_questions import UserAnswer
from cr_core.sources.embedding import remote_embedding_from_env
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import read_evidence
from cr_core.storage import storage_client
from cr_worker.dispatcher import discover_targets
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_database import db as db
from test_model_v2_broker_redelivery import (
    broker as broker,
)
from test_model_v2_broker_redelivery import (
    read_log,
    start_worker,
    stop_worker,
    wait_until,
    worker_env,
)
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_preparation_execution import preparation
from test_source_publication import artifact as artifact
from test_task_user_interaction import request

from scripts.preparation_budget import manage_budget

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_LIVE_PREPARATION") != "1",
        reason="requires explicit authorization for chat, embeddings and storage",
    ),
]
SERVICE_FIELDS = (
    "minio_endpoint",
    "minio_access_key",
    "minio_secret_key",
    "minio_bucket",
    "chat_provider",
    "chat_base_url",
    "chat_api_key",
    "chat_model",
)
OUTPUTS = ["gap_report", "skill_recommendations", "interview_checklist"]


@contextmanager
def _objects(settings, workspace):
    client = storage_client(settings)
    bucket = settings.minio_bucket
    prefix = f"sources/{workspace}/"

    def keys():
        result = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=10)
        assert not result.get("IsTruncated")
        return [item["Key"] for item in result.get("Contents", [])]

    try:
        assert not keys() and not client.get_bucket_versioning(Bucket=bucket).get("Status")
        try:
            yield SnapshotObjects(client, bucket)
        finally:
            for key in keys():
                assert key.startswith(prefix) and key.split("/")[-1] in {
                    "manifest.json",
                    "chunks.json",
                    "snapshot.bin",
                }
                client.delete_object(Bucket=bucket, Key=key)
            assert not keys()
            print("MinIO synthetic prefix empty")
    finally:
        client.close()


def _review(client, draft):
    converted = client.post(
        f"/v1/interview-preparation-plans/{draft['id']}/research-plan",
        json={"digest": draft["digest"], "use_model": True},
    )
    assert converted.status_code == 201, converted.status_code
    task_id = converted.json()["task_id"]
    url = f"/v1/research-tasks/{task_id}"
    for batch in (1, 2):
        view = client.get(url + "/interaction").raise_for_status().json()
        assert view["available"] and view["interaction"]["batch_no"] == batch
        kwargs = {}
        if batch == 2:
            kwargs["answers"] = [
                UserAnswer(question_id=q["id"], status="unsure")
                for q in view["interaction"]["questions"]
            ]
        body = request(view, final=True, **kwargs).model_dump(mode="json")
        saved = client.post(url + "/interaction/submit", json=body).raise_for_status().json()
        assert saved["continuation"] == ("answer_questions" if batch == 1 else "review_plan")
    plan = client.get(url + "/model-plan").raise_for_status().json()
    consent = plan["snapshot"]["plan"]["model_consent"]
    assert consent["limits"]["request_limit"] == 1
    assert consent["processing"]["model"] == os.environ["LIVE_CHAT_MODEL"]
    decision = {"revision": plan["revision"], "digest": plan["digest"], "decision": "confirmed"}
    result = client.post(url + "/model-plan/decision", json=decision).raise_for_status().json()
    assert result["task_status"] == "queued"
    return UUID(task_id), UUID(plan["run_id"])


def _dispatch(db, broker, identity, task_id, services):
    cwd = broker.base / "preparation"
    env = worker_env(db, broker, cwd) | services
    producer = Celery(
        "live-preparation",
        broker=broker.url,
        broker_transport_options={"global_keyprefix": env["BROKER_E2E_KEY_PREFIX"]},
    )
    worker = start_worker(broker, cwd, env, "preparation@localhost")
    try:
        wait_until(lambda: "ready" in read_log(cwd), "worker startup", timeout=60)
        assert identity in discover_targets(db.app)

        def publish(payload):
            producer.send_task("cr.research.run", args=[payload], queue="cr-infrastructure")

        assert dispatch_one(db.app, identity, publish, owner="preparation-acceptance")
        wait_until(
            lambda: get_task(db.app, identity, task_id)["status"] not in {"queued", "running"},
            "worker completion",
            timeout=420,
            interval=1,
        )
        state = get_task(db.app, identity, task_id)
        if state["status"] != "succeeded":
            with db.owner.connect() as conn:
                detail = conn.execute(
                    text("""SELECT payload->>'failure_stage',payload->>'failure_value'
                        FROM research_task_events WHERE task_id=:task AND payload ? 'failure_stage'
                        ORDER BY seq DESC LIMIT 1"""),
                    {"task": task_id},
                ).first()
            pytest.fail(f"worker: {state['status']} {state.get('error_code')} {detail}")
        wait_until(lambda: "succeeded in" in read_log(cwd), "worker acknowledgement", timeout=20)
    finally:
        stop_worker(worker, kill=False)
        producer.close()


def _report(client, task_id, published):
    url = f"/v1/research-tasks/{task_id}"
    report = client.get(url + "/report").raise_for_status().json()
    assert report == client.get(url + "/report").json()
    body = report["body_json"]["preparation"]
    assert [section["kind"] for section in body["sections"]] == OUTPUTS
    assert body["overview"]["verdict"] and body["focus_points"] and body["suggested_actions"]
    assert report["citations"]
    for citation in report["citations"]:
        assert UUID(citation["source_version_id"]) == published.source_version_id
        source = client.get(url + f"/citations/{citation['chunk_id']}/source").raise_for_status()
        assert citation["quote"] in source.text
    schedule = client.get("/v1/preparation-schedule").raise_for_status().json()
    imported = (
        client.post(
            "/v1/preparation-schedule/import-report",
            json={"task_id": str(task_id), "expected_revision": schedule["revision"]},
        )
        .raise_for_status()
        .json()
    )
    assert imported["imported_count"] == sum(len(s["items"]) for s in body["sections"]) > 0
    print(
        "sections, citations, imported actions:",
        len(OUTPUTS),
        len(report["citations"]),
        imported["imported_count"],
    )


def test_live_preparation(db, tmp_path, broker, local_headers, authenticate_as, artifact):
    services = {field: os.environ["LIVE_" + field.upper()] for field in SERVICE_FIELDS}
    embeddings = {
        field: os.environ.get("LIVE_" + field.upper())
        for field in (
            "embedding_provider",
            "embedding_base_url",
            "embedding_model",
            "embedding_api_key",
            "embedding_dimension",
            "embedding_proxy",
        )
    }
    settings = Settings(
        _env_file=None,
        **services,
        **embeddings,
        database_url=db.app.url.render_as_string(hide_password=False),
        migration_database_url=db.owner.url.render_as_string(hide_password=False),
        redis_url=broker.url,
        preparation_model_policy_file=tmp_path / "policy.json",
        recovery_key_file=tmp_path / "recovery.json",
    )
    identity, draft = preparation(db, db.a.context, deliverables=OUTPUTS)
    terms = GrantTerms(requests=1, days=1)
    assert manage_budget(settings, identity, terms, apply=True)["remaining"] == 1
    with _objects(settings, identity.workspace_id) as objects:
        content = "LangGraph durable execution checkpoint recovery"
        run, _, _ = artifact(content, max_chars=128)
        backend = remote_embedding_from_env(settings.embedding_provider, settings)
        published = publish_bundle(run, db.app, identity, objects, embedding=backend)
        hits = search_hybrid(db.app, identity, "LangGraph checkpoint", backend)
        assert hits[0].source_version_id == published.source_version_id
        assert read_evidence(db.app, identity, objects, hits[0]) == content
        print("real embedding publication, hybrid retrieval and source verification passed")
        authenticate_as(identity)
        with TestClient(create_app(settings), headers=local_headers) as client:
            task_id, run_id = _review(client, draft)
            _dispatch(db, broker, identity, task_id, services)
            _report(client, task_id, published)
    with db.owner.connect() as conn:
        usage = conn.execute(
            text("""SELECT cost_status,reported_input_tokens,reported_output_tokens,
            reported_estimate_micro FROM usage_ledger u JOIN tool_operations o
                ON (o.workspace_id,o.id)=(u.workspace_id,u.operation_id) WHERE o.run_id=:run"""),
            {"run": run_id},
        ).one()
        assert usage.cost_status == "REPORTED"
        assert usage.reported_input_tokens > 0 and usage.reported_output_tokens > 0
        assert 0 < usage.reported_estimate_micro <= 262144
        print("reported input/output tokens, estimate in micro CNY:", *usage[1:])
        for table in ("tool_attempts", "model_report_publications"):
            assert (
                conn.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE run_id=:run"), {"run": run_id}
                )
                == 1
            )
    assert manage_budget(settings, identity, terms)["status"] == "exhausted"

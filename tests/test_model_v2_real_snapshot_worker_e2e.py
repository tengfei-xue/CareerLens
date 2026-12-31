"""Production v2 worker with recorded and opt-in live source acquisition.

The source bytes and local ONNX embeddings are real. PostgreSQL, publication,
hybrid retrieval, evidence sealing and report readback use production paths. The
default case replaces network acquisition with the recorded snapshot. The opt-in
live case uses production acquisition against one fixed public GitHub raw commit.
S3 defaults to the in-memory SyntheticS3 test double. Setting RUN_REAL_MINIO=1
switches both the fixture and the worker Settings to the same real S3 endpoint,
region, credentials and bucket; database and Redis stay on the controlled test
configuration. The model response is one scripted tool call derived from the
actual worker payload. After publication, the unmodified FastAPI app reads the
same v2 report through the production task-report route.
"""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from botocore.exceptions import ClientError
from cr_api.main import create_app
from cr_core.config import Settings, get_settings
from cr_core.research import workflow
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_v2 import ADAPTER_VERSION
from cr_core.research.planning import ProfileInput
from cr_core.research.report import load_published_report
from cr_core.research.tasks import get_task
from cr_core.research.workflow import execute_claimed_run, is_model_v2_run
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import load_snapshot
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_model_planning import synthetic_config
from test_model_v2_real_snapshot_publication import (
    EXPECTED_COMMIT,
    EXPECTED_CONTENT_SHA256,
    SNAPSHOT,
    assert_recorded_snapshot,
    make_running,
    publication_row,
    run_url,
)
from test_research_planning import profile_input
from test_source_publication import SyntheticS3

pytestmark = [pytest.mark.integration, pytest.mark.local_model]

LOCAL_HEADERS = {
    "Host": "127.0.0.1:8000",
    "Origin": "http://127.0.0.1:3000",
    "Cookie": "cr-session=" + "t" * 43,
}

# Dedicated, explicit workspace so a restricted IAM policy can target
# sources/<E2E_WORKSPACE_ID>/ exactly instead of a random per-run uuid.
E2E_WORKSPACE_ID = UUID(os.environ.get("E2E_WORKSPACE_ID", "5f0c2b74-3a19-4e8d-9b62-7c4a1d0e83f5"))
E2E_ACTOR_ID = UUID(os.environ.get("E2E_ACTOR_ID", "c1a7e5d3-9b24-4f68-8a30-2d6e5b7c9f41"))


@pytest.fixture(autouse=True)
def isolated_workspace(db):
    """Pin real-S3 IAM identity; isolate each in-memory store's database identity."""

    saved = db.a
    workspace, actor = (
        (E2E_WORKSPACE_ID, E2E_ACTOR_ID)
        if os.environ.get("RUN_REAL_MINIO") == "1"
        else (uuid4(), uuid4())
    )
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"u": actor, "subject": str(actor)},
        )
        conn.execute(
            text(
                "INSERT INTO workspaces(id,name) VALUES (:w,'real snapshot worker fixture') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"w": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "SELECT :id,:w,:u,'owner' "
                "WHERE NOT EXISTS (SELECT 1 FROM memberships "
                "WHERE workspace_id=:w AND user_id=:u)"
            ),
            {"id": uuid4(), "w": workspace, "u": actor},
        )
    db.a = SimpleNamespace(w=workspace, u=actor, context=WorkspaceContext(workspace, actor))
    try:
        yield
    finally:
        db.a = saved


@pytest.fixture(scope="module")
def snapshot_dir():
    if not (SNAPSHOT / "snapshot.bin").is_file():
        pytest.skip("UNVERIFIED real snapshot: .local/live-source-02/downloaded-live-snapshot")
    return SNAPSHOT


@pytest.fixture(scope="module")
def model_dir():
    root = os.environ.get("local_embedding_dir")
    if not root or not Path(root).is_dir():
        pytest.skip("UNVERIFIED real local model: set local_embedding_dir; never download")
    return Path(root)


SYNTHETIC_BUCKET = "synthetic-private-bucket"
SYNTHETIC_ENDPOINT = "http://127.0.0.1:1"


@dataclass(frozen=True)
class ObjectStoreChoice:
    """One object store plus the exact S3 fields the worker Settings must reuse."""

    store: SnapshotObjects
    s3: dict[str, str]


def _object_store_config(db, *, real_minio=None, settings=None, client=None):
    """Resolve the object store and its S3 settings; real S3 only behind an explicit gate."""
    if real_minio is None:
        real_minio = os.environ.get("RUN_REAL_MINIO") == "1"
    if not real_minio:
        return ObjectStoreChoice(
            SnapshotObjects(SyntheticS3(db.app if db is not None else None), SYNTHETIC_BUCKET),
            {
                "minio_endpoint": SYNTHETIC_ENDPOINT,
                "minio_region": "us-east-1",
                "minio_access_key": "synthetic",
                "minio_secret_key": "synthetic",
                "minio_bucket": SYNTHETIC_BUCKET,
            },
        )
    resolved = get_settings() if settings is None else settings
    resolved_client = storage_client(resolved) if client is None else client
    return ObjectStoreChoice(
        SnapshotObjects(resolved_client, resolved.minio_bucket),
        {
            "minio_endpoint": resolved.minio_endpoint,
            "minio_region": resolved.minio_region,
            "minio_access_key": resolved.minio_access_key.get_secret_value(),
            "minio_secret_key": resolved.minio_secret_key.get_secret_value(),
            "minio_bucket": resolved.minio_bucket,
        },
    )


@pytest.fixture
def object_store(db):
    return _object_store_config(db)


def confirmed_v2_run(db, snapshot):
    request_data = profile_input()
    request_data["goal"] = "LangGraph"
    request_data["job"]["text"] = "LangGraph Pregel workflow and graph state"
    request_data["source_urls"] = [run_url(snapshot)]
    request = ProfileInput.model_validate(request_data)
    account_id = add_account(db)
    task_id = uuid4()
    draft = create_model_plan(
        db.app, db.a.context, task_id, request, account_id, synthetic_config(), quota()
    )
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    lease = make_running(db, task_id, confirmed)
    return SimpleNamespace(task_id=task_id, run_id=lease.run_id, goal=lease.goal, lease=lease)


class PayloadEchoTransport:
    """Return one fixed tool call for exactly the evidence received from the worker."""

    def __init__(self):
        self.posts = 0
        self.evidence = []
        self.claims = []

    async def send(self, payload, config):
        self.posts += 1
        envelope = json.loads(payload)
        document = json.loads(envelope["messages"][1]["content"])
        self.evidence = document["evidence"]
        assert self.evidence, "the worker must pass real hybrid-retrieval evidence to the model"
        self.claims = [
            {
                "kind": "extract",
                "text": evidence["text"],
                "citations": [{"evidence_id": evidence["evidence_id"]}],
            }
            for evidence in self.evidence
        ]
        return json.dumps(
            {
                "model": config.model,
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "function": {
                                        "name": "submit_research_report",
                                        "arguments": json.dumps(
                                            {"claims": self.claims, "unknowns": []},
                                            ensure_ascii=False,
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
            ensure_ascii=False,
        ).encode()


def _readback_store(choice, settings, *, client=None):
    """Build a fresh store for post-worker readback; the worker closed its own client."""
    if client is None:
        worker_client = choice.store.client
        if hasattr(worker_client, "gets"):
            # SyntheticS3: new handle, same backing bytes, so readback sees what was written.
            client = SyntheticS3(getattr(worker_client, "engine", None))
            client.data = worker_client.data
        else:
            client = storage_client(settings)
    return SnapshotObjects(client, choice.s3["minio_bucket"])


def _assert_publication_ledger_link(db, run) -> None:
    """Minimal task-local proof: one publication -> its operation -> its usage row.

    Deliberately narrow: it does not re-test republish reuse, control-state
    fencing or any other P1-3 ledger scenario.
    """

    with db.owner.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT o.status AS op_status,o.run_id,u.cost_status,"
                    "u.held_cost_micro,u.reserved_cost_micro,"
                    "(SELECT count(*) FROM usage_ledger u2 "
                    " WHERE u2.workspace_id=o.workspace_id AND u2.operation_id=o.id) "
                    "AS usage_rows "
                    "FROM model_report_publications p "
                    "JOIN tool_operations o "
                    "ON o.workspace_id=p.workspace_id AND o.id=p.operation_id "
                    "LEFT JOIN usage_ledger u "
                    "ON u.workspace_id=o.workspace_id AND u.operation_id=o.id "
                    "WHERE p.workspace_id=:workspace AND p.run_id=:run"
                ),
                {"workspace": db.a.w, "run": run.run_id},
            )
            .mappings()
            .all()
        )

    assert len(rows) == 1, rows
    row = rows[0]
    assert str(row["run_id"]) == str(run.run_id)
    assert row["op_status"] == "SUCCEEDED"
    assert row["usage_rows"] == 1
    assert row["cost_status"] in {"REPORTED", "UNKNOWN"}
    assert row["held_cost_micro"] is not None and row["held_cost_micro"] >= 0
    if row["cost_status"] != "RECONCILED":
        assert row["held_cost_micro"] == row["reserved_cost_micro"]


def _assert_restricted_identity_denied(settings, workspace_id) -> None:
    """Real-mode only: the worker's own identity must be denied outside its prefix.

    The successful publication/readback above is the positive control for the
    same credentials. Denial evidence is mandatory in real mode: missing
    preconditions fail hard instead of skipping.
    """

    allowed = os.environ.get("DENIAL_ALLOWED_PREFIX")
    key = os.environ.get("DENIAL_SCOPE_KEY")
    verifier_key = os.environ.get("DENIAL_VERIFIER_ACCESS_KEY")
    verifier_secret = os.environ.get("DENIAL_VERIFIER_SECRET_KEY")
    assert allowed, "DENIAL_ALLOWED_PREFIX is required for real-MinIO denial evidence"
    # The policy prefix must equal this run's pinned workspace prefix exactly.
    expected = f"sources/{workspace_id}/"
    assert allowed == expected, (
        f"DENIAL_ALLOWED_PREFIX must equal the pinned workspace prefix "
        f"{expected!r}, got {allowed!r}"
    )
    assert key, "DENIAL_SCOPE_KEY is required for real-MinIO denial evidence"
    assert verifier_key and verifier_secret, (
        "DENIAL_VERIFIER_ACCESS_KEY/SECRET_KEY are required for real-MinIO denial evidence"
    )
    # The allowed prefix comes from the policy definition; it is never inferred
    # from the randomly generated workspace id of this run.
    assert not key.startswith(allowed), (
        f"denial key {key!r} must be outside the restricted prefix {allowed!r}"
    )

    verifier = storage_client(
        Settings(
            _env_file=None,
            database_url=settings.database_url.get_secret_value(),
            redis_url="redis://127.0.0.1:1",
            minio_endpoint=settings.minio_endpoint,
            minio_region=settings.minio_region,
            minio_access_key=verifier_key,
            minio_secret_key=verifier_secret,
            minio_bucket=settings.minio_bucket,
        )
    )
    try:
        head = verifier.head_object(Bucket=settings.minio_bucket, Key=key)
    finally:
        verifier.close()
    # Precondition: the object exists and a separately authorised identity sees it.
    assert head["ResponseMetadata"]["HTTPStatusCode"] == 200

    restricted = storage_client(settings)
    try:
        with pytest.raises(ClientError) as denied:
            restricted.get_object(Bucket=settings.minio_bucket, Key=key)
    finally:
        restricted.close()

    metadata = denied.value.response.get("ResponseMetadata", {})
    safe = {
        "code": denied.value.response.get("Error", {}).get("Code"),
        "status": metadata.get("HTTPStatusCode"),
        "request_id": metadata.get("RequestId"),
    }
    assert safe["code"] == "AccessDenied", safe
    assert safe["status"] == 403, safe


def _run_worker_case(db, model_dir, choice, monkeypatch, snapshot, *, offline_acquisition):
    run = confirmed_v2_run(db, snapshot)
    assert is_model_v2_run(db.app, db.a.context, run.lease)
    store = choice.store
    assert choice.s3["minio_bucket"] == store.bucket

    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        **choice.s3,
        local_research_api_enabled=True,
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    # Worker settings must carry the same pinned identity as the DB fixture.
    assert settings.research_workspace_id == str(db.a.w)
    assert settings.research_actor_id == str(db.a.u)
    transport = PayloadEchoTransport()
    monkeypatch.setenv("research_model_dir", str(model_dir))
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr(workflow, "storage_client", lambda _: store.client)
    if offline_acquisition:
        monkeypatch.setattr(workflow, "acquire_markdown", lambda _: snapshot)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", lambda: transport)

    outcome = execute_claimed_run(db.app, db.a.context, run.lease)
    # The worker closes its storage client on exit, so readback needs a new one.
    readback = _readback_store(choice, settings)

    try:
        assert outcome.get("report_id"), outcome
        assert outcome.get("operation_id"), outcome
        assert get_task(db.app, db.a.context, run.task_id)["status"] == "succeeded"
        assert transport.posts == 1
        assert transport.evidence

        publication = publication_row(db, run)
        assert str(publication.report_id) == outcome["report_id"]
        assert str(publication.operation_id) == outcome["operation_id"]
        assert publication.readback_sha256 == publication.manifest_sha256
        _assert_publication_ledger_link(db, run)

        report = load_published_report(db.app, db.a.context, run.run_id)
        assert report["body_json"]["adapter"] == ADAPTER_VERSION
        assert report["body_json"]["schema_version"] == "research-report-v1"
        assert report["body_json"]["goal"] == run.goal
        assert report["body_json"]["unknowns"] == []
        assert len(report["citations"]) == len(transport.evidence)

        transported_quotes = {item["text"] for item in transport.evidence}
        citation_identities = [
            (str(citation["source_version_id"]), str(citation["chunk_id"]))
            for citation in report["citations"]
        ]
        assert len(citation_identities) == len(set(citation_identities))
        source_ids = {str(citation["source_id"]) for citation in report["citations"]}
        version_ids = {version_id for version_id, _ in citation_identities}
        assert len(source_ids) == 1
        assert len(version_ids) == 1

        with db.owner.connect() as conn:
            version_rows = (
                conn.execute(
                    text(
                        "SELECT id,source_id,content_hash,commit_sha,index_status "
                        "FROM source_versions WHERE workspace_id=:workspace"
                    ),
                    {"workspace": db.a.w},
                )
                .mappings()
                .all()
            )
            chunk_rows = (
                conn.execute(
                    text(
                        "SELECT id,source_version_id,locator_json,content_hash "
                        "FROM chunks WHERE workspace_id=:workspace"
                    ),
                    {"workspace": db.a.w},
                )
                .mappings()
                .all()
            )

        versions = {str(row["id"]): row for row in version_rows}
        chunks = {(str(row["source_version_id"]), str(row["id"])): row for row in chunk_rows}
        assert len(versions) == len(version_rows) == 1
        assert len(chunks) == len(chunk_rows) == len(citation_identities)
        version = versions[next(iter(version_ids))]
        assert str(version["source_id"]) == next(iter(source_ids))
        assert version["content_hash"] == EXPECTED_CONTENT_SHA256
        assert version["commit_sha"] == EXPECTED_COMMIT
        assert version["index_status"] == "ready"

        snapshot_text = snapshot.verify()
        for citation in report["citations"]:
            identity = (str(citation["source_version_id"]), str(citation["chunk_id"]))
            assert identity in chunks
            chunk = chunks[identity]
            locator = citation["locator_json"]
            assert locator["source"]["commit_sha"] == EXPECTED_COMMIT
            assert locator["snapshot_sha256"] == EXPECTED_CONTENT_SHA256
            assert hashlib.sha256(citation["quote"].encode()).hexdigest() == locator["chunk_sha256"]
            assert snapshot_text[locator["char_start"] : locator["char_end"]] == citation["quote"]
            assert (
                snapshot.raw[locator["byte_start"] : locator["byte_end"]]
                == citation["quote"].encode()
            )
            assert chunk["locator_json"] == locator
            assert chunk["content_hash"] == locator["chunk_sha256"]
            reference = EvidenceReference(
                source_id=citation["source_id"],
                source_version_id=citation["source_version_id"],
                chunk_id=citation["chunk_id"],
                text=citation["quote"],
                locator=locator,
            )
            assert read_evidence(db.app, db.a.context, readback, reference) == citation["quote"]
            assert citation["quote"] in transported_quotes
    finally:
        # Close the readback handle even when an assertion above fails.
        readback.client.close()

    expected_api_report = jsonable_encoder(report)
    with TestClient(create_app(settings)) as client:
        response = client.get(
            f"/v1/research-tasks/{run.task_id}/report",
            headers=LOCAL_HEADERS,
        )
        assert response.status_code == 200, response.text
        api_report = response.json()
        assert api_report == expected_api_report
        assert api_report["report_id"] == outcome["report_id"]
        assert api_report["report_id"] == str(publication.report_id)
        assert api_report["operation_id"] == outcome["operation_id"]
        assert api_report["operation_id"] == str(publication.operation_id)
        assert api_report["task_id"] == str(run.task_id)
        assert api_report["run_id"] == str(run.run_id)
        assert api_report["result_sha256"] == publication.result_sha256
        assert api_report["readback_sha256"] == publication.readback_sha256
        assert api_report["body_json"] == report["body_json"]
        assert api_report["citations"] == expected_api_report["citations"]
        for citation in api_report["citations"]:
            locator = citation["locator_json"]
            assert locator["source"]["commit_sha"] == EXPECTED_COMMIT
            assert locator["snapshot_sha256"] == EXPECTED_CONTENT_SHA256

        repeated = client.get(
            f"/v1/research-tasks/{run.task_id}/report",
            headers=LOCAL_HEADERS,
        )
        assert repeated.status_code == 200, repeated.text
        assert repeated.json() == api_report

    # The worker must close the client it opened; readback used a separate one.
    if hasattr(store.client, "closed"):
        assert store.client.closed is True
    if hasattr(readback.client, "closed"):
        assert readback.client.closed is True
    # SyntheticS3 records calls; a real S3 client exposes neither attribute.
    if hasattr(readback.client, "gets"):
        assert readback.client.gets
    # The SyntheticS3 double cannot prove denial; only a real store runs this.
    if not hasattr(store.client, "gets"):
        _assert_restricted_identity_denied(settings, db.a.w)


def test_v2_worker_publishes_recorded_real_snapshot_report_with_one_transport_send(
    db, snapshot_dir, model_dir, object_store, monkeypatch
):
    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    _run_worker_case(db, model_dir, object_store, monkeypatch, snapshot, offline_acquisition=True)


@pytest.mark.live_source
@pytest.mark.skipif(
    os.environ.get("run_live_source") != "1",
    reason="set run_live_source=1 to fetch the fixed public GitHub raw commit",
)
def test_v2_worker_live_acquires_fixed_public_snapshot(
    db, snapshot_dir, model_dir, object_store, monkeypatch
):
    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    assert run_url(snapshot) == (
        f"https://raw.githubusercontent.com/langchain-ai/langgraph/{EXPECTED_COMMIT}/README.md"
    )
    _run_worker_case(db, model_dir, object_store, monkeypatch, snapshot, offline_acquisition=False)

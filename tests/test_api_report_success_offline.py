"""API success payload over a REAL public snapshot v1 workflow result.

Provenance labels for every result in this module:

- REAL public snapshot: ``.local/live-source-02/downloaded-live-snapshot/`` is a
  downloaded copy of ``langchain-ai/langgraph`` ``README.md`` at commit
  ``a24fc97778fca67cfac4cd3fc63e508ee1d29f59``, re-hashed against its own
  ``verification.json``/``readback.json`` before use. Nothing is refetched.
- acquire_markdown disk substitution: the ONLY replaced I/O is the network fetch.
- SYNTHETIC object store: ``SyntheticS3`` in-memory client. No MinIO/S3 call.
- Real PostgreSQL, real local ONNX embeddings, real PostgresSaver checkpoints.
- NOT quality evaluation: no relevance, recall, ranking or answer-quality claim.

The API surface under test is the unmodified ``cr_api.main.create_app`` served by
``TestClient``; no route, model or dependency is patched.
"""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.config import Settings
from cr_core.research.planning import ProfileInput
from cr_core.research.plans import create_plan, decide_plan
from cr_core.research.report import load_report
from cr_core.research.tasks import claim_run
from cr_core.research.workflow import execute_claimed_run
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.snapshot import load_snapshot
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_database import db as db
from test_source_publication import SyntheticS3

pytestmark = [pytest.mark.integration, pytest.mark.local_model]

SNAPSHOT = Path(__file__).resolve().parents[1] / ".local/live-source-02/downloaded-live-snapshot"
EXPECTED_COMMIT = "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
GOAL = "LangGraph"
LABELS = (
    "REAL public snapshot langchain-ai/langgraph README.md @ "
    + EXPECTED_COMMIT
    + " / SYNTHETIC object store / acquire_markdown disk substitution / "
    + "SYNTHETIC job text + profile / NOT quality evaluation"
)
LOCAL_HEADERS = {
    "Origin": "http://127.0.0.1:3000",
    "Sec-Fetch-Site": "same-site",
    "Host": "127.0.0.1:8000",
    "Cookie": "cr-session=" + "t" * 43,
}


@pytest.fixture(autouse=True)
def isolated_workspace(db):
    """Admin provisions only a fresh SYNTHETIC actor/space; runtime stays cr_app."""
    saved = db.a
    workspace, actor = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject)"
            ),
            {"u": actor, "subject": str(actor)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'real snapshot api fixture')"),
            {"w": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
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
    if not root:
        pytest.skip("UNVERIFIED real local model: set local_embedding_dir; never download")
    return Path(root)


@pytest.fixture
def store(db):
    return SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")


def assert_recorded_snapshot(snapshot_dir, snapshot):
    verification = json.loads((snapshot_dir / "verification.json").read_text(encoding="utf-8"))
    readback = json.loads((snapshot_dir / "readback.json").read_text(encoding="utf-8"))
    assert verification["success"] is True
    assert verification["snapshot_sha256"] == snapshot.metadata.content_sha256
    assert snapshot.metadata.source.commit_sha == EXPECTED_COMMIT
    assert snapshot.verify()
    for name, recorded in readback["artifact_hashes"].items():
        assert hashlib.sha256((snapshot_dir / name).read_bytes()).hexdigest() == recorded, name


def api_settings(db, store, *, workspace, actor):
    """Same real database, controlled identity pinned to one workspace/actor pair."""
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
        local_research_api_enabled=True,
        research_workspace_id=str(workspace),
        research_actor_id=str(actor),
    )


def other_identity(db, *, workspace):
    """A second real actor in the same workspace, and an actor in another workspace."""
    same_workspace_actor = uuid4()
    other_workspace, other_actor = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject)"
            ),
            {"u": same_workspace_actor, "subject": str(same_workspace_actor)},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member')"
            ),
            {"id": uuid4(), "w": workspace, "u": same_workspace_actor},
        )
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject)"
            ),
            {"u": other_actor, "subject": str(other_actor)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'other real snapshot workspace')"),
            {"w": other_workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": other_workspace, "u": other_actor},
        )
    return same_workspace_actor, other_workspace, other_actor


def profile_input(url):
    return ProfileInput.model_validate(
        {
            "goal": GOAL,
            "profile": [{"statement": "Pregel", "evidence_status": "insufficient"}],
            "job": {"title": "合成岗位", "text": GOAL},
            "source_urls": [url],
        }
    )


def run_real_snapshot_workflow(db, snapshot_dir, model_dir, store, snapshot):
    """create_plan -> decide_plan -> claim_run -> execute_claimed_run."""
    request = profile_input(snapshot.metadata.request_url)
    task_id = uuid4()
    draft = create_plan(db.app, db.a.context, task_id, request)
    assert draft["task_status"] == "waiting_user"
    confirmed = decide_plan(
        db.app, db.a.context, UUID(draft["task_id"]), 1, draft["digest"], "confirmed"
    )
    assert confirmed["task_status"] == "queued"
    lease = claim_run(db.app, db.a.context, UUID(draft["run_id"]), "api-real-snapshot-worker")

    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    os.environ["research_model_dir"] = str(model_dir)
    import cr_core.config
    import cr_core.research.workflow as workflow

    original_settings = cr_core.config.get_settings
    original_storage = workflow.storage_client
    original_acquire = workflow.acquire_markdown
    cr_core.config.get_settings = lambda: settings
    workflow.storage_client = lambda _: store.client
    workflow.acquire_markdown = lambda _: snapshot
    try:
        outcome = execute_claimed_run(db.app, db.a.context, lease)
    finally:
        cr_core.config.get_settings = original_settings
        workflow.storage_client = original_storage
        workflow.acquire_markdown = original_acquire
    assert outcome["report_id"]
    return task_id, outcome["report_id"]


def test_api_report_success_payload_matches_real_snapshot_workflow(
    db, snapshot_dir, model_dir, store, record_testsuite_property
):
    record_testsuite_property("api_report_success", LABELS)
    record_testsuite_property("api_report_success_database", db.database)

    snapshot = load_snapshot(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    task_id, report_id = run_real_snapshot_workflow(db, snapshot_dir, model_dir, store, snapshot)

    settings = api_settings(db, store, workspace=db.a.w, actor=db.a.u)
    with TestClient(create_app(settings)) as client:
        # 1) Task status is the real terminal success of the workflow.
        status_response = client.get(f"/v1/research-tasks/{task_id}", headers=LOCAL_HEADERS)
        assert status_response.status_code == 200, status_response.text
        status_body = status_response.json()
        assert status_body["status"] == "succeeded"
        assert status_body["run_status"] == "succeeded"
        assert status_body["error_code"] is None
        assert UUID(status_body["id"]) == task_id
        assert status_body["goal"] == GOAL
        assert status_body["cancel_requested"] is False
        assert status_body["pause_requested"] is False

        # 2) Report payload agrees with the direct database read, citation by citation.
        report_response = client.get(f"/v1/research-tasks/{task_id}/report", headers=LOCAL_HEADERS)
        assert report_response.status_code == 200, report_response.text
        report = report_response.json()
        direct = load_report(db.app, db.a.context, task_id)
        assert report["id"] == str(report_id) == str(direct["id"])
        assert report["body_json"]["adapter"] == "deterministic-copy-v1"
        assert report["body_json"]["schema_version"] == "research-report-v1"
        assert report["body_json"] == direct["body_json"]
        assert report["body_json"]["claims"]
        assert report["citations"]
        assert len(report["citations"]) == len(report["body_json"]["claims"])

        def keyed(citations):
            # load_report returns UUID objects; the JSON transport returns strings.
            return {(str(c["claim_id"]), c["ordinal"]): c for c in citations}

        api_citations = keyed(report["citations"])
        direct_citations = keyed(direct["citations"])
        assert set(api_citations) == set(direct_citations)
        for key, citation in api_citations.items():
            stored = direct_citations[key]
            assert citation["source_id"] == str(stored["source_id"])
            assert citation["source_version_id"] == str(stored["source_version_id"])
            assert citation["chunk_id"] == str(stored["chunk_id"])
            assert citation["quote"] == stored["quote"]
            assert citation["locator_json"] == stored["locator_json"]
            # JSON transport must not rewrite the real snapshot digest or slices.
            assert (
                hashlib.sha256(citation["quote"].encode()).hexdigest()
                == citation["locator_json"]["chunk_sha256"]
            )
            original = snapshot.verify()
            locator = citation["locator_json"]
            assert original[locator["char_start"] : locator["char_end"]] == citation["quote"]
            assert (
                snapshot.raw[locator["byte_start"] : locator["byte_end"]]
                == citation["quote"].encode()
            )

        # 3) Repeated GET is byte-stable JSON.
        again = client.get(f"/v1/research-tasks/{task_id}/report", headers=LOCAL_HEADERS)
        assert again.status_code == 200
        assert again.json() == report

        # 5) Requests without a local session are refused before data access.
        unauthenticated = {key: value for key, value in LOCAL_HEADERS.items() if key != "Cookie"}
        assert (
            client.get(f"/v1/research-tasks/{task_id}", headers=unauthenticated).status_code == 401
        )
        assert (
            client.get(f"/v1/research-tasks/{task_id}/report", headers=unauthenticated).status_code
            == 401
        )

        # 4) Foreign identities get the same 404 and no existence leak.
        same_workspace_actor, other_workspace, other_actor = other_identity(db, workspace=db.a.w)
        for workspace, actor in (
            (db.a.w, same_workspace_actor),
            (other_workspace, other_actor),
        ):
            other = TestClient(
                create_app(api_settings(db, store, workspace=workspace, actor=actor))
            )
            with other:
                for path in (
                    f"/v1/research-tasks/{task_id}",
                    f"/v1/research-tasks/{task_id}/report",
                ):
                    denied = other.get(path, headers=LOCAL_HEADERS)
                    assert denied.status_code == 404, (path, denied.text)
                    body = denied.json()
                    assert body["error"]["code"] in {"TASK_NOT_FOUND", "REPORT_NOT_FOUND"}
                    assert str(task_id) not in denied.text
                    assert report["citations"][0]["quote"] not in denied.text
    record_testsuite_property("api_report_success_citations", len(report["citations"]))

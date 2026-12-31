"""One opt-in successful S3 Final real-service joint path.

This test uses one PostgreSQL database, one Redis broker, one real Celery
worker process, the fixed public LangGraph source, real MinIO worker
credentials, and one real DeepSeek request. The worker consumes the v2 run
through Celery; this process does not call ``execute_claimed_run`` directly.

Recovery and redelivery matrices are intentionally out of scope here. Their
separate evidence remains in the approved G1-C records.
"""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.request
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import redis as redis_lib
from cr_api.main import create_app
from cr_core.config import Settings
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_v2 import ADAPTER_VERSION
from cr_core.research.planning import ProfileInput
from cr_core.research.report import load_published_report
from cr_core.research.tasks import get_task
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_database import db as db
from test_model_v2_live_provider_e2e import (
    LIVE_QUOTA,
    _add_live_account,
    _assert_publication_ledger_link,
    _live_config,
)
from test_model_v2_real_snapshot_publication import publication_row
from test_research_planning import profile_input

FIXED_URL = (
    "https://raw.githubusercontent.com/langchain-ai/langgraph/"
    "a24fc97778fca67cfac4cd3fc63e508ee1d29f59/README.md"
)
EXPECTED_COMMIT = "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
EXPECTED_CONTENT_SHA256 = "3a13e257af1216962d53d72414a7f44ac1fc5cea34d994bdff60ea2a3b045933"
E2E_WORKSPACE_ID = UUID("5f0c2b74-3a19-4e8d-9b62-7c4a1d0e83f5")
E2E_ACTOR_ID = UUID("c1a7e5d3-9b24-4f68-8a30-2d6e5b7c9f41")
LOCAL_HEADERS = {
    "Host": "127.0.0.1:8000",
    "Origin": "http://127.0.0.1:3000",
    "Cookie": "cr-session=" + "t" * 43,
}


@pytest.mark.skipif(
    os.environ.get("RUN_FINAL_REAL_SERVICE_JOINT") != "1",
    reason=("final real-service joint test is opt-in: set RUN_FINAL_REAL_SERVICE_JOINT=1"),
)
@pytest.mark.integration
def test_final_real_service_joint_success(db):
    if not os.environ.get("DEEPSEEK_API_KEY"):
        pytest.fail("DEEPSEEK_API_KEY is required for the final joint run")
    if os.environ.get("RUN_REAL_MINIO") != "1":
        pytest.fail("RUN_REAL_MINIO=1 is required for the final joint run")

    redis_url = os.environ["FINAL_JOINT_REDIS_URL"]
    run_dir = pathlib.Path(os.environ["FINAL_JOINT_RUN_DIR"])
    model_dir = pathlib.Path(os.environ["research_model_dir"])
    if not model_dir.is_dir():
        pytest.fail("the locked local embedding model directory is missing")

    workspace, actor, saved_identity = _pin_workspace(db)
    try:
        worker_env = _worker_environment(db, redis_url, model_dir)
        client = redis_lib.Redis.from_url(redis_url, socket_connect_timeout=3)
        assert client.ping()
        client.close()

        account_id = _add_live_account(db)
        request_data = profile_input()
        request_data["goal"] = "LangGraph"
        request_data["job"]["text"] = "LangGraph Pregel workflow and graph state"
        request_data["source_urls"] = [FIXED_URL]
        request = ProfileInput.model_validate(request_data)
        config = _live_config()
        task_id = uuid4()
        draft = create_model_plan(
            db.app,
            db.a.context,
            task_id,
            request,
            account_id,
            config,
            LIVE_QUOTA,
        )
        confirmed = decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            config,
        )
        run_id = UUID(str(confirmed["run_id"]))

        with db.owner.begin() as conn:
            payload = conn.execute(
                text(
                    "SELECT payload FROM research_outbox_events "
                    "WHERE workspace_id=:workspace AND run_id=:run "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"workspace": workspace, "run": run_id},
            ).scalar_one()
            conn.execute(
                text(
                    "UPDATE research_outbox_events SET published_at=now() "
                    "WHERE workspace_id=:workspace AND run_id=:run "
                    "AND published_at IS NULL"
                ),
                {"workspace": workspace, "run": run_id},
            )
        assert UUID(payload["run_id"]) == run_id
        assert UUID(payload["workspace_id"]) == workspace
        assert UUID(payload["actor_id"]) == actor

        worker_log = run_dir / "joint-worker.log"
        worker_cwd = run_dir / "joint-worker-cwd"
        worker_cwd.mkdir(parents=True, exist_ok=True)
        assert not (worker_cwd / ".env").exists()
        with worker_log.open("wb") as log:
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
                    "final-joint@localhost",
                ],
                cwd=worker_cwd,
                env=worker_env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        try:
            _wait_until(
                lambda: "ready" in _read_log(worker_log),
                "Celery worker did not become ready",
                timeout=45,
            )
            from celery import Celery

            producer = Celery(
                "cr-final-joint-producer",
                broker=redis_url,
                backend=redis_url,
                broker_transport_options={
                    "socket_connect_timeout": 3,
                    "socket_timeout": 5,
                },
            )
            producer.send_task(
                "cr.research.run",
                args=[payload],
                queue="cr-infrastructure",
            )
            _wait_until(
                lambda: (
                    get_task(db.app, db.a.context, task_id)["status"] in {"succeeded", "failed"}
                ),
                "brokered v2 run did not reach a terminal state",
                timeout=420,
            )
            state = get_task(db.app, db.a.context, task_id)
            assert state["status"] == "succeeded", _read_log(worker_log)[-4000:]
            _wait_until(
                lambda: "succeeded in" in _read_log(worker_log).lower(),
                "Celery worker did not log a successful consumption",
                timeout=60,
            )
        finally:
            _stop_process(worker)

        log_text = _read_log(worker_log)
        assert "Task cr.research.run[" in log_text
        assert "succeeded in" in log_text.lower()

        with db.owner.connect() as conn:
            run_row = (
                conn.execute(
                    text(
                        "SELECT r.status,r.graph_version,r.fencing_token,t.status task_status "
                        "FROM research_runs r JOIN research_tasks t "
                        "ON t.workspace_id=r.workspace_id AND t.current_run_id=r.id "
                        "WHERE r.workspace_id=:workspace AND r.id=:run"
                    ),
                    {"workspace": workspace, "run": run_id},
                )
                .mappings()
                .one()
            )
            version = (
                conn.execute(
                    text(
                        "SELECT id,object_key,manifest_sha256,commit_sha,content_hash,index_status "
                        "FROM source_versions WHERE workspace_id=:workspace "
                        "AND commit_sha=:commit"
                    ),
                    {"workspace": workspace, "commit": EXPECTED_COMMIT},
                )
                .mappings()
                .one()
            )
            chunks = conn.execute(
                text(
                    "SELECT count(*) FROM chunks WHERE workspace_id=:workspace "
                    "AND source_version_id=:version"
                ),
                {"workspace": workspace, "version": version["id"]},
            ).scalar_one()
            usage = (
                conn.execute(
                    text(
                        "SELECT u.cost_status,u.reported_input_tokens,"
                        "u.reported_output_tokens,u.held_cost_micro,"
                        "u.reserved_cost_micro "
                        "FROM usage_ledger u JOIN tool_operations o "
                        "ON o.workspace_id=u.workspace_id AND o.id=u.operation_id "
                        "WHERE o.workspace_id=:workspace AND o.run_id=:run"
                    ),
                    {"workspace": workspace, "run": run_id},
                )
                .mappings()
                .one()
            )
            attempts = conn.execute(
                text(
                    "SELECT count(*) FROM tool_attempts "
                    "WHERE workspace_id=:workspace AND run_id=:run"
                ),
                {"workspace": workspace, "run": run_id},
            ).scalar_one()

        assert run_row["status"] == "succeeded"
        assert run_row["task_status"] == "succeeded"
        assert run_row["graph_version"] == "research-model-v2"
        assert version["commit_sha"] == EXPECTED_COMMIT
        assert version["content_hash"] == EXPECTED_CONTENT_SHA256
        assert version["index_status"] == "ready"
        assert chunks > 0
        assert usage["cost_status"] == "REPORTED"
        assert usage["reported_input_tokens"] > 0
        assert usage["reported_output_tokens"] > 0
        assert usage["held_cost_micro"] <= LIVE_QUOTA.cost_limit_micro
        assert attempts == 1
        publication = publication_row(db, SimpleNamespace(run_id=run_id))
        assert publication.readback_sha256 == publication.manifest_sha256
        _assert_publication_ledger_link(db, SimpleNamespace(run_id=run_id))

        settings = _settings_from_worker_env(db, redis_url)
        readback = SnapshotObjects(storage_client(settings), settings.minio_bucket)
        try:
            manifest = readback.client.get_object(
                Bucket=settings.minio_bucket,
                Key=version["object_key"],
            )["Body"].read()
            assert _sha256(manifest) == version["manifest_sha256"]
            report = load_published_report(db.app, db.a.context, run_id)
            assert report["body_json"]["adapter"] == ADAPTER_VERSION
            assert report["citations"]
            for citation in report["citations"]:
                reference = EvidenceReference(
                    source_id=citation["source_id"],
                    source_version_id=citation["source_version_id"],
                    chunk_id=citation["chunk_id"],
                    text=citation["quote"],
                    locator=citation["locator_json"],
                )
                assert (
                    read_evidence(
                        db.app,
                        db.a.context,
                        readback,
                        reference,
                    )
                    == citation["quote"]
                )

            with TestClient(create_app(settings)) as api:
                response = api.get(
                    f"/v1/research-tasks/{task_id}/report",
                    headers=LOCAL_HEADERS,
                )
                assert response.status_code == 200, response.text
                api_report = response.json()
                assert api_report == jsonable_encoder(report)
                assert api_report["task_id"] == str(task_id)
                assert api_report["run_id"] == str(run_id)
                assert api_report["operation_id"] == str(publication.operation_id)

            web_report = {
                "body_json": api_report["body_json"],
                "publication": {
                    "operation_id": api_report["operation_id"],
                    "result_sha256": api_report["result_sha256"],
                    "readback_sha256": api_report["readback_sha256"],
                },
                "citations": api_report["citations"],
            }
            fixture_path = run_dir / "web-report.json"
            fixture_path.write_text(
                json.dumps(web_report, ensure_ascii=False),
                encoding="utf-8",
            )
            node = shutil.which("node")
            assert node, "Node.js is required for the production Web render check"
            node_result = subprocess.run(
                [
                    node,
                    "--experimental-strip-types",
                    str(pathlib.Path(__file__).with_name("render_final_joint_report.mjs")),
                    str(fixture_path),
                ],
                cwd=pathlib.Path(__file__).resolve().parents[1],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
            assert node_result.returncode == 0, node_result.stderr[-2000:]
            web_summary = json.loads(node_result.stdout)
            assert web_summary["status"] == "PASS"

            browser_summary = _run_real_web_service(
                db=db,
                settings=settings,
                worker_env=worker_env,
                run_dir=run_dir,
                task_id=task_id,
                goal=report["body_json"]["goal"],
                job_text=request.job.text,
                api_report=api_report,
            )

            summary = {
                "status": "PASS",
                "task_id": str(task_id),
                "run_id": str(run_id),
                "workspace_id": str(workspace),
                "source_commit": version["commit_sha"],
                "source_content_sha256": version["content_hash"],
                "source_network_route": (
                    "task_scoped_ssh_egress_tunnel_to_fixed_github_host"
                    if os.environ.get("FINAL_JOINT_SOURCE_PROXY_PORT")
                    else "direct_tls"
                ),
                "chunk_count": chunks,
                "attempt_count": attempts,
                "cost_status": usage["cost_status"],
                "reported_input_tokens": usage["reported_input_tokens"],
                "reported_output_tokens": usage["reported_output_tokens"],
                "held_cost_micro": usage["held_cost_micro"],
                "cost_limit_micro": LIVE_QUOTA.cost_limit_micro,
                "publication_result_sha256": str(publication.result_sha256),
                "publication_readback_sha256": str(publication.readback_sha256),
                "citation_count": len(report["citations"]),
                "worker_log_sha256": _sha256(worker_log.read_bytes()),
                "api_report_sha256": _sha256(
                    json.dumps(api_report, ensure_ascii=False, sort_keys=True).encode()
                ),
                "web_markup_bytes": web_summary["markup_bytes"],
                "real_api_web_browser": browser_summary,
                "real_components": [
                    "redis",
                    "celery_worker",
                    "public_source",
                    "minio",
                    "deepseek",
                    "isolated_postgresql",
                    "fastapi",
                    "web_report_renderer",
                ],
            }
            (run_dir / "joint-summary.json").write_text(
                json.dumps(summary, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            print("JOINT_SUMMARY=" + json.dumps(summary, separators=(",", ":")))
        finally:
            readback.client.close()
    finally:
        db.a = saved_identity


def _pin_workspace(db):
    saved = db.a
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"u": E2E_ACTOR_ID, "subject": str(E2E_ACTOR_ID)},
        )
        conn.execute(
            text(
                "INSERT INTO workspaces(id,name) "
                "VALUES (:w,'final real-service joint') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"w": E2E_WORKSPACE_ID},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "SELECT :id,:w,:u,'owner' "
                "WHERE NOT EXISTS (SELECT 1 FROM memberships "
                "WHERE workspace_id=:w AND user_id=:u)"
            ),
            {"id": uuid4(), "w": E2E_WORKSPACE_ID, "u": E2E_ACTOR_ID},
        )
    db.a = SimpleNamespace(
        w=E2E_WORKSPACE_ID,
        u=E2E_ACTOR_ID,
        context=WorkspaceContext(E2E_WORKSPACE_ID, E2E_ACTOR_ID),
    )
    return E2E_WORKSPACE_ID, E2E_ACTOR_ID, saved


def _worker_environment(db, redis_url, model_dir):
    root = pathlib.Path(__file__).resolve().parents[1]
    secret = os.environ["DEEPSEEK_API_KEY"]
    python_path = []
    worker_site = os.environ.get("FINAL_JOINT_WORKER_SITE")
    if worker_site:
        python_path.append(worker_site)
    python_path.extend(
        (
            str(root / "packages/core/src"),
            str(root / "apps/api/src"),
            str(root / "apps/worker/src"),
            str(root / "tests"),
        )
    )
    return {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.pathsep.join(python_path),
        "PYTHONIOENCODING": "utf-8",
        "database_url": db.app.url.render_as_string(hide_password=False),
        "redis_url": redis_url,
        "minio_endpoint": os.environ["minio_endpoint"],
        "minio_access_key": os.environ["minio_access_key"],
        "minio_secret_key": os.environ["minio_secret_key"],
        "minio_bucket": os.environ["minio_bucket"],
        "minio_region": os.environ["minio_region"],
        "research_model_dir": str(model_dir),
        "RUN_REAL_MODEL": "1",
        "FINAL_JOINT_SOURCE_PROXY_PORT": os.environ["FINAL_JOINT_SOURCE_PROXY_PORT"],
        "DEEPSEEK_API_KEY": secret,
    }


def _settings_from_worker_env(db, redis_url):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=redis_url,
        minio_endpoint=os.environ["minio_endpoint"],
        minio_access_key=os.environ["minio_access_key"],
        minio_secret_key=os.environ["minio_secret_key"],
        minio_bucket=os.environ["minio_bucket"],
        minio_region=os.environ["minio_region"],
        local_research_api_enabled=True,
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )


def _run_real_web_service(
    *,
    db,
    settings,
    worker_env,
    run_dir,
    task_id,
    goal,
    job_text,
    api_report,
):
    for port in (8000, 3000, 9223):
        if not _port_free(port):
            pytest.fail(f"joint service port is already occupied: {port}")

    node = shutil.which("node")
    assert node, "Node.js is required for the real Web service"
    browser = _browser_executable()
    root = pathlib.Path(__file__).resolve().parents[1]
    web_root = root / "apps/web"
    next_bin = web_root / "node_modules/next/dist/bin/next"
    assert next_bin.is_file(), "apps/web node_modules is not available"
    run_id = UUID(str(api_report["run_id"]))
    dist_name = f".next-final-joint-{run_id}"
    dist_path = web_root / dist_name
    assert not dist_path.exists(), f"task-owned distDir already exists: {dist_name}"
    relocated_dist = run_dir / dist_name
    assert not relocated_dist.exists(), f"relocated distDir already exists: {dist_name}"
    original_next_manifest = _snapshot_tree(web_root / ".next")
    _write_json(
        run_dir / "original-next-before.json",
        original_next_manifest,
    )
    side_effect_snapshot = _snapshot_next_side_effects(web_root, run_dir)

    api_env = dict(worker_env)
    api_env.pop("DEEPSEEK_API_KEY", None)
    api_env.pop("RUN_REAL_MODEL", None)
    api_env.update(
        {
            "local_research_api_enabled": "1",
            "research_workspace_id": str(db.a.w),
            "research_actor_id": str(db.a.u),
        }
    )
    web_env = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATH": os.environ.get("PATH", ""),
        "NODE_ENV": "development",
        "NEXT_TELEMETRY_DISABLED": "1",
    }
    api_log = (run_dir / "joint-api.log").open("wb")
    web_log = (run_dir / "joint-web.log").open("wb")
    api = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "cr_api.main:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        cwd=root,
        env=api_env,
        stdout=api_log,
        stderr=subprocess.STDOUT,
    )
    web = None
    try:
        _wait_http("http://127.0.0.1:8000/health/ready", timeout=60)
        web = subprocess.Popen(
            [
                node,
                str(next_bin),
                "dev",
                "--webpack",
                "--hostname",
                "127.0.0.1",
                "--port",
                "3000",
            ],
            cwd=web_root,
            env=web_env,
            stdout=web_log,
            stderr=subprocess.STDOUT,
        )
        _wait_http("http://127.0.0.1:3000", timeout=150)

        web_report = {
            "body_json": api_report["body_json"],
            "publication": {
                "operation_id": api_report["operation_id"],
                "result_sha256": api_report["result_sha256"],
                "readback_sha256": api_report["readback_sha256"],
            },
            "citations": api_report["citations"],
        }
        fixture = {
            **web_report,
            "task_id": api_report["task_id"],
            "run_id": api_report["run_id"],
            "goal": goal,
            "job_text": job_text,
        }
        fixture_path = run_dir / "joint-web-fixture.json"
        result_path = run_dir / "joint-web-result.json"
        profile_path = run_dir / "edge-profile"
        fixture_path.write_text(
            json.dumps(fixture, ensure_ascii=False),
            encoding="utf-8",
        )
        browser_result = subprocess.run(
            [
                node,
                str(pathlib.Path(__file__).with_name("final_real_service_browser_acceptance.mjs")),
                browser,
                str(fixture_path),
                str(result_path),
                str(profile_path),
            ],
            cwd=root,
            env=web_env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert browser_result.returncode == 0, browser_result.stderr[-4000:]
        browser_summary = json.loads(browser_result.stdout)
        assert browser_summary["status"] == "PASS"
        return browser_summary
    finally:
        web_tree_cleaned = web is None
        try:
            if web is not None:
                _stop_web_process_tree(web, run_dir)
                web_tree_cleaned = True
        finally:
            try:
                _stop_process(api)
            finally:
                try:
                    if web_tree_cleaned and dist_path.exists():
                        shutil.move(str(dist_path), str(relocated_dist))
                finally:
                    try:
                        _restore_next_side_effects(
                            web_root,
                            run_dir,
                            side_effect_snapshot,
                        )
                    finally:
                        web_log.close()
                        api_log.close()
                        current_next_manifest = _snapshot_tree(web_root / ".next")
                        _write_json(
                            run_dir / "original-next-after.json",
                            current_next_manifest,
                        )
                        assert original_next_manifest == current_next_manifest, (
                            "apps/web/.next changed during isolated Web startup"
                        )


def _snapshot_tree(root):
    if not root.exists():
        return {}
    return {
        path.relative_to(root).as_posix(): {
            "bytes": path.stat().st_size,
            "sha256": _sha256(path.read_bytes()),
        }
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _snapshot_next_side_effects(web_root, run_dir):
    backup_dir = run_dir / "next-side-effect-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    snapshot = {}
    for name in ("next-env.d.ts", "tsconfig.json", "AGENTS.md"):
        path = web_root / name
        if not path.exists():
            snapshot[name] = {"exists": False, "sha256": None}
            continue
        assert path.is_file(), f"Next side-effect path is not a file: {path}"
        content = path.read_bytes()
        backup = backup_dir / name
        backup.write_bytes(content)
        snapshot[name] = {
            "exists": True,
            "sha256": _sha256(content),
            "backup": backup.relative_to(run_dir).as_posix(),
        }
    _write_json(run_dir / "next-side-effects-before.json", snapshot)
    return snapshot


def _restore_next_side_effects(web_root, run_dir, snapshot):
    restored = {}
    for name, before in snapshot.items():
        path = web_root / name
        if before["exists"]:
            backup = run_dir / before["backup"]
            original = backup.read_bytes()
            assert _sha256(original) == before["sha256"]
            changed = not path.is_file() or path.read_bytes() != original
            if changed:
                path.write_bytes(original)
            restored[name] = {
                "exists": path.is_file(),
                "sha256": _sha256(path.read_bytes()),
                "restored": changed,
                "moved_to": None,
            }
        else:
            moved_to = None
            if path.exists():
                assert path.is_file(), f"generated side effect is not a file: {path}"
                destination = run_dir / f"apps-web-{name}.generated"
                assert not destination.exists(), f"generated evidence exists: {destination}"
                shutil.move(str(path), str(destination))
                moved_to = destination.relative_to(run_dir).as_posix()
            restored[name] = {
                "exists": path.exists(),
                "sha256": None,
                "restored": True,
                "moved_to": moved_to,
            }
    _write_json(run_dir / "next-side-effects-after.json", restored)
    for name, before in snapshot.items():
        after = restored[name]
        assert after["exists"] == before["exists"], f"{name} existence was not restored"
        if before["exists"]:
            assert after["sha256"] == before["sha256"], f"{name} content was not restored"


def _stop_web_process_tree(process, run_dir):
    cleanup_log = run_dir / "joint-web-process-tree-cleanup.log"
    try:
        records = _snapshot_process_tree(process.pid)
    except Exception as error:
        cleanup_log.write_text(
            json.dumps(
                {"status": "snapshot_failed", "error": repr(error)},
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        _stop_process(process)
        raise
    cleanup_log.write_text(
        json.dumps(records, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    _stop_process(process)
    _wait_for_process_tree_exit(records, cleanup_log)


def _snapshot_process_tree(root_pid, process_table=None):
    table = (process_table or _windows_process_table)()
    if root_pid not in table:
        return {}
    depths = {root_pid: 0}
    changed = True
    while changed:
        changed = False
        for pid, (parent_pid, _) in table.items():
            if pid in depths or parent_pid not in depths:
                continue
            depths[pid] = depths[parent_pid] + 1
            changed = True
    return {
        pid: {
            "created_filetime_utc": table[pid][1],
            "depth": depth,
        }
        for pid, depth in depths.items()
    }


def _wait_for_process_tree_exit(
    records,
    cleanup_log,
    *,
    timeout=15,
    kill_timeout=5,
    process_table=None,
    kill_tree=None,
    sleep=time.sleep,
    monotonic=time.monotonic,
):
    table_factory = process_table or _windows_process_table
    kill = kill_tree or _kill_process_tree

    def alive_pids():
        current = table_factory()
        return [
            pid
            for pid, record in records.items()
            if current.get(pid, (None, None))[1] == record["created_filetime_utc"]
        ]

    deadline = monotonic() + timeout
    while True:
        alive = alive_pids()
        if not alive:
            return
        if monotonic() >= deadline:
            break
        sleep(0.25)

    ordered = sorted(
        alive,
        key=lambda pid: records[pid]["depth"],
        reverse=True,
    )
    with cleanup_log.open("a", encoding="utf-8") as log:
        log.write("\nforce_terminate_recorded_process_tree=")
        log.write(json.dumps(ordered))
        log.write("\n")
    for pid in ordered:
        kill(pid, log)

    deadline = monotonic() + kill_timeout
    while True:
        remaining = alive_pids()
        if not remaining:
            return
        if monotonic() >= deadline:
            raise RuntimeError(f"web process tree did not exit: {sorted(remaining)}")
        sleep(0.1)


def _windows_process_table():
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    assert powershell, "PowerShell is required to inspect the Web process tree"
    command = (
        "$ErrorActionPreference='Stop'; "
        "@(Get-CimInstance Win32_Process | ForEach-Object { "
        "[pscustomobject]@{pid=[int]$_.ProcessId; "
        "parent_pid=[int]$_.ParentProcessId; "
        "created_filetime_utc=if($null -eq $_.CreationDate){0}"
        "else{[long]$_.CreationDate.ToFileTimeUtc()} } }) | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
    payload = json.loads(result.stdout or "[]")
    rows = payload if isinstance(payload, list) else [payload]
    return {
        int(row["pid"]): (
            int(row["parent_pid"]),
            int(row["created_filetime_utc"]),
        )
        for row in rows
    }


def _kill_process_tree(pid, log):
    result = subprocess.run(
        ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    log.write(
        f"taskkill pid={pid} rc={result.returncode} "
        f"stdout={result.stdout.strip()!r} stderr={result.stderr.strip()!r}\n"
    )


def _write_json(path, value):
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _browser_executable():
    configured = os.environ.get("FINAL_JOINT_BROWSER_EXE")
    candidates = [
        configured,
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for candidate in candidates:
        if candidate and pathlib.Path(candidate).is_file():
            return candidate
    pytest.fail("an installed Edge or Chrome executable is required")


def _port_free(port):
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def _wait_http(url, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status < 500:
                    return
        except Exception:
            time.sleep(0.3)
    pytest.fail(f"service did not become ready: {url}")


def _wait_until(predicate, message, timeout, interval=0.3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    pytest.fail(message)


def _read_log(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def _stop_process(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)


def test_next_side_effect_restore_round_trip(tmp_path):
    web_root = tmp_path / "apps-web"
    web_root.mkdir()
    run_dir = tmp_path / "evidence"
    run_dir.mkdir()
    original_next_env = b'import "./.next/types/routes.d.ts";\n'
    original_tsconfig = b'{"include": [".next/types/**/*.ts"]}\n'
    (web_root / "next-env.d.ts").write_bytes(original_next_env)
    (web_root / "tsconfig.json").write_bytes(original_tsconfig)

    snapshot = _snapshot_next_side_effects(web_root, run_dir)

    (web_root / "next-env.d.ts").write_bytes(b'import "./.next-task/types/routes.d.ts";\n')
    (web_root / "tsconfig.json").write_text(
        '{"include": [".next-task/types/**/*.ts"]}\n',
        encoding="utf-8",
    )
    generated_agents = b"<!-- BEGIN:nextjs-agent-rules -->\n"
    (web_root / "AGENTS.md").write_bytes(generated_agents)

    _restore_next_side_effects(web_root, run_dir, snapshot)

    assert (web_root / "next-env.d.ts").read_bytes() == original_next_env
    assert (web_root / "tsconfig.json").read_bytes() == original_tsconfig
    assert not (web_root / "AGENTS.md").exists()
    assert (run_dir / "apps-web-AGENTS.md.generated").read_bytes() == generated_agents
    assert (run_dir / "next-side-effects-before.json").is_file()
    assert (run_dir / "next-side-effects-after.json").is_file()


def test_web_process_tree_cleanup_precedes_archive(tmp_path, monkeypatch):
    events = []
    web = SimpleNamespace(pid=123)
    records = {
        123: {"created_filetime_utc": 1, "depth": 0},
        124: {"created_filetime_utc": 2, "depth": 1},
    }

    monkeypatch.setattr(
        sys.modules[__name__],
        "_snapshot_process_tree",
        lambda pid: events.append(("snapshot", pid)) or records,
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "_stop_process",
        lambda process: events.append(("stop-root", process.pid)),
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "_wait_for_process_tree_exit",
        lambda snapshot, log: events.append(("wait-tree", snapshot)),
    )

    _stop_web_process_tree(web, tmp_path)
    events.append(("archive", None))

    assert [event[0] for event in events] == [
        "snapshot",
        "stop-root",
        "wait-tree",
        "archive",
    ]


def test_web_process_snapshot_failure_still_stops_root(tmp_path, monkeypatch):
    stopped = []

    def fail_snapshot(pid):
        raise RuntimeError(f"snapshot failed for {pid}")

    monkeypatch.setattr(
        sys.modules[__name__],
        "_snapshot_process_tree",
        fail_snapshot,
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "_stop_process",
        lambda process: stopped.append(process.pid),
    )

    with pytest.raises(RuntimeError, match="snapshot failed"):
        _stop_web_process_tree(SimpleNamespace(pid=321), tmp_path)

    assert stopped == [321]
    assert json.loads((tmp_path / "joint-web-process-tree-cleanup.log").read_text()) == {
        "error": "RuntimeError('snapshot failed for 321')",
        "status": "snapshot_failed",
    }


def test_bounded_process_tree_timeout_kills_only_recorded_pids(tmp_path):
    records = {
        100: {"created_filetime_utc": 10, "depth": 0},
        101: {"created_filetime_utc": 11, "depth": 1},
    }
    live = {100: (1, 10), 101: (100, 11), 999: (1, 99)}
    killed = []

    def process_table():
        return dict(live)

    def kill_tree(pid, log):
        killed.append(pid)
        live.pop(pid, None)

    _wait_for_process_tree_exit(
        records,
        tmp_path / "cleanup.log",
        timeout=0,
        kill_timeout=1,
        process_table=process_table,
        kill_tree=kill_tree,
        sleep=lambda seconds: None,
    )

    assert killed == [101, 100]
    assert 999 in live


def _sha256(value):
    return hashlib.sha256(value).hexdigest()

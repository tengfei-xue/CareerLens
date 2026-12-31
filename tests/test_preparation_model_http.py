"""Opt-in real DB/API/Web consent; synthetic authorization, no paid provider calls."""

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import uvicorn
from cr_api import main
from cr_core.config import Settings
from cr_core.research import workflow
from cr_core.research.model_plans import get_model_plan
from cr_core.research.report import load_report
from cr_core.research.tasks import claim_run
from test_api import research_settings
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_preparation_execution import outbox_count, preparation, source
from test_preparation_model_conversion import answer_config, config
from test_preparation_model_outputs import PreparationTransport
from test_preparation_model_policy import active_config, batch_config
from test_resume_http_browser import private_port, wait_http
from test_source_publication import artifact as artifact


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_PREPARATION_MODEL_HTTP") != "1", reason="opt-in private HTTP browser"
)
@pytest.mark.parametrize("version", ["v3", "v4", "v5"])
def test_model_preparation_confirmation_http_browser(db, artifact, monkeypatch, version):
    root = Path(__file__).resolve().parents[1]
    output = root / ".local" / ("preparation-model-http-" + uuid4().hex[:12])
    output.mkdir()
    identity, draft = preparation(
        db,
        identity=db.a.context,
        deliverables=["gap_report", "skill_recommendations", "interview_checklist"],
    )
    _, _, store = source(db, identity, artifact)
    transport = PreparationTransport()
    worker_settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=os.environ["redis_url"],
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: worker_settings)
    monkeypatch.setattr(workflow, "storage_client", lambda _: store.client)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", lambda: transport)
    monkeypatch.delenv("research_model_dir", raising=False)
    model_config = active_config({"v3": config, "v4": answer_config, "v5": batch_config}[version])
    account_id = add_account(db, provider=model_config.provider, model=model_config.model)
    policy = output / "synthetic-policy.json"
    policy.write_text(
        json.dumps(
            dict(
                account_id=str(account_id),
                config=model_config.model_dump(),
                quota=quota().model_dump(),
            )
        ),
        encoding="utf-8",
    )
    api_port, web_port = private_port(), private_port()
    assert api_port != web_port
    api_origin, web_origin = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{web_port}"
    monkeypatch.setattr(main, "LOCAL_WEB_ORIGIN", web_origin)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=os.environ["redis_url"],
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
        preparation_model_policy_file=str(policy),
    )
    server = uvicorn.Server(
        uvicorn.Config(
            main.create_app(settings), host="127.0.0.1", port=api_port, log_level="warning"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    source_web, web_copy = root / "apps/web", output / "web"
    web_copy.mkdir()
    for directory in ("src", "public"):
        if (source_web / directory).is_dir():
            shutil.copytree(source_web / directory, web_copy / directory)
    for name in (
        "package.json",
        "tsconfig.json",
        "next-env.d.ts",
        "next.config.ts",
        "postcss.config.mjs",
    ):
        shutil.copyfile(source_web / name, web_copy / name)
    modules = web_copy / "node_modules"
    if os.name == "nt":
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path $env:MODEL_LINK -Target $env:MODEL_MODULES | Out-Null",
            ],
            env=dict(
                os.environ,
                MODEL_LINK=str(modules),
                MODEL_MODULES=str(source_web / "node_modules"),
            ),
            capture_output=True,
            timeout=20,
            check=True,
        )
    else:
        modules.symlink_to(source_web / "node_modules", target_is_directory=True)
    clean_env = {
        key: os.environ[key]
        for key in (
            "PATH",
            "SYSTEMROOT",
            "TEMP",
            "TMP",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "LOCALAPPDATA",
            "USERPROFILE",
        )
        if key in os.environ
    }
    clean_env.update(
        NEXT_TELEMETRY_DISABLED="1",
        next_public_api_origin=api_origin,
        api_origin=api_origin,
    )
    web = None
    try:
        thread.start()
        wait_http(f"{api_origin}/v1/interview-preparation-plans/{draft['id']}", None, 30)
        with (output / "web.log").open("wb") as log:
            web = subprocess.Popen(
                [
                    shutil.which("node"),
                    str(source_web / "node_modules/next/dist/bin/next"),
                    "dev",
                    "--webpack",
                    "--hostname",
                    "127.0.0.1",
                    "--port",
                    str(web_port),
                ],
                cwd=web_copy,
                env=clean_env,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            wait_http(f"{web_origin}/research/new?draftId={draft['id']}", web, 60)
            driver_config = output / "config.json"
            driver_config.write_text(
                json.dumps(
                    dict(
                        output=str(output),
                        draft_id=draft["id"],
                        role_id=str(draft["snapshot"]["role"]["id"]),
                        api_origin=api_origin,
                        web_origin=web_origin,
                        version=version,
                        model=model_config.model,
                    )
                ),
                encoding="utf-8",
            )
            # reason=consent UI acceptance; dependency=private API/Web; timeout=60s;
            # poll=process completion; critical_path=true; fallback=fail and cleanup.
            driver = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/preparation_model_http_browser.py"),
                    str(driver_config),
                ],
                cwd=root,
                env=clean_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            (output / "browser.log").write_text(driver.stdout + driver.stderr, encoding="utf-8")
            assert driver.returncode == 0, f"browser failed; see {output}"
            receipt = json.loads(
                (output / "consent-browser-result.json").read_text(encoding="utf-8")
            )
            task_id = UUID(receipt["task_id"])
            saved = get_model_plan(db.app, identity, task_id)
            lease = claim_run(db.app, identity, UUID(saved["run_id"]), "private-model-http-worker")
            outcome = workflow.execute_claimed_run(db.app, identity, lease)
            assert outcome.get("report_id"), outcome
            report = load_report(db.app, identity, task_id)
            assert report["body_json"]["preparation"]["method"] == "model-requirement-actions-v1"
            assert transport.posts == 1
            if version == "v5":
                batches = saved["snapshot"]["answer_batches"]
                assert [batch["batch_no"] for batch in batches] == [1, 2]
                assert batches[0]["answers"][0]["detail"] == "Synthetic checkpoint exercise"
                assert all(answer["status"] == "skipped" for answer in batches[1]["answers"])
                assert saved["revision"] == 2
            elif version == "v4":
                assert saved["revision"] == 2
                assert (
                    saved["snapshot"]["answer_round"]["answers"][0]["detail"]
                    == "Synthetic checkpoint exercise"
                )
            driver_config.write_text(
                json.dumps(
                    dict(
                        output=str(output),
                        task_id=str(task_id),
                        api_origin=api_origin,
                        web_origin=web_origin,
                        draft_digest=draft["digest"],
                    )
                ),
                encoding="utf-8",
            )
            # reason=published model result acceptance; dependency=owned Web/API;
            # timeout=60s; poll=process exit; critical_path=true; fallback=fail+cleanup.
            result_driver = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/preparation_report_http_browser.py"),
                    str(driver_config),
                ],
                cwd=root,
                env=clean_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            (output / "report-browser.log").write_text(
                result_driver.stdout + result_driver.stderr, encoding="utf-8"
            )
            assert result_driver.returncode == 0, f"result browser failed; see {output}"
        saved = get_model_plan(db.app, identity, task_id)
        assert saved["snapshot"]["plan"]["status"] == "confirmed"
        assert saved["snapshot"]["preparation"]["draft_id"] == draft["id"]
        assert outbox_count(db, saved) == 1
    finally:
        if web is not None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(web.pid), "/T", "/F"], capture_output=True, timeout=15
                )
            else:
                web.terminate()
            web.wait(timeout=15)
        server.should_exit = True
        if thread.ident is not None:
            thread.join(timeout=15)
        assert not thread.is_alive()
        if modules.exists():
            modules.rmdir() if os.name == "nt" else modules.unlink()
        (output / "cleanup.json").write_text(
            json.dumps(dict(api_stopped=True, web_stopped=web is None or web.poll() is not None)),
            encoding="utf-8",
        )
    print(f"real_http_model_confirmation_evidence {output}")

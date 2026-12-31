"""Opt-in persisted Worker -> real HTTP -> browser preparation report."""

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
from cr_core.preparation_schedule_service import get_schedule
from cr_core.research.plans import decide_plan
from cr_core.research.report import load_report
from cr_core.research.tasks import claim_run
from cr_core.research.workflow import execute_claimed_run
from test_api import research_settings
from test_database import db as db
from test_preparation_execution import convert, preparation, source
from test_resume_http_browser import private_port, wait_http
from test_roles import new_identity
from test_source_publication import artifact as artifact


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_PREPARATION_REPORT_HTTP") != "1", reason="opt-in private HTTP browser test"
)
def test_preparation_worker_report_http_browser(db, artifact, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    output = root / ".local" / ("preparation-report-http-" + uuid4().hex[:12])
    output.mkdir()
    identity, draft = preparation(
        db, deliverables=["gap_report", "skill_recommendations", "interview_checklist"]
    )
    _, _, store = source(db, identity, artifact)
    task = convert(db, identity, draft)
    task_id = UUID(task["task_id"])
    decide_plan(db.app, identity, task_id, 1, task["digest"], "confirmed")
    lease = claim_run(db.app, identity, UUID(task["run_id"]), "private-http-preparation")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=os.environ["redis_url"],
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    monkeypatch.delenv("research_model_dir", raising=False)
    result = execute_claimed_run(db.app, identity, lease)
    assert result.get("status") == "waiting_user", result
    api_port, web_port = private_port(), private_port()
    assert api_port != web_port
    api_origin, web_origin = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{web_port}"
    monkeypatch.setattr(main, "LOCAL_WEB_ORIGIN", web_origin)
    api_settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=os.environ["redis_url"],
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    server = uvicorn.Server(
        uvicorn.Config(
            main.create_app(api_settings), host="127.0.0.1", port=api_port, log_level="warning"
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
                "New-Item -ItemType Junction -Path $env:PREP_LINK -Target $env:PREP_MODULES | Out-Null",
            ],
            env=dict(
                os.environ,
                PREP_LINK=str(modules),
                PREP_MODULES=str(source_web / "node_modules"),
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
        wait_http(f"{api_origin}/v1/research-tasks/{task_id}/interaction", None, 30)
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
            # Compile both routes before checking draft preservation across tabs.
            wait_http(f"{web_origin}/profile", web, 60)
            wait_http(f"{web_origin}/research/{task_id}/report", web, 60)
            config = {
                "output": str(output),
                "task_id": str(task_id),
                "role_id": draft["snapshot"]["role"]["id"],
                "api_origin": api_origin,
                "web_origin": web_origin,
                "draft_digest": draft["digest"],
            }
            config_path = output / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            question_driver = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/task_questions_http_browser.py"),
                    str(config_path),
                ],
                env=clean_env,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            (output / "questions-browser.log").write_text(
                question_driver.stdout + question_driver.stderr, encoding="utf-8"
            )
            assert question_driver.returncode == 0, f"question browser failed; see {output}"
            lease = claim_run(
                db.app, identity, lease.run_id, "private-http-continued", expected_delivery_no=1
            )
            result = execute_claimed_run(db.app, identity, lease)
            assert result.get("report_id"), result
            saved = load_report(db.app, identity, task_id)
            assert len(saved["body_json"]["preparation"]["sections"]) == 3
            report_text = json.dumps(saved["body_json"], ensure_ascii=False)
            assert all(
                label in report_text
                for label in ("浏览器合成经历", "浏览器合成职责", "浏览器合成结果")
            )
            # reason=browser acceptance, dependency=owned services; timeout60s,
            # poll=process completion, critical_path=true, fallback=fail+cleanup.
            driver = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/preparation_report_http_browser.py"),
                    str(config_path),
                ],
                env=clean_env,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            (output / "browser.log").write_text(driver.stdout + driver.stderr, encoding="utf-8")
            assert driver.returncode == 0, f"browser failed; see {output / 'browser.log'}"
            # reason=persisted schedule browser acceptance; dependency=owned HTTP
            # services; timeout=90s; poll=process completion; critical_path=true;
            # fallback=retain diagnostics and clean up owned services, no restart.
            schedule_driver = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/preparation_schedule_http_browser.py"),
                    str(config_path),
                ],
                env=clean_env,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=90,
            )
            (output / "schedule-browser.log").write_text(
                schedule_driver.stdout + schedule_driver.stderr, encoding="utf-8"
            )
            assert schedule_driver.returncode == 0, (
                f"schedule browser failed; see {output / 'schedule-browser.log'}"
            )
            assert get_schedule(db.app, identity)["revision"] == 10
        assert get_schedule(db.app, new_identity(db))["items"] == []
        assert get_schedule(db.app, db.b.context)["items"] == []
        assert load_report(db.app, identity, task_id)["body_json"] == saved["body_json"]
        (output / "worker-result.json").write_text(
            json.dumps(
                {
                    "report_id": str(saved["id"]),
                    "three_selected_outputs": True,
                    "real_worker_database_http_web": True,
                    "synthetic_source_storage": True,
                    "no_paid_model": True,
                    "draft_digest": draft["digest"],
                }
            ),
            encoding="utf-8",
        )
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
            json.dumps({"api_stopped": True, "web_stopped": web is None or web.poll() is not None}),
            encoding="utf-8",
        )
    print(f"real_http_preparation_evidence {output}")

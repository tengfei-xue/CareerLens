"""Opt-in real API/Web/browser resume; private ports, dedicated DB, no model/worker."""

import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import uvicorn
from cr_api import main
from cr_core.research.planning import ProfileInput
from cr_core.research.plans import create_plan, decide_plan
from cr_core.research.tasks import (
    FencedRunError,
    claim_run,
    get_task,
    request_pause,
)
from sqlalchemy import text
from test_api import research_settings
from test_database import db as db
from test_research_planning import profile_input


def private_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    assert port not in {3000, 3100, 8000}
    return port


def wait_http(url, process, timeout):
    # reason=service readiness, dependency=owned HTTP service, critical_path=true;
    # poll=.5s, timeout supplied, fallback=raise and finally stop owned services.
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process and process.poll() is not None:
            raise RuntimeError("private Web process exited before readiness")
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(0.5)
    raise TimeoutError("private HTTP readiness timeout")


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["legacy", "model"])
@pytest.mark.skipif(
    os.getenv("RUN_RESUME_HTTP_BROWSER") != "1", reason="opt-in private HTTP browser acceptance"
)
def test_resume_http_browser(db, monkeypatch, mode):
    driver_python = os.environ["BROWSER_TEST_PYTHON"]
    root = Path(__file__).resolve().parents[1]
    output = root / ".local" / ("resume-http-" + uuid4().hex[:12])
    output.mkdir()
    if mode == "model":
        from test_model_v2_resume_dispatch import ledger, stopped_run

        run, prepared, transport = stopped_run(db)
        task_id = run.task_id
        model_ledger = ledger(db, run)
    else:
        task_id = uuid4()
        plan = create_plan(
            db.app, db.a.context, task_id, ProfileInput.model_validate(profile_input())
        )
        decide_plan(db.app, db.a.context, task_id, 1, plan["digest"], "confirmed")
        request_pause(db.app, db.a.context, task_id)
    before = get_task(db.app, db.a.context, task_id)
    api_port, web_port = private_port(), private_port()
    assert api_port != web_port
    api_origin, web_origin = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{web_port}"
    monkeypatch.setattr(main, "LOCAL_WEB_ORIGIN", web_origin)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=os.environ["redis_url"],
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    server = uvicorn.Server(
        uvicorn.Config(
            main.create_app(settings), host="127.0.0.1", port=api_port, log_level="warning"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    web_source, web_copy = root / "apps/web", output / "web"
    web_copy.mkdir()
    for directory in ("src", "public"):
        if (web_source / directory).is_dir():
            shutil.copytree(web_source / directory, web_copy / directory)
    for name in (
        "package.json",
        "tsconfig.json",
        "next-env.d.ts",
        "next.config.ts",
        "postcss.config.mjs",
    ):
        shutil.copyfile(web_source / name, web_copy / name)
    modules = web_copy / "node_modules"
    if os.name == "nt":
        junction_env = dict(
            os.environ,
            RESUME_LINK=str(modules),
            RESUME_MODULES=str(web_source / "node_modules"),
        )
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path $env:RESUME_LINK -Target $env:RESUME_MODULES | Out-Null",
            ],
            check=True,
            capture_output=True,
            timeout=20,
            env=junction_env,
        )
    else:
        modules.symlink_to(web_source / "node_modules", target_is_directory=True)
    clean_env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "SYSTEMROOT",
            "TEMP",
            "TMP",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "LOCALAPPDATA",
            "USERPROFILE",
        )
        if k in os.environ
    }
    clean_env.update(
        NEXT_TELEMETRY_DISABLED="1",
        next_public_api_origin=api_origin,
        api_origin=api_origin,
    )
    web = None
    try:
        thread.start()
        wait_http(f"{api_origin}/v1/research-tasks/{task_id}", None, 30)
        with (output / "web.log").open("wb") as log:
            web = subprocess.Popen(
                [
                    shutil.which("node"),
                    str(web_source / "node_modules/next/dist/bin/next"),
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
            wait_http(f"{web_origin}/research/{task_id}/recovery", web, 120)
            config = {
                "output": str(output),
                "task_id": str(task_id),
                "version": before["version"],
                "api_origin": api_origin,
                "web_origin": web_origin,
            }
            (output / "config.json").write_text(json.dumps(config), encoding="utf-8")
            driver = subprocess.run(
                [
                    driver_python,
                    "-X",
                    "utf8",
                    str(
                        root
                        / (
                            "tests/model_recovery_http_browser.py"
                            if mode == "model"
                            else "tests/resume_http_browser.py"
                        )
                    ),
                    str(output / "config.json"),
                ],
                cwd=root,
                env=clean_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=90,
            )
            (output / "browser.log").write_text(driver.stdout + driver.stderr, encoding="utf-8")
            assert driver.returncode == 0, f"browser failed; see {output / 'browser.log'}"
        if mode == "model":
            from test_model_v2_publish_errors import invoke_publish
            from test_model_v2_resume_dispatch import resume_rows

            after = get_task(db.app, db.a.context, task_id)
            assert after["status"] == after["run_status"] == "queued"
            assert after["current_run_id"] == run.run_id
            assert after["version"] == before["version"] + 1
            assert len(resume_rows(db, run)) == 2
            assert ledger(db, run) == model_ledger
            with pytest.raises(FencedRunError):
                claim_run(db.app, db.a.context, run.run_id, "old-model-delivery")
            run.lease = claim_run(
                db.app, db.a.context, run.run_id, "model-recovery-worker", expected_resume_no=1
            )
            invoke_publish(db, run, prepared.operation_id)
            assert transport.posts == 1
            with db.owner.connect() as conn:
                assert (
                    conn.scalar(
                        text("SELECT count(*) FROM model_report_publications WHERE run_id=:r"),
                        {"r": run.run_id},
                    )
                    == 1
                )
            (output / "database-result.json").write_text(
                json.dumps(
                    {
                        "same_run": True,
                        "recovery_outbox_count": 1,
                        "old_delivery_fenced": True,
                        "model_ledger_unchanged": True,
                        "actual_publication": True,
                        "synthetic_model_calls": transport.posts,
                        "paid_calls": 0,
                    }
                ),
                encoding="utf-8",
            )
            print(f"real_model_recovery_evidence {output}")
            return
        after = get_task(db.app, db.a.context, task_id)
        assert after["status"] == after["run_status"] == "queued"
        assert after["current_run_id"] == before["current_run_id"]
        assert after["generation"] == before["generation"]
        assert after["version"] == before["version"] + 1
        assert not after["pause_requested"] and not after["cancel_requested"]
        with db.owner.connect() as conn:
            events = (
                conn.execute(
                    text("SELECT event_type FROM research_task_events WHERE task_id=:t"),
                    {"t": task_id},
                )
                .scalars()
                .all()
            )
            outbox = (
                conn.execute(
                    text("SELECT event_type FROM research_outbox_events WHERE task_id=:t"),
                    {"t": task_id},
                )
                .scalars()
                .all()
            )
        assert events.count("resumed") == 1
        assert outbox.count("research.run") == outbox.count("research.run.delivery") == 1
        with pytest.raises(FencedRunError):
            claim_run(db.app, db.a.context, UUID(plan["run_id"]), "old-delivery")
        lease = claim_run(
            db.app, db.a.context, UUID(plan["run_id"]), "new-delivery", expected_delivery_no=1
        )
        assert lease.run_id == before["current_run_id"]
        (output / "database-result.json").write_text(
            json.dumps(
                {
                    "task_id": str(task_id),
                    "same_run": True,
                    "version_increment": 1,
                    "events": events,
                    "outbox": outbox,
                    "old_delivery_fenced": True,
                    "new_delivery_claimed": True,
                    "no_worker_or_model": True,
                },
                indent=2,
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
        thread.join(timeout=15)
        assert not thread.is_alive(), "private API did not stop"
        # Remove only the junction itself; never recurse into shared dependencies.
        if modules.exists():
            if os.name == "nt":
                modules.rmdir()
            else:
                modules.unlink()
        (output / "cleanup.json").write_text(
            json.dumps({"api_stopped": True, "web_stopped": web is None or web.poll() is not None}),
            encoding="utf-8",
        )
    print(f"real_http_evidence {output}")

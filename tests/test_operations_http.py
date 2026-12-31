"""Private real API/DB/Web admin acceptance; no production ports or paid models."""

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from uuid import uuid4

import pytest
import uvicorn
from cr_api import main
from cr_core.access_audit import record_access_decision
from cr_core.tenancy import workspace_session
from cr_core.worker_presence import read_worker_presence
from sqlalchemy import text
from test_api import research_settings
from test_database import db as db
from test_model_v2_broker_redelivery import broker as broker
from test_model_v2_broker_redelivery import broker_key_prefix as broker_key_prefix
from test_model_v2_broker_redelivery import start_worker, stop_worker, wait_until, worker_env
from test_operations import change_role, seed_task
from test_resume_http_browser import private_port, wait_http
from test_roles import new_identity


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("RUN_OPERATIONS_HTTP") != "1", reason="opt-in private admin browser")
def test_admin_real_http_browser(db, broker, monkeypatch):
    assert not os.environ.get("BROKER_E2E_REDIS_URL"), "presence requires a private broker"
    root = Path(__file__).resolve().parents[1]
    output = root / ".local" / ("operations-http-" + uuid4().hex[:12])
    output.mkdir()
    identity, other = new_identity(db), new_identity(db)
    seed_task(db, other, "PRIVATE ADMIN MUST NOT SEE THIS GOAL")
    seed_task(db, db.b.context, "PRIVATE OTHER WORKSPACE")
    change_role(db, other, "member")
    assert record_access_decision(db.app, other, "audit_view") is False
    for _ in range(26):
        assert record_access_decision(db.app, identity, "operations_view") is True
    api_port, web_port = private_port(), private_port()
    assert api_port != web_port
    api_origin, web_origin = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{web_port}"
    monkeypatch.setattr(main, "LOCAL_WEB_ORIGIN", web_origin)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url=broker.url,
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    server = uvicorn.Server(
        uvicorn.Config(
            main.create_app(settings), host="127.0.0.1", port=api_port, log_level="warning"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    source, web_copy = root / "apps/web", output / "web"
    web_copy.mkdir()
    for directory in ("src", "public"):
        if (source / directory).is_dir():
            shutil.copytree(source / directory, web_copy / directory)
    for name in (
        "package.json",
        "tsconfig.json",
        "next-env.d.ts",
        "next.config.ts",
        "postcss.config.mjs",
    ):
        shutil.copyfile(source / name, web_copy / name)
    config_file = web_copy / "next.config.ts"
    config_file.write_text(
        config_file.read_text(encoding="utf-8").replace(
            'output: "standalone",', 'output: "standalone",\n  devIndicators: false,'
        ),
        encoding="utf-8",
    )
    modules = web_copy / "node_modules"
    if os.name == "nt":
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path $env:ADMIN_LINK -Target $env:ADMIN_MODULES | Out-Null",
            ],
            env=dict(
                os.environ,
                ADMIN_LINK=str(modules),
                ADMIN_MODULES=str(source / "node_modules"),
            ),
            check=True,
            capture_output=True,
            timeout=20,
        )
    else:
        modules.symlink_to(source / "node_modules", target_is_directory=True)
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
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )
    web = worker = None
    try:
        worker_cwd = output / "worker"
        worker = start_worker(
            broker,
            worker_cwd,
            worker_env(db, broker, worker_cwd),
            "operations-presence@localhost",
            app_name="cr_worker.app:app",
        )
        # reason=startup; dependency=owned worker/Redis; timeout=30s; poll=.2s;
        # critical_path=true; fallback=fail+cleanup, never restart.
        wait_until(
            lambda: read_worker_presence(broker.url) == "ready",
            "private worker presence missing",
            timeout=30,
        )
        thread.start()
        wait_http(api_origin + "/health/live", None, 30)
        with (output / "web.log").open("wb") as log:
            web = subprocess.Popen(
                [
                    shutil.which("node"),
                    str(source / "node_modules/next/dist/bin/next"),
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
            wait_http(web_origin + "/admin/operations", web, 60)
            for mode in ("admin", "worker-offline", "member"):
                if mode == "worker-offline":
                    stop_worker(worker, kill=True)
                    # reason=expiry; dependency=Redis TTL; timeout=22s; poll=.2s;
                    # critical_path=true; fallback=fail+cleanup, never restart.
                    wait_until(
                        lambda: read_worker_presence(broker.url) == "offline",
                        "killed worker presence remained",
                        timeout=22,
                    )
                if mode == "member":
                    change_role(db, identity, "member")
                config = output / f"{mode}-config.json"
                config.write_text(
                    json.dumps(
                        {
                            "output": str(output),
                            "api_origin": api_origin,
                            "web_origin": web_origin,
                            "mode": mode,
                        }
                    ),
                    encoding="utf-8",
                )
                # reason=real admin UI acceptance; dependency=owned private services;
                # timeout=120s; poll=process completion; critical_path=true;
                # fallback=fail and stop owned services, preserve evidence, no restart.
                result = subprocess.run(
                    [
                        os.environ["BROWSER_TEST_PYTHON"],
                        "-X",
                        "utf8",
                        str(root / "tests/operations_http_browser.py"),
                        str(config),
                    ],
                    env=clean_env,
                    cwd=root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=120,
                )
                (output / f"{mode}-browser.log").write_text(
                    result.stdout + result.stderr, encoding="utf-8"
                )
                assert result.returncode == 0, f"admin browser {mode} failed; see {output}"
            with workspace_session(db.app, identity, read_only=True) as session:
                denied = session.execute(
                    text(
                        "SELECT action,role_at_access FROM admin_access_events "
                        "WHERE actor_id=:actor AND decision='denied'"
                    ),
                    {"actor": identity.actor_id},
                ).all()
                # Next development remounts may request a view more than once.
                # Verify both real denials and their binding, not a mount count.
                assert {row.action for row in denied} == {"operations_view", "audit_view"}
                assert all(row.role_at_access == "member" for row in denied)
    finally:
        if worker is not None:
            stop_worker(worker, kill=True)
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
            json.dumps(
                {
                    "api_stopped": True,
                    "web_stopped": web is None or web.poll() is not None,
                    "junction_removed": not modules.exists(),
                    "worker_stopped": worker is None or worker.poll() is not None,
                }
            ),
            encoding="utf-8",
        )
    print(f"operations_http_evidence {output}")

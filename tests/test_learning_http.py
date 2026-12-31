"""Opt-in private DB/API/Web and public GitHub discovery, without model calls."""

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
from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.roles import SaveRole, save_role
from cr_core.saved_resources import list_saved_resources
from test_api import research_settings
from test_database import db as db
from test_resume_http_browser import private_port, wait_http
from test_roles import new_identity


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("RUN_LEARNING_HTTP") != "1", reason="opt-in live GitHub browser")
def test_learning_live_http_browser(db, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    output = root / ".local" / ("learning-http-" + uuid4().hex[:12])
    output.mkdir()
    identity = new_identity(db)
    replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "Synthetic Python development background"}},
        ),
    )
    save_role(
        db.app,
        identity,
        SaveRole(
            request_id=uuid4(),
            role_id=uuid4(),
            expected_revision=0,
            title="后端工程师（验收数据）",
            company="验收工作区",
            source_kind="manual",
            description="FastAPI service development\nRedis operations",
        ),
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
                "New-Item -ItemType Junction -Path $env:LEARNING_LINK -Target $env:LEARNING_MODULES | Out-Null",
            ],
            env=dict(
                os.environ,
                LEARNING_LINK=str(modules),
                LEARNING_MODULES=str(source / "node_modules"),
            ),
            check=True,
            capture_output=True,
            timeout=20,
        )
    else:
        modules.symlink_to(source / "node_modules", target_is_directory=True)
    env = {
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
    env.update(
        NEXT_TELEMETRY_DISABLED="1",
        next_public_api_origin=api_origin,
        api_origin=api_origin,
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )
    web = None
    try:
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
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            wait_http(web_origin + "/sources", web, 60)
            config = output / "config.json"
            config.write_text(
                json.dumps(
                    {"output": str(output), "web_origin": web_origin, "api_origin": api_origin}
                ),
                encoding="utf-8",
            )
            # reason=browser acceptance; dependency=owned services/live GitHub; timeout=120s;
            # poll=completion; critical_path=true; fallback=fail+cleanup, no automatic retry.
            result = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/learning_http_browser.py"),
                    str(config),
                ],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=120,
            )
            (output / "browser.log").write_text(result.stdout + result.stderr, encoding="utf-8")
            assert result.returncode == 0, f"learning browser failed; see {output}"
        resources = list_saved_resources(db.app, identity)
        assert resources["total"] == 1
        assert resources["items"][0]["url"].startswith("https://github.com/")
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
            json.dumps(
                {
                    "api_stopped": True,
                    "web_stopped": web is None or web.poll() is not None,
                    "junction_removed": not modules.exists(),
                }
            ),
            encoding="utf-8",
        )
    print(f"learning_http_evidence {output}")

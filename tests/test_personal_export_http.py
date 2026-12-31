"""Opt-in private API/PostgreSQL/Web download acceptance; no production services."""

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
from cr_core.profile import get_profile
from test_api import research_settings
from test_database import db as db
from test_personal_export import profile
from test_resume_http_browser import private_port, wait_http
from test_roles import new_identity


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_PERSONAL_EXPORT_HTTP") != "1", reason="opt-in private export browser test"
)
def test_personal_export_real_http_browser(db, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    output = root / ".local" / ("personal-export-http-" + uuid4().hex[:12])
    output.mkdir()
    owner, other = new_identity(db), new_identity(db)
    profile(db, owner, summary="浏览器合成个人背景")
    profile(db, other, summary="禁止导出他人背景")
    profile(db, db.b.context, summary="禁止导出另一工作区")
    api_port, web_port = private_port(), private_port()
    assert api_port != web_port
    api_origin, web_origin = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{web_port}"
    monkeypatch.setattr(main, "LOCAL_WEB_ORIGIN", web_origin)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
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
                "New-Item -ItemType Junction -Path $env:EXPORT_LINK -Target $env:EXPORT_MODULES | Out-Null",
            ],
            env=dict(
                os.environ,
                EXPORT_LINK=str(modules),
                EXPORT_MODULES=str(source / "node_modules"),
            ),
            capture_output=True,
            check=True,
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
                env=clean_env,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            wait_http(web_origin + "/settings/privacy", web, 60)
            config = output / "config.json"
            config.write_text(
                json.dumps(
                    {
                        "output": str(output),
                        "api_origin": api_origin,
                        "web_origin": web_origin,
                        "actor_id": str(owner.actor_id),
                    }
                ),
                encoding="utf-8",
            )
            # reason=real download browser acceptance; dependency=owned services;
            # timeout=60s; poll=process completion; critical_path=true;
            # fallback=fail, preserve evidence and stop owned services, no restart.
            result = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/personal_export_http_browser.py"),
                    str(config),
                ],
                env=clean_env,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            (output / "browser.log").write_text(result.stdout + result.stderr, encoding="utf-8")
            assert result.returncode == 0, f"export browser failed; see {output / 'browser.log'}"
        assert get_profile(db.app, owner)["revision"] == 0
        assert get_profile(db.app, other)["revision"] == 1
        assert get_profile(db.app, db.b.context)["revision"] == 1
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
    print(f"personal_export_http_evidence {output}")

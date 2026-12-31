"""Opt-in resume import through real private HTTP, PostgreSQL and browser UI."""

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
from cr_core.profile import ReplaceProfile, get_profile, replace_profile
from cr_core.research.model_plans import get_model_plan
from cr_core.roles import save_role
from sqlalchemy import text
from test_api import research_settings
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_preparation_execution import source
from test_preparation_model_policy import active_config
from test_resume_http_browser import private_port, wait_http
from test_resume_import import pdf_bytes
from test_roles import new_identity, role_request
from test_source_publication import artifact as artifact


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_RESUME_IMPORT_HTTP") != "1", reason="opt-in isolated resume HTTP test"
)
def test_resume_review_save_and_prepare_http_browser(db, artifact, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    output = root / ".local" / ("resume-import-http-" + uuid4().hex[:12])
    output.mkdir()
    identity = new_identity(db)
    original = {
        "basics": {"city": "杭州", "target": "后端工程师", "summary": "Python 服务开发"},
        "work": [
            {
                "id": "original-work",
                "title": "原有经历",
                "organization": "示例组织",
                "period": "2020.01 - 2021.01",
                "description": "维护 Python 服务",
            }
        ],
        "projects": [],
        "learning": [],
    }
    replace_profile(
        db.app,
        identity,
        ReplaceProfile(request_id=uuid4(), expected_revision=0, content=original),
    )
    role = save_role(
        db.app,
        identity,
        role_request(uuid4(), 0, title="LangGraph 应用工程师").model_copy(
            update={"description": "LangGraph durable execution\ncheckpoint recovery"}
        ),
    )
    source(db, identity, artifact)
    with db.owner.connect() as connection:
        sources_before = connection.scalar(text("SELECT count(*) FROM source_versions"))
    (output / "scan.pdf").write_bytes(pdf_bytes(blank=True))
    resume = "求职意向：LangGraph 工程师\n所在城市：上海\n\n## 工作经历\n" + "\n\n".join(
        f"LangGraph 服务项目 {index + 1}\n使用 LangGraph durable execution 实现 checkpoint recovery，负责测试与故障恢复。"
        for index in range(14)
    )
    resume += "\n\n## 专业技能\nLangGraph、PostgreSQL、Redis"
    (output / "resume.md").write_text(resume, encoding="utf-8")
    api_port, web_port = private_port(), private_port()
    assert api_port != web_port
    api_origin, web_origin = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{web_port}"
    monkeypatch.setattr(main, "LOCAL_WEB_ORIGIN", web_origin)
    model_config = active_config()
    account_id = add_account(
        db,
        workspace_id=identity.workspace_id,
        owner_actor_id=identity.actor_id,
        authorized_by=identity.actor_id,
        provider=model_config.provider,
        model=model_config.model,
    )
    policy = output / "synthetic-policy.json"
    policy.write_text(
        json.dumps(
            {
                "account_id": str(account_id),
                "config": model_config.model_dump(),
                "quota": quota().model_dump(),
            }
        ),
        encoding="utf-8",
    )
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
    # Only this disposable source copy targets the owned private API.
    modules = web_copy / "node_modules"
    if os.name == "nt":
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path $env:IMPORT_LINK -Target $env:IMPORT_MODULES | Out-Null",
            ],
            env=dict(
                os.environ,
                IMPORT_LINK=str(modules),
                IMPORT_MODULES=str(web_source / "node_modules"),
            ),
            capture_output=True,
            timeout=20,
            check=True,
        )
    else:
        modules.symlink_to(web_source / "node_modules", target_is_directory=True)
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
        wait_http(f"{api_origin}/v1/profile", None, 30)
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
            wait_http(f"{web_origin}/profile", web, 60)
            config = {
                "output": str(output),
                "api_origin": api_origin,
                "web_origin": web_origin,
                "role_id": str(role["id"]),
            }
            config_path = output / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            # reason=real resume browser acceptance; dependency=owned services;
            # timeout=150s; poll=process completion; critical_path=true;
            # fallback=fail, retain logs and clean up owned services, no restart.
            driver = subprocess.run(
                [
                    os.environ["BROWSER_TEST_PYTHON"],
                    "-X",
                    "utf8",
                    str(root / "tests/resume_import_http_browser.py"),
                    str(config_path),
                ],
                env=clean_env,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=150,
            )
            (output / "browser.log").write_text(driver.stdout + driver.stderr, encoding="utf-8")
            assert driver.returncode == 0, f"browser failed; see {output / 'browser.log'}"
        result = json.loads((output / "browser-result.json").read_text(encoding="utf-8"))
        saved = get_profile(db.app, identity)
        assert saved["revision"] == 3
        assert saved["content"]["work"][0] == original["work"][0]
        assert len(saved["content"]["work"]) == 1
        assert saved["content"]["projects"][0]["id"] == "other-window"
        assert len(saved["content"]["projects"]) == 3
        assert any(
            entry["title"] == "已核对的 LangGraph 经历" and entry["organization"] == "用户核对组织"
            for entry in saved["content"]["projects"]
        )
        assert saved["source_version_id"] is None
        assert get_profile(db.app, new_identity(db)) == {"revision": 0, "content": None}
        assert get_profile(db.app, db.b.context) == {"revision": 0, "content": None}
        plan = get_model_plan(db.app, identity, UUID(result["task_id"]))
        assert plan["snapshot"]["preparation"]["profile_revision"] == 3
        assert plan["snapshot"]["preparation"]["background_fragments_total"] == 5
        assert len(plan["snapshot"]["request"]["profile"]) == 5
        assert plan["snapshot"]["plan"]["status"] == "pending_confirmation"
        assert plan["task_status"] == "waiting_user"
        with db.owner.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM source_versions")) == sources_before
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM profile_versions WHERE workspace_id=:w AND owner_id=:u"
                    ),
                    {"w": identity.workspace_id, "u": identity.actor_id},
                )
                == 3
            )
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM research_outbox_events WHERE task_id=:t"),
                    {"t": UUID(result["task_id"])},
                )
                == 0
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
            json.dumps(
                {
                    "api_stopped": True,
                    "web_stopped": web is None or web.poll() is not None,
                    "junction_removed": not modules.exists(),
                }
            ),
            encoding="utf-8",
        )
    print(f"real_resume_import_http_evidence {output}")

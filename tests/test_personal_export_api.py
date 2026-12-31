"""Personal export HTTP boundaries and a real PostgreSQL download roundtrip."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID, uuid4

import pytest
from cr_api import main, privacy_routes
from cr_core.personal_export import PersonalExportError
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_personal_export import profile
from test_roles import new_identity


def assert_private(response):
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_export_uses_fixed_identity_and_local_post_only(monkeypatch, local_headers):
    calls = []
    payload = b'{"schema_version":"cr-personal-export-v1","sections":{}}'

    def export(engine, identity):
        calls.append(identity)
        return payload

    monkeypatch.setattr(privacy_routes, "export_personal_data", export)
    settings = research_settings()
    with TestClient(main.create_app(settings)) as client:
        response = client.post(
            "/v1/privacy/export",
            # Extra client content cannot select another actor or a database table.
            json={"actor_id": str(uuid4()), "table": "model_budget_accounts"},
            headers=local_headers,
        )
        assert response.status_code == 200 and response.content == payload
        assert response.headers["content-type"].startswith("application/json")
        assert response.headers["content-disposition"] == (
            'attachment; filename="cr-personal-data.json"'
        )
        assert int(response.headers["content-length"]) == len(payload)
        assert_private(response)
        assert calls[0] == WorkspaceContext(UUID(int=1), UUID(int=2))
        assert client.get("/v1/privacy/export", headers=local_headers).status_code == 405
        response = client.post("/v1/privacy/export")
        assert response.status_code == 403
        assert_private(response)
        response = client.post(
            "/v1/privacy/export",
            headers={**local_headers, "Origin": "https://evil.invalid"},
        )
        assert response.status_code == 403
        assert_private(response)
        assert len(calls) == 1


@pytest.mark.parametrize(
    "code,status",
    [
        ("personal_export_too_large", 413),
        ("personal_export_timeout", 503),
        ("personal_export_unavailable", 503),
        ("unknown private error", 503),
    ],
)
def test_export_failures_never_download_partial_files(monkeypatch, local_headers, code, status):
    def fail(*args):
        raise PersonalExportError(code)

    monkeypatch.setattr(privacy_routes, "export_personal_data", fail)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post("/v1/privacy/export", headers=local_headers)
        assert response.status_code == status
        assert response.json()["error"]["code"].startswith("PERSONAL_EXPORT_")
        assert "content-disposition" not in response.headers
        assert "unknown private error" not in response.text
        assert_private(response)
        monkeypatch.setattr(privacy_routes, "export_personal_data", lambda *args: b"{}")
        assert client.post("/v1/privacy/export", headers=local_headers).status_code == 200


def test_export_concurrency_is_bounded_and_releases_slot(monkeypatch, local_headers):
    entered, release = Event(), Event()
    count = 0

    def slow_export(*args):
        nonlocal count
        count += 1
        entered.set()
        # reason=hold one test export; dependency=second HTTP request;
        # timeout=5s; poll=event notification; critical_path=true; fallback=fail.
        assert release.wait(timeout=5)
        return b"{}"

    monkeypatch.setattr(privacy_routes, "export_personal_data", slow_export)
    with TestClient(main.create_app(research_settings())) as client:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.post, "/v1/privacy/export", headers=local_headers)
            try:
                assert entered.wait(timeout=3)
                response = client.post("/v1/privacy/export", headers=local_headers)
                assert response.status_code == 429
                assert response.json()["error"]["code"] == "PERSONAL_EXPORT_BUSY"
                assert response.headers["retry-after"] == "3"
                assert_private(response)
                assert count == 1
            finally:
                release.set()
            assert future.result(timeout=3).status_code == 200
        assert client.post("/v1/privacy/export", headers=local_headers).status_code == 200
        assert count == 2


@pytest.mark.integration
def test_real_personal_download_is_private_and_owner_scoped(db, local_headers, authenticate_as):
    owner, other = new_identity(db), new_identity(db)
    profile(db, owner, summary="合成允许导出背景")
    profile(db, other, summary="合成禁止导出背景")
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(main.create_app(settings)) as client:
        response = client.post("/v1/privacy/export", headers=headers)
        assert response.status_code == 200
        data = json.loads(response.content)
        assert data["actor_id"] == str(owner.actor_id)
        assert data["sections"]["profile_versions"][0]["content"]["basics"]["summary"] == (
            "合成允许导出背景"
        )
        assert "合成禁止导出背景" not in response.text
        assert_private(response)

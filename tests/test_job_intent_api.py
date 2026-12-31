"""Job-intent endpoint reads only the authenticated server-side profile."""

from uuid import UUID

from cr_api import main, profile_routes
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings


def test_job_intent_uses_controlled_profile_and_is_private(monkeypatch, local_headers):
    calls = []
    profile = {
        "revision": 4,
        "content": {
            "basics": {"city": "", "target": "", "summary": ""},
            "work": [
                {
                    "id": "work-1",
                    "title": "后端工程师",
                    "description": "使用 FastAPI 开发服务。",
                }
            ],
            "projects": [],
            "learning": [],
        },
    }

    def read(engine, identity):
        calls.append(identity)
        return profile

    monkeypatch.setattr(profile_routes, "get_profile", read)

    with TestClient(main.create_app(research_settings())) as client:
        response = client.get(
            "/v1/profile/job-intent?target=client-controlled&content=private-marker",
            headers=local_headers,
        )
        assert response.status_code == 200
        assert response.json()["status"] == "suggested"
        assert response.json()["profile_revision"] == 4
        assert "client-controlled" not in response.text
        assert "private-marker" not in response.text
        assert "使用 FastAPI 开发服务" not in response.text
        assert response.headers["cache-control"] == "private, no-store"
        assert calls == [WorkspaceContext(UUID(int=1), UUID(int=2))]

        denied = client.get("/v1/profile/job-intent")
        assert denied.status_code == 401

    assert len(calls) == 1

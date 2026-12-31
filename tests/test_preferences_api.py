"""Preferences API uses controlled identity and existing local write-origin guards."""

from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.preferences import PreferenceConflict
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity


def test_preferences_routes_validate_and_enforce_origin(monkeypatch, local_headers):
    from cr_api import main

    calls = []
    saved = {"revision": 1, "time_budget_seconds": 600, "timezone": "UTC", "updated_at": None}

    def save(engine, identity, payload):
        calls.append(identity)
        return saved

    monkeypatch.setattr(main, "save_preferences", save)
    monkeypatch.setattr(main, "get_preferences", lambda *args: saved)
    settings = research_settings()
    body = {"expected_revision": 0, "time_budget_seconds": 600, "timezone": "UTC"}
    with TestClient(create_app(settings)) as client:
        assert client.put("/v1/preferences", json=body, headers=local_headers).json() == saved
        assert client.get("/v1/preferences", headers=local_headers).json() == saved
        assert calls[0] == WorkspaceContext(UUID(int=1), UUID(int=2))
        for extra in (
            {"owner_id": str(uuid4())},
            {"time_budget_seconds": 900},
            {"timezone": "invalid"},
        ):
            assert (
                client.put(
                    "/v1/preferences", json={**body, **extra}, headers=local_headers
                ).status_code
                == 422
            )
        for headers in (
            {},
            {**local_headers, "Origin": "https://evil.invalid"},
        ):
            assert client.put("/v1/preferences", json=body, headers=headers).status_code == 403
        assert len(calls) == 1

        def fail(*args):
            raise PreferenceConflict("preferences_revision_conflict")

        monkeypatch.setattr(main, "save_preferences", fail)
        response = client.put("/v1/preferences", json=body, headers=local_headers)
        assert (
            response.status_code == 409
            and response.json()["error"]["code"] == "PREFERENCES_REVISION_CONFLICT"
        )


@pytest.mark.integration
def test_preferences_real_roundtrip_and_independent_users(db, local_headers, authenticate_as):
    owner, other = new_identity(db), new_identity(db)

    def settings(identity):
        return research_settings(
            database_url=db.app.url.render_as_string(hide_password=False),
            research_workspace_id=str(identity.workspace_id),
            research_actor_id=str(identity.actor_id),
        )

    body = {"expected_revision": 0, "time_budget_seconds": 1200, "timezone": "UTC"}
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings(owner))) as client:
        assert client.get("/v1/preferences", headers=headers).json()["revision"] == 0
        first = client.put("/v1/preferences", json=body, headers=headers)
        assert first.status_code == 200 and first.json()["revision"] == 1
        assert client.put("/v1/preferences", json=body, headers=headers).json() == first.json()
        assert (
            client.put(
                "/v1/preferences", json={**body, "timezone": "Asia/Tokyo"}, headers=headers
            ).status_code
            == 409
        )
        assert client.get("/v1/preferences", headers=headers).json() == first.json()
    authenticate_as(other)
    with TestClient(create_app(settings(other))) as client:
        assert client.get("/v1/preferences", headers=headers).json()["revision"] == 0

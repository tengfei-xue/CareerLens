"""Real authorization audit HTTP records and independent origin/availability gates."""

import pytest
from cr_api import main, operations_routes
from cr_core.access_audit import list_access_events
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_operations import change_role
from test_operations_api import assert_private
from test_roles import new_identity


@pytest.mark.integration
def test_real_audit_records_allowed_denied_filters_and_revocation(
    db, local_headers, authenticate_as
):
    admin = new_identity(db)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(admin.workspace_id),
        research_actor_id=str(admin.actor_id),
    )
    headers = {**local_headers, **authenticate_as(admin)}
    with TestClient(main.create_app(settings)) as client:
        # Capability checks do not create noisy access history.
        assert client.get("/v1/admin/access", headers=headers).status_code == 200
        assert list_access_events(db.app, admin)["items"] == []
        response = client.get("/v1/admin/operations", headers=headers)
        assert response.status_code == 200 and response.json()["access_audit"] == "ready"
        response = client.get(
            "/v1/admin/access-audit?limit=1&action=operations_view", headers=headers
        )
        assert response.status_code == 200
        assert_private(response)
        item = response.json()["items"][0]
        assert item["action"] == "operations_view" and item["decision"] == "allowed"
        assert item["is_self"] is True and item["role_at_access"] == "owner"
        assert str(admin.actor_id) not in response.text
        response = client.get("/v1/admin/access-audit?limit=1", headers=headers)
        cursor = response.json()["next_cursor"]
        assert cursor
        page = client.get(
            "/v1/admin/access-audit", params={"limit": 1, "cursor": cursor}, headers=headers
        )
        assert page.status_code == 200
        assert page.json()["items"][0]["id"] != response.json()["items"][0]["id"]
        change_role(db, admin, "member")
        for path in ("/v1/admin/operations", "/v1/admin/access-audit"):
            denied = client.get(path, headers=headers)
            assert denied.status_code == 403
            assert_private(denied)
        change_role(db, admin, "admin")
        result = client.get("/v1/admin/access-audit?decision=denied", headers=headers).json()
        assert len(result["items"]) == 2
        assert all(item["role_at_access"] == "member" for item in result["items"])
        for query in ("limit=101", "decision=PRIVATE", "cursor=bad"):
            bad = client.get("/v1/admin/access-audit?" + query, headers=headers)
            assert bad.status_code == 422
            assert_private(bad)


def test_rejected_origin_never_writes_and_database_failure_hides_content(
    monkeypatch, local_headers
):
    calls = []

    def unavailable(*args):
        calls.append(args[-1])
        raise SQLAlchemyError("PRIVATE SQL credentials")

    monkeypatch.setattr(operations_routes, "record_access_decision", unavailable)
    with TestClient(main.create_app(research_settings())) as client:
        for path in ("/v1/admin/operations", "/v1/admin/access-audit"):
            blocked = client.get(
                path,
                headers={**local_headers, "Origin": "https://untrusted.invalid"},
            )
            assert blocked.status_code == 403
            assert_private(blocked)
        assert calls == []
        for path in ("/v1/admin/operations", "/v1/admin/access-audit"):
            response = client.get(path, headers=local_headers)
            assert response.status_code == 503
            assert "PRIVATE" not in response.text and "credentials" not in response.text
            assert_private(response)
        assert calls == ["operations_view", "audit_view"]

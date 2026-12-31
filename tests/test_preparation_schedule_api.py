"""Schedule HTTP boundary, origin checks and genuine persisted roundtrip."""

from datetime import date
from uuid import uuid4

import pytest
from cr_api.main import create_app
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_preparation_schedule import availability
from test_roles import new_identity


def test_schedule_routes_validate_and_enforce_origin(monkeypatch, local_headers):
    from cr_api import preparation_schedule_routes

    calls = []

    def save(engine, identity, payload):
        calls.append(identity)
        return {"revision": 1}

    monkeypatch.setattr(preparation_schedule_routes, "add_manual_item", save)
    body = {
        "expected_revision": 0,
        "id": str(uuid4()),
        "title": "练习",
        "estimated_minutes": 60,
        "priority": 1,
    }
    with TestClient(create_app(research_settings())) as client:
        assert (
            client.post(
                "/v1/preparation-schedule/items", json=body, headers=local_headers
            ).status_code
            == 200
        )
        for changes in ({"owner_id": str(uuid4())}, {"estimated_minutes": True}, {"priority": 4}):
            assert (
                client.post(
                    "/v1/preparation-schedule/items",
                    json={**body, **changes},
                    headers=local_headers,
                ).status_code
                == 422
            )
        assert client.post("/v1/preparation-schedule/items", json=body).status_code == 403
        assert (
            client.post(
                "/v1/preparation-schedule/items",
                json=body,
                headers={**local_headers, "Origin": "https://evil.invalid"},
            ).status_code
            == 403
        )
        assert len(calls) == 1


def test_single_item_routes_forward_payload_and_enforce_origin(monkeypatch, local_headers):
    from cr_api import preparation_schedule_routes

    calls = []

    def record(name):
        def handle(engine, identity, payload):
            calls.append((name, payload))
            return {"revision": 1, "imported_count": 1, "items": []}

        return handle

    monkeypatch.setattr(preparation_schedule_routes, "import_report_item", record("report"))
    monkeypatch.setattr(preparation_schedule_routes, "add_requirement_item", record("requirement"))
    task_id, role_id = str(uuid4()), str(uuid4())
    with TestClient(create_app(research_settings())) as client:
        imported = client.post(
            "/v1/preparation-schedule/import-report-item",
            json={
                "expected_revision": 0,
                "task_id": task_id,
                "section_kind": "gap_report",
                "requirement_line": 2,
            },
            headers=local_headers,
        )
        assert imported.status_code == 200
        added = client.post(
            "/v1/preparation-schedule/requirement-items",
            json={"expected_revision": 1, "role_id": role_id, "requirement_line": 1},
            headers=local_headers,
        )
        assert added.status_code == 200
        rejected = client.post(
            "/v1/preparation-schedule/requirement-items",
            json={"expected_revision": 1, "role_id": role_id, "requirement_line": 1},
            headers={**local_headers, "Origin": "https://evil.invalid"},
        )
        assert rejected.status_code in {403, 404}
        invalid = client.post(
            "/v1/preparation-schedule/import-report-item",
            json={
                "expected_revision": 0,
                "task_id": task_id,
                "section_kind": "unknown",
                "requirement_line": 1,
            },
            headers=local_headers,
        )
        assert invalid.status_code == 422
    assert [name for name, _ in calls] == ["report", "requirement"]
    assert calls[0][1].section_kind == "gap_report" and calls[0][1].requirement_line == 2
    assert calls[1][1].kind == "gap_report" and calls[1][1].requirement_line == 1


@pytest.mark.integration
def test_schedule_real_http_roundtrip_and_conflicts(db, local_headers, authenticate_as):
    owner, other = new_identity(db), new_identity(db)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    item_id = str(uuid4())
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/preparation-schedule", headers=headers).json()["revision"] == 0
        body = {
            "expected_revision": 0,
            "id": item_id,
            "title": "练习复盘",
            "estimated_minutes": 60,
            "priority": 1,
            "scheduled_date": "2026-11-16",
        }
        response = client.post("/v1/preparation-schedule/items", json=body, headers=headers)
        assert response.status_code == 200 and response.json()["revision"] == 1
        stale = client.post("/v1/preparation-schedule/items", json=body, headers=headers)
        assert (
            stale.status_code == 409
            and stale.json()["error"]["code"] == "SCHEDULE_REVISION_CONFLICT"
        )
        config = availability(start_date=date.today(), target_date=date.today()).model_dump(
            mode="json"
        )
        request = {"expected_revision": 1, "availability": config}
        preview = client.post("/v1/preparation-schedule/preview", json=request, headers=headers)
        assert preview.status_code == 200 and len(preview.json()["preview_digest"]) == 64
        assert client.get("/v1/preparation-schedule", headers=headers).json()["revision"] == 1
        result = client.post(
            "/v1/preparation-schedule/apply",
            json={**request, "preview_digest": preview.json()["preview_digest"]},
            headers=headers,
        )
        assert result.status_code == 200 and result.json()["revision"] == 2
        completed = client.patch(
            f"/v1/preparation-schedule/items/{item_id}",
            json={"expected_revision": 2, "action": "complete", "completion_note": "整理了案例"},
            headers=headers,
        )
        assert (
            completed.status_code == 200 and completed.json()["items"][0]["status"] == "completed"
        )
        invalid = client.patch(
            f"/v1/preparation-schedule/items/{item_id}",
            json={"expected_revision": 3, "action": "edit", "priority": None},
            headers=headers,
        )
        assert invalid.status_code == 422
    isolated = settings.model_copy(update={"research_actor_id": str(other.actor_id)})
    authenticate_as(other)
    with TestClient(create_app(isolated)) as client:
        assert client.get("/v1/preparation-schedule", headers=headers).json()["items"] == []

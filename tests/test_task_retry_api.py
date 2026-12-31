from uuid import uuid4

from cr_api.main import create_app
from cr_core.research.tasks import ResearchTaskError
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings


def test_retry_route_validates_origin_and_maps_service_errors(monkeypatch, local_headers):
    from cr_api import research_routes

    calls = []

    def retry(engine, identity, task_id, *, expected_version, expected_run_id, request_id):
        calls.append((task_id, expected_version, expected_run_id, request_id))
        if expected_version == 9:
            raise ResearchTaskError("task_retry_not_allowed")
        if expected_version == 10:
            raise ResearchTaskError("task_not_found")
        return {
            "task_id": str(task_id),
            "run_id": str(uuid4()),
            "generation": 2,
            "version": expected_version + 1,
        }

    monkeypatch.setattr(research_routes, "retry_failed_task", retry)
    task_id, run_id, request_id = uuid4(), uuid4(), uuid4()
    path = f"/v1/research-tasks/{task_id}/retry"
    body = {
        "expected_version": 2,
        "expected_run_id": str(run_id),
        "request_id": str(request_id),
    }
    with TestClient(create_app(research_settings())) as client:
        response = client.post(path, json=body, headers=local_headers)
        assert response.status_code == 201
        assert response.json()["generation"] == 2
        assert calls == [(task_id, 2, run_id, request_id)]

        for invalid in (
            {**body, "expected_version": True},
            {**body, "unexpected": "field"},
        ):
            assert client.post(path, json=invalid, headers=local_headers).status_code == 422

        forbidden_origin = {**local_headers, "Origin": "https://other.invalid"}
        assert client.post(path, json=body, headers=forbidden_origin).status_code == 403
        assert len(calls) == 1

        rejected = client.post(path, json={**body, "expected_version": 9}, headers=local_headers)
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "TASK_RETRY_NOT_ALLOWED"

        missing = client.post(path, json={**body, "expected_version": 10}, headers=local_headers)
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "TASK_NOT_FOUND"


def test_retry_route_maps_version_and_idempotency_conflicts(monkeypatch, local_headers):
    from cr_api import research_routes

    def retry(engine, identity, task_id, *, expected_version, expected_run_id, request_id):
        code = {
            11: "task_version_conflict",
            12: "task_run_conflict",
            13: "retry_request_conflict",
            14: "task_retry_limit",
            15: "interaction_answers_required",
        }.get(expected_version)
        if code:
            raise ResearchTaskError(code)
        return {"task_id": str(task_id), "run_id": str(uuid4()), "generation": 2, "version": 17}

    monkeypatch.setattr(research_routes, "retry_failed_task", retry)
    task_id, run_id, request_id = uuid4(), uuid4(), uuid4()
    path = f"/v1/research-tasks/{task_id}/retry"
    with TestClient(create_app(research_settings())) as client:
        for version in (11, 12, 13, 14, 15):
            response = client.post(
                path,
                json={
                    "expected_version": version,
                    "expected_run_id": str(run_id),
                    "request_id": str(request_id),
                },
                headers=local_headers,
            )
            assert response.status_code == 409

        invalid = client.post(
            path,
            json={
                "expected_version": True,
                "expected_run_id": str(run_id),
                "request_id": str(request_id),
            },
            headers=local_headers,
        )
        assert invalid.status_code == 422

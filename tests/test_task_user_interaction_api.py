"""Question endpoints use controlled identity and real durable continuation."""

from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_roles import new_identity
from test_source_publication import artifact as artifact
from test_task_user_interaction import pending, request


def test_question_request_guards(monkeypatch, local_headers):
    from cr_api import research_routes

    calls = []

    def save(engine, identity, task_id, payload, *, submit, model_policy):
        calls.append((identity, submit))
        return {"saved": True}

    monkeypatch.setattr(research_routes, "save_task_answers", save)
    body = {
        "run_id": str(uuid4()),
        "request_id": str(uuid4()),
        "expected_version": 1,
        "expected_revision": 1,
        "questions_digest": "a" * 64,
        "answers": [],
    }
    path = f"/v1/research-tasks/{uuid4()}/interaction/submit"
    with TestClient(create_app(research_settings())) as client:
        response = client.post(path, json=body, headers=local_headers)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        for changes in (
            {"owner_id": str(uuid4())},
            {"expected_version": True},
            {"expected_revision": "1"},
        ):
            invalid = client.post(path, json={**body, **changes}, headers=local_headers)
            assert invalid.status_code == 422
            assert invalid.headers["cache-control"] == "private, no-store"
        for changes, code in (
            ({"Origin": "https://other.invalid"}, 403),
            ({"Sec-Fetch-Site": "cross-site"}, 403),
        ):
            assert (
                client.post(path, json=body, headers={**local_headers, **changes}).status_code
                == code
            )
    assert len(calls) == 1
    assert calls[0][0] == WorkspaceContext(UUID(int=1), UUID(int=2))


@pytest.mark.integration
def test_real_question_http_draft_submission_and_owner_isolation(
    db, artifact, local_headers, authenticate_as
):
    identity, task_id, _, view = pending(db, artifact)
    authenticate_as(identity)

    def settings(actor):
        return research_settings(
            database_url=db.app.url.render_as_string(hide_password=False),
            research_workspace_id=str(actor.workspace_id),
            research_actor_id=str(actor.actor_id),
        )

    path = f"/v1/research-tasks/{task_id}/interaction"
    with TestClient(create_app(settings(identity))) as client:
        assert client.get(path, headers=local_headers).status_code == 200
        draft = client.put(
            path + "/draft", json=request(view).model_dump(mode="json"), headers=local_headers
        )
        assert draft.status_code == 200, draft.text
        view = draft.json()
        assert client.get(path, headers=local_headers).json() == view
        command = request(view, final=True).model_dump(mode="json")
        invalid = client.post(
            path + "/submit", json={**command, "answers": []}, headers=local_headers
        )
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_ANSWERS"
        submitted = client.post(path + "/submit", json=command, headers=local_headers)
        assert submitted.status_code == 200, submitted.text
        assert (
            client.post(path + "/submit", json=command, headers=local_headers).json()
            == submitted.json()
        )
        conflict = client.post(
            path + "/submit", json={**command, "request_id": str(uuid4())}, headers=local_headers
        )
        assert conflict.status_code == 409
        assert conflict.headers["cache-control"] == "private, no-store"
    for other in (new_identity(db), db.b.context):
        authenticate_as(other)
        with TestClient(create_app(settings(other))) as client:
            assert client.get(path, headers=local_headers).status_code == 404
            assert (
                client.post(path + "/submit", json=command, headers=local_headers).status_code
                == 404
            )

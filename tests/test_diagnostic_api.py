from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.config import Settings
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration
pytest_plugins = ["test_database"]


def settings_for(db, identity):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        research_workspace_id=str(identity.w),
        research_actor_id=str(identity.u),
    )


def headers():
    return {
        "Origin": "http://127.0.0.1:3000",
        "Sec-Fetch-Site": "same-site",
        "Host": "127.0.0.1:8000",
    }


def input_body(job_id):
    return {
        "job": {
            "job_id": job_id,
            "title": "Backend Engineer",
            "text": "Python experience required",
            "origin": "user_pasted_text",
        },
        "facts": [
            {
                "fact_id": "fact-1",
                "statement": "I built Python services in production",
                "evidence_status": "self_reported",
                "excerpt": None,
                "origin": "user_entered",
            }
        ],
    }


def test_diagnostic_api_uses_current_workspace_identity_and_persists_result(db, authenticate_as):
    request_headers = {**headers(), **authenticate_as(db.a.context)}
    with TestClient(create_app(settings_for(db, db.a))) as client:
        body = input_body("api-diagnostic-" + uuid4().hex)
        body["job"].update({"company": "示例公司", "location": "上海"})
        created = client.post(
            "/v1/diagnostics",
            json=body,
            headers=request_headers,
        )
        assert created.status_code == 201, created.text
        session = created.json()
        session_id = session["session_id"]
        digest = session["review_digest"]

        assert session["state"] == "draft"
        assert (
            session["review"]["requirements"][0]["normalized_text"] == "Python experience required"
        )
        assert (
            client.post(
                f"/v1/diagnostics/{session_id}/execute",
                json={"expected_digest": digest},
                headers=request_headers,
            ).status_code
            == 409
        )
        for action in ("reviewed", "confirmed", "execute"):
            response = client.post(
                f"/v1/diagnostics/{session_id}/{action}",
                json={"expected_digest": digest},
                headers=request_headers,
            )
            assert response.status_code == 200, response.text

        result = client.get(f"/v1/diagnostics/{session_id}/result", headers=request_headers)
        assert result.status_code == 200
        assert result.json()["outcome"] == "complete"
        listed = client.get("/v1/diagnostics", headers=request_headers)
        assert listed.status_code == 200
        assert listed.json()["items"][0]["company"] == "示例公司"
        assert listed.json()["items"][0]["location"] == "上海"

    authenticate_as(db.b.context)
    with TestClient(create_app(settings_for(db, db.b))) as other_workspace:
        assert (
            other_workspace.get(
                f"/v1/diagnostics/{session_id}", headers=request_headers
            ).status_code
            == 404
        )

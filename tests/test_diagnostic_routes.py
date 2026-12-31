from cr_api.main import create_app
from cr_core.config import Settings
from fastapi.testclient import TestClient


def settings(*, enabled: bool) -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://app:secret@127.0.0.1:5432/cr_test",
        redis_url="redis://127.0.0.1:6379/0",
        minio_endpoint="http://127.0.0.1:9000",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        diagnostic_api_enabled=enabled,
        research_workspace_id="00000000-0000-4000-8000-000000000001",
        research_actor_id="00000000-0000-4000-8000-000000000002",
    )


def test_diagnostic_api_requires_authenticated_payload_validation():
    with TestClient(create_app(settings(enabled=True))) as client:
        response = client.post(
            "/v1/diagnostics",
            json={"workspace_id": "client-controlled"},
            headers={
                "Origin": "http://127.0.0.1:3000",
                "Cookie": "cr-session=" + "t" * 43,
            },
        )
        assert response.status_code == 422

    with TestClient(create_app(settings(enabled=False))) as client:
        response = client.post(
            "/v1/diagnostics",
            json={},
            headers={"Origin": "http://127.0.0.1:3000"},
        )
        assert response.status_code == 401

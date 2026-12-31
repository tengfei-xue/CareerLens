"""Admin HTTP gates use the bound local identity, not client role claims."""

from uuid import UUID

import pytest
from cr_api import main, operations_routes
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_operations import change_role, seed_task
from test_roles import new_identity


def assert_private(response):
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_admin_routes_bind_identity_gate_origins_and_hide_internal_errors(
    monkeypatch, local_headers
):
    calls = []
    expected = WorkspaceContext(UUID(int=1), UUID(int=2))

    def access(engine, identity):
        calls.append(identity)
        return {
            "allowed": True,
            "scope": "current_workspace",
            "workspace_name": "synthetic",
            "role": "owner",
        }

    monkeypatch.setattr(operations_routes, "get_operations_access", access)
    monkeypatch.setattr(operations_routes, "record_access_decision", lambda *args: True)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.get("/v1/admin/access?role=admin&actor_id=spoof", headers=local_headers)
        assert response.status_code == 200 and response.json()["allowed"]
        assert calls == [expected]
        assert_private(response)
        response = client.get("/v1/admin/access")
        assert response.status_code == 401
        assert_private(response)
        assert calls == [expected]

        response = client.get("/v1/admin/operations")
        assert response.status_code == 401
        assert_private(response)

        def fail(*args):
            raise SQLAlchemyError("private credentials and SQL")

        monkeypatch.setattr(operations_routes, "get_operations_snapshot", fail)
        response = client.get("/v1/admin/operations", headers=local_headers)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "OPERATIONS_UNAVAILABLE"
        assert "credentials" not in response.text and "SQL" not in response.text
        assert_private(response)


@pytest.mark.integration
def test_real_admin_snapshot_demotion_and_revocation(
    db, monkeypatch, local_headers, authenticate_as
):
    identity, other = new_identity(db), new_identity(db)
    authenticate_as(identity)
    seed_task(db, other, "private task title forbidden in administrator view")
    probes = []
    monkeypatch.setattr(
        operations_routes, "redis_reachable", lambda settings: probes.append(True) or False
    )
    monkeypatch.setattr(
        operations_routes,
        "read_worker_presence",
        lambda url: pytest.fail("Redis failure must skip heartbeat"),
    )
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    with TestClient(main.create_app(settings)) as client:
        response = client.get("/v1/admin/operations", headers=local_headers)
        assert response.status_code == 200
        assert response.json()["tasks"]["total"] == 1
        assert response.json()["services"] == {
            "api": "ready",
            "database": "ready",
            "redis": "unavailable",
            "worker_heartbeat": "unavailable",
        }
        assert (
            "private task title" not in response.text and str(other.actor_id) not in response.text
        )
        assert_private(response)
        change_role(db, identity, "member")
        assert client.get("/v1/admin/access", headers=local_headers).json()["allowed"] is False
        response = client.get("/v1/admin/operations", headers=local_headers)
        assert response.status_code == 403 and len(probes) == 1
        assert_private(response)
        change_role(db, identity, "admin")
        assert client.get("/v1/admin/operations", headers=local_headers).status_code == 200
        change_role(db, identity, "member")
        assert client.get("/v1/admin/operations", headers=local_headers).status_code == 403


@pytest.mark.parametrize("presence", ["ready", "offline", "unavailable"])
def test_worker_probe_follows_authorization_and_redis_check(monkeypatch, local_headers, presence):
    calls = []
    monkeypatch.setattr(operations_routes, "record_access_decision", lambda *args: True)
    monkeypatch.setattr(
        operations_routes, "get_operations_snapshot", lambda *args: {"scope": "current_workspace"}
    )
    monkeypatch.setattr(
        operations_routes, "redis_reachable", lambda settings: calls.append("redis") or True
    )
    monkeypatch.setattr(
        operations_routes, "read_worker_presence", lambda url: calls.append("worker") or presence
    )
    with TestClient(main.create_app(research_settings())) as client:
        response = client.get("/v1/admin/operations", headers=local_headers)
        assert response.status_code == 200
        assert response.json()["services"]["worker_heartbeat"] == presence
        assert response.json()["connections"] == {
            "recruitment": "nowcoder_public",
            "learning_search": "github_public_repositories",
        }
        assert calls == ["redis", "worker"]
        calls.clear()
        monkeypatch.setattr(operations_routes, "record_access_decision", lambda *args: False)
        assert client.get("/v1/admin/operations", headers=local_headers).status_code == 403
        assert not calls


def test_redis_probe_is_bounded_and_never_reads_keys(monkeypatch):
    calls = []

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append("closed")

        def ping(self):
            calls.append("ping")
            return True

    def connect(url, **kwargs):
        assert kwargs["socket_connect_timeout"] == kwargs["socket_timeout"] == 1
        assert kwargs["retry"].get_retries() == 0
        return Client()

    monkeypatch.setattr(operations_routes.Redis, "from_url", connect)
    assert operations_routes.redis_reachable(research_settings()) is True
    assert calls == ["ping", "closed"]

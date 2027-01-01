from uuid import UUID, uuid4

from cr_api import job_discovery_routes, main
from cr_core.sources.jobs.storage import JobDiscoveryError
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings


def private(response):
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_nowcoder_comparison_uses_current_identity_and_requires_version(monkeypatch, local_headers):
    settings = research_settings()
    fetched_at = "2026-11-23T09:00:00.123456+00:00"
    calls = []

    def compare(_engine, identity, job_id, version):
        calls.append((identity, job_id, version.isoformat()))
        return {"job_id": job_id, "requirements": []}

    monkeypatch.setattr(job_discovery_routes, "get_nowcoder_comparison", compare, raising=False)
    with TestClient(main.create_app(settings)) as client:
        path = "/v1/jobs/nowcoder/475531/comparison"
        assert client.get(path, headers=local_headers).status_code == 422
        assert (
            client.get(
                path, headers=local_headers, params={"fetched_at": fetched_at[:-6]}
            ).status_code
            == 422
        )
        result = client.get(path, headers=local_headers, params={"fetched_at": fetched_at})
        assert result.status_code == 200
        private(result)
        assert result.json() == {"job_id": 475531, "requirements": []}
    assert calls == [
        (
            WorkspaceContext(UUID(int=1), UUID(int=2)),
            475531,
            fetched_at,
        )
    ]


def test_nowcoder_save_uses_server_identity_and_snapshot_version(monkeypatch, local_headers):
    settings = research_settings()
    request_id = uuid4()
    fetched_at = "2026-11-23T09:00:00.123456+00:00"
    calls = []

    def save(_engine, identity, job_id, version, retry_id):
        calls.append((identity, job_id, version.isoformat(), retry_id))
        return {"id": str(uuid4()), "source_kind": "platform"}

    monkeypatch.setattr(job_discovery_routes, "save_nowcoder_role", save)
    path = "/v1/jobs/nowcoder/475531/save"
    body = {"request_id": str(request_id), "fetched_at": fetched_at}
    with TestClient(main.create_app(settings)) as client:
        assert (
            client.post(path, headers=local_headers, json={**body, "title": "injected"}).status_code
            == 422
        )
        assert (
            client.post(
                path, headers={**local_headers, "Origin": "https://other.invalid"}, json=body
            ).status_code
            == 403
        )
        saved = client.post(path, headers=local_headers, json=body)
        assert saved.status_code == 200
        private(saved)
        assert saved.json()["source_kind"] == "platform"
    assert calls == [
        (
            WorkspaceContext(UUID(int=1), UUID(int=2)),
            475531,
            fetched_at,
            request_id,
        )
    ]


def test_discovery_api_validates_workspace_and_creates_durable_request(monkeypatch, local_headers):
    settings = research_settings()
    workspace = UUID(int=1)
    actor = UUID(int=2)
    calls = []

    def create(_engine, identity, request_id, *, query, city, limit, platform="nowcoder"):
        calls.append((identity, request_id, query, city, limit, platform))
        return {
            "id": str(uuid4()),
            "workspace_id": str(identity.workspace_id),
            "owner_id": str(identity.actor_id),
            "request_id": str(request_id),
            "platform": "nowcoder",
            "query": query,
            "city": city,
            "result_limit": limit,
            "status": "queued",
            "error_code": None,
            "scanned_count": 0,
            "skipped_count": 0,
            "discovered_count": 0,
            "attempts": 0,
            "created_at": "2026-11-23T00:00:00+00:00",
            "started_at": None,
            "finished_at": None,
            "updated_at": "2026-11-23T00:00:00+00:00",
        }

    monkeypatch.setattr(job_discovery_routes, "create_discovery_run", create)
    monkeypatch.setattr(
        job_discovery_routes,
        "get_job_discovery_snapshot",
        lambda _engine, identity: {
            "schema_version": "job-discovery-snapshot-v1",
            "owner": identity.actor_id,
        },
    )
    monkeypatch.setattr(job_discovery_routes, "get_discovery_run", lambda *_: None)
    path = f"/v1/workspaces/{workspace}/jobs/discover"
    request_id = uuid4()
    body = {"request_id": str(request_id), "query": "测试开发", "city": "重庆", "limit": 7}

    with TestClient(main.create_app(settings)) as client:
        response = client.post(path, headers=local_headers, json=body)
        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        private(response)
        assert calls == [
            (WorkspaceContext(workspace, actor), request_id, "测试开发", "重庆", 7, "nowcoder")
        ]

        other = client.post(
            f"/v1/workspaces/{uuid4()}/jobs/discover", headers=local_headers, json=body
        )
        assert other.status_code == 404
        private(other)
        assert len(calls) == 1

        snapshot = client.get(f"/v1/workspaces/{workspace}/jobs", headers=local_headers)
        assert snapshot.status_code == 200
        assert snapshot.json()["owner"] == str(actor)
        private(snapshot)

        missing = client.get(
            f"/v1/workspaces/{workspace}/jobs/discovery-runs/{uuid4()}",
            headers=local_headers,
        )
        assert missing.status_code == 404
        private(missing)


def test_job_dismissal_api_uses_server_identity_and_requires_write_origin(
    monkeypatch, local_headers
):
    settings = research_settings()
    workspace = UUID(int=1)
    actor = UUID(int=2)
    calls = []

    def dismiss(_engine, identity, payload):
        calls.append((identity, payload.model_dump()))

    monkeypatch.setattr(job_discovery_routes, "set_job_dismissal", dismiss)
    body = {"platform": "nowcoder", "platform_job_id": 475531, "dismissed": True}
    with TestClient(main.create_app(settings)) as client:
        invalid = client.post(
            "/v1/jobs/dismissals",
            headers=local_headers,
            json={**body, "owner_id": str(uuid4())},
        )
        assert invalid.status_code == 422
        forbidden = client.post(
            "/v1/jobs/dismissals",
            headers={**local_headers, "Origin": "https://attacker.invalid"},
            json=body,
        )
        assert forbidden.status_code == 403
        response = client.post("/v1/jobs/dismissals", headers=local_headers, json=body)
        assert response.status_code == 204
        wrong_workspace = client.post(
            f"/v1/workspaces/{uuid4()}/jobs/dismissals", headers=local_headers, json=body
        )
        assert wrong_workspace.status_code == 404
        scoped = client.post(
            f"/v1/workspaces/{workspace}/jobs/dismissals", headers=local_headers, json=body
        )
        assert scoped.status_code == 204
    assert calls == [
        (WorkspaceContext(workspace, actor), body),
        (WorkspaceContext(workspace, actor), body),
    ]


def test_discovery_api_rejects_invalid_payload_and_cross_site_write(local_headers):
    settings = research_settings()
    workspace = UUID(int=1)
    path = f"/v1/workspaces/{workspace}/jobs/discover"
    valid = {"request_id": str(uuid4()), "query": "测试开发", "city": "重庆", "limit": 5}
    with TestClient(main.create_app(settings)) as client:
        for payload in (
            {**valid, "owner_id": str(uuid4())},
            {**valid, "limit": 101},
            {**valid, "platform": "zhipin"},
            {**valid, "query": "   "},
            {**valid, "city": " "},
            {key: value for key, value in valid.items() if key != "request_id"},
        ):
            response = client.post(path, headers=local_headers, json=payload)
            assert response.status_code == 422
            private(response)
        response = client.post(
            path,
            headers={**local_headers, "Origin": "https://untrusted.invalid"},
            json=valid,
        )
        assert response.status_code == 403
        private(response)


def test_discovery_api_returns_conflict_when_another_run_is_active(monkeypatch, local_headers):
    settings = research_settings()
    workspace = UUID(int=1)
    monkeypatch.setattr(
        job_discovery_routes,
        "create_discovery_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(JobDiscoveryError("discovery_in_progress")),
    )
    body = {"request_id": str(uuid4()), "query": "测试开发", "city": "重庆", "limit": 5}
    with TestClient(main.create_app(settings)) as client:
        response = client.post(
            f"/v1/workspaces/{workspace}/jobs/discover", headers=local_headers, json=body
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "DISCOVERY_IN_PROGRESS"
        current = client.post("/v1/jobs/discover", headers=local_headers, json=body)
        assert current.status_code == 409
        assert current.json()["error"]["code"] == "DISCOVERY_IN_PROGRESS"


def test_current_identity_job_discovery_routes(monkeypatch, local_headers):
    settings = research_settings()
    workspace = UUID(int=1)
    actor = UUID(int=2)
    calls = []
    run_id = uuid4()
    monkeypatch.setattr(
        job_discovery_routes,
        "create_discovery_run",
        lambda _engine, identity, request_id, **values: (
            calls.append((identity, request_id, values))
            or {"id": str(run_id), "workspace_id": str(identity.workspace_id), "status": "queued"}
        ),
    )
    monkeypatch.setattr(
        job_discovery_routes,
        "get_job_discovery_snapshot",
        lambda _engine, identity: {
            "schema_version": "job-discovery-snapshot-v1",
            "owner": str(identity.actor_id),
        },
    )
    monkeypatch.setattr(
        job_discovery_routes,
        "get_discovery_run",
        lambda _engine, identity, requested: {
            "id": str(requested),
            "owner_id": str(identity.actor_id),
        },
    )
    identity = WorkspaceContext(workspace, actor)
    body = {"request_id": str(uuid4()), "query": "测试开发", "city": "重庆", "limit": 10}

    with TestClient(main.create_app(settings)) as client:
        response = client.post("/v1/jobs/discover", headers=local_headers, json=body)
        assert response.status_code == 202
        assert response.json()["id"] == str(run_id)
        private(response)
        assert calls == [
            (
                identity,
                UUID(body["request_id"]),
                {
                    "query": "测试开发",
                    "city": "重庆",
                    "limit": 10,
                    "platform": "nowcoder",
                },
            )
        ]

        scoped = client.post(
            f"/v1/workspaces/{workspace}/jobs/discover", headers=local_headers, json=body
        )
        assert scoped.status_code == 202

        snapshot = client.get("/v1/jobs", headers=local_headers)
        assert snapshot.json()["owner"] == str(actor)
        private(snapshot)

        receipt = client.get(f"/v1/jobs/discovery-runs/{run_id}", headers=local_headers)
        assert receipt.json()["owner_id"] == str(actor)
        private(receipt)

        forbidden = client.post(
            "/v1/jobs/discover",
            headers={**local_headers, "Origin": "https://untrusted.invalid"},
            json=body,
        )
        assert forbidden.status_code == 403

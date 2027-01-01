import base64
import hashlib
import json
import os
from uuid import UUID, uuid4

import pytest
from cr_api import main, operations_routes, privacy_routes, profile_routes, research_routes
from cr_api.main import create_app
from cr_core.config import Settings
from cr_core.research.report import ReportError
from cr_core.research.tasks import ResearchTaskError, TaskHandle
from cr_core.tenancy import WorkspaceContext
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text
from test_database import db as db
from test_source_publication import artifact as artifact

TEST_SOURCE_URL = (
    "https://raw.githubusercontent.com/langchain-ai/langgraph/"
    "0123456789abcdef0123456789abcdef01234567/README.md"
)


def test_privacy_authorization_list_is_read_only_and_owner_bound(monkeypatch, local_headers):
    calls = []

    def list_authorizations(engine, identity, *, limit, offset):
        calls.append((identity, limit, offset))
        return {"items": [], "next_offset": None}

    monkeypatch.setattr(privacy_routes, "list_model_authorizations", list_authorizations)
    with TestClient(main.create_app(research_settings())) as client:
        path = "/v1/privacy/model-authorizations"
        response = client.get(path + "?limit=10&offset=5", headers=local_headers)
        assert response.status_code == 200
        assert response.json() == {"items": [], "next_offset": None}
        assert response.headers["cache-control"] == "private, no-store"
        assert client.get(path + "?limit=51", headers=local_headers).status_code == 422
    assert len(calls) == 1
    identity, limit, offset = calls[0]
    assert identity.actor_id == UUID(int=2)
    assert (limit, offset) == (10, 5)


def test_privacy_authorization_withdrawal_requires_origin_and_maps_conflict(
    monkeypatch, local_headers
):
    from cr_core.personal_authorizations import AuthorizationError

    run_id = uuid4()
    calls = []

    def withdraw(engine, identity, key):
        calls.append((identity.actor_id, key))
        raise AuthorizationError("model_authorization_already_used")

    monkeypatch.setattr(privacy_routes, "withdraw_model_authorization", withdraw)
    with TestClient(main.create_app(research_settings())) as client:
        path = f"/v1/privacy/model-authorizations/{run_id}/withdrawal"
        rejected = client.post(
            path, headers={**local_headers, "Origin": "https://elsewhere.invalid"}
        )
        assert rejected.status_code == 403
        assert calls == []
        response = client.post(path, headers=local_headers)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "MODEL_AUTHORIZATION_ALREADY_USED"
        assert response.headers["cache-control"] == "private, no-store"
    assert calls == [(UUID(int=2), run_id)]


def test_local_authentication_is_always_enabled(monkeypatch):
    from types import SimpleNamespace

    from cr_api import main

    class FakeRedis:
        async def aclose(self):
            pass

    engine = SimpleNamespace(dispose=lambda: None)
    monkeypatch.setattr(main, "create_db_engine", lambda _settings, **_kwargs: engine)
    monkeypatch.setattr(main.AsyncRedis, "from_url", lambda *args, **kwargs: FakeRedis())
    app = create_app(research_settings())
    assert app is not None


def test_profile_plan_routes_use_server_identity_and_revision(monkeypatch, local_headers):
    from cr_api import main
    from test_research_planning import profile_input

    calls = []

    def operation(name):
        def call(*args):
            calls.append((name, args))
            return {"task_id": str(args[2]), "operation": name}

        return call

    for name in (
        "create_plan",
        "get_research_plan",
        "revise_research_plan",
        "decide_research_plan",
    ):
        monkeypatch.setattr(main, name, operation(name))
    task = str(uuid4())
    from cr_core.research.planning import ProfileInput, generate_plan

    content = generate_plan(ProfileInput.model_validate(profile_input())).model_dump(mode="json")
    with TestClient(create_app(research_settings())) as client:
        assert (
            client.post(
                "/v1/research-plans",
                json={"task_id": task, "input": profile_input()},
                headers=local_headers,
            ).status_code
            == 201
        )
        assert (
            client.get(f"/v1/research-tasks/{task}/plan", headers=local_headers).status_code == 200
        )
        assert (
            client.post(
                f"/v1/research-tasks/{task}/plan",
                json={"revision": 1, "content": content},
                headers=local_headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/v1/research-tasks/{task}/plan/decision",
                json={"revision": 2, "digest": "a" * 64, "decision": "confirmed"},
                headers=local_headers,
            ).status_code
            == 200
        )
    assert [v[0] for v in calls] == [
        "create_plan",
        "get_research_plan",
        "revise_research_plan",
        "decide_research_plan",
    ]
    assert all(v[1][1] == WorkspaceContext(UUID(int=1), UUID(int=2)) for v in calls)
    assert calls[-1][1][3:6] == (2, "a" * 64, "confirmed")
    assert calls[-1][1][6] is not None


def test_memory_suggestions_use_authenticated_server_identity(monkeypatch, local_headers):
    from cr_api import memory_routes

    path = "/v1/memory/suggestions"
    calls = []

    def read(_engine, actor, *, include_task_answers):
        calls.append((actor, include_task_answers))
        return {"profile_revision": 1, "suggestions": []}

    monkeypatch.setattr(memory_routes, "list_suggestions", read)
    with TestClient(create_app(research_settings()), base_url="http://127.0.0.1") as client:
        assert client.get(path).status_code == 401
        result = client.get(path, headers=local_headers)
        assert result.status_code == 200
        assert result.headers["Cache-Control"] == "private, no-store"
        assert result.json() == {"profile_revision": 1, "suggestions": []}
        assert (
            client.get(
                path, params={"include_task_answers": "true"}, headers=local_headers
            ).status_code
            == 200
        )
    assert calls == [
        (WorkspaceContext(UUID(int=1), UUID(int=2)), choice) for choice in (False, True)
    ]


def test_memory_suggestion_accept_requires_origin_and_validated_profile_revision(
    monkeypatch, local_headers
):
    from cr_api import memory_routes

    candidate = uuid4()
    path = f"/v1/memory/suggestions/{candidate}/acceptance"
    calls = []

    def accept(_engine, identity, suggestion_id, revision):
        calls.append((identity, suggestion_id, revision))
        raise memory_routes.MemoryError("memory_suggestion_stale")

    monkeypatch.setattr(memory_routes, "accept_suggestion", accept)
    with TestClient(create_app(research_settings(memory_api_enabled=True))) as client:
        assert (
            client.post(
                path,
                json={"profile_revision": 1},
                headers={
                    **local_headers,
                    "Origin": "https://other.invalid",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(path, json={"profile_revision": "1"}, headers=local_headers).status_code
            == 422
        )
        result = client.post(path, json={"profile_revision": 1}, headers=local_headers)
        assert result.status_code == 409
        assert result.json()["error"]["code"] == "MEMORY_SUGGESTION_STALE"
    assert calls == [(WorkspaceContext(UUID(int=1), UUID(int=2)), candidate, 1)]


def test_memory_suggestion_dismissal_requires_origin_and_revision(monkeypatch, local_headers):
    from cr_api import memory_routes

    candidate = uuid4()
    path = f"/v1/memory/suggestions/{candidate}/dismissal"
    calls = []
    monkeypatch.setattr(memory_routes, "dismiss_suggestion", lambda _, *args: calls.append(args))
    with TestClient(create_app(research_settings(memory_api_enabled=True))) as client:
        assert (
            client.post(
                path,
                json={"profile_revision": 1},
                headers={
                    **local_headers,
                    "Origin": "https://other.invalid",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(path, json={"profile_revision": "1"}, headers=local_headers).status_code
            == 422
        )
        response = client.post(path, json={"profile_revision": 1}, headers=local_headers)
    assert (response.status_code, response.content) == (204, b"")
    assert calls == [(WorkspaceContext(UUID(int=1), UUID(int=2)), candidate, 1)]


def test_memory_failures_keep_domain_errors_separate_from_unavailable_storage(
    monkeypatch, local_headers
):
    from cr_api import memory_routes

    def unavailable(*args, **kwargs):
        raise RuntimeError("private-connection-detail")

    monkeypatch.setattr(memory_routes, "list_facts", unavailable)
    monkeypatch.setattr(memory_routes, "dismiss_suggestion", unavailable)
    with TestClient(create_app(research_settings())) as client:
        facts = client.get("/v1/memory/facts", headers=local_headers)
        dismissed = client.post(
            f"/v1/memory/suggestions/{uuid4()}/dismissal",
            json={"profile_revision": 1},
            headers=local_headers,
        )
        for response, code in (
            (facts, "MEMORY_UNAVAILABLE"),
            (dismissed, "MEMORY_SUGGESTIONS_UNAVAILABLE"),
        ):
            assert response.status_code == 503
            assert response.json()["error"]["code"] == code
            assert "private-connection-detail" not in response.text


def test_memory_reuse_requires_authentication_and_trusted_write(monkeypatch, local_headers):
    from cr_api import memory_routes

    path = "/v1/memory/reuse"
    calls = []
    monkeypatch.setattr(
        memory_routes,
        "get_memory_reuse",
        lambda _engine, _identity: {
            "enabled": False,
            "revision": 0,
        },
    )

    def save(_engine, identity, payload):
        calls.append((identity, payload.enabled, payload.expected_revision))
        return {"enabled": True, "revision": 1}

    monkeypatch.setattr(memory_routes, "save_memory_reuse", save)
    with TestClient(create_app(research_settings())) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=local_headers).json() == {"enabled": False, "revision": 0}
        payload = {"enabled": True, "expected_revision": 0}
        response = client.put(
            path, json=payload, headers={**local_headers, "Origin": "https://other.invalid"}
        )
        assert response.status_code == 403
        assert (
            client.put(path, json={**payload, "enabled": 1}, headers=local_headers).status_code
            == 422
        )
        response = client.put(path, json=payload, headers=local_headers)
        assert response.json() == {"enabled": True, "revision": 1}
        assert response.headers["Cache-Control"] == "private, no-store"
    assert calls == [(WorkspaceContext(UUID(int=1), UUID(int=2)), True, 0)]


def test_profile_routes_use_server_identity_and_revision(monkeypatch, local_headers):
    from cr_core.profile import ProfileError

    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    calls = []
    scheduled = []

    def read(engine, actor):
        calls.append(("read", engine, actor))
        return {"revision": 0, "content": None}

    def save(engine, actor, payload):
        calls.append(("save", engine, actor, payload.expected_revision))
        if payload.expected_revision != 0:
            raise ProfileError("profile_revision_conflict")
        return {"revision": 1, "content": payload.content}

    def changes(engine, actor, *, limit):
        calls.append(("changes", engine, actor, limit))
        return [
            {"revision": 1, "created_at": "2026-11-15T12:00:00Z", "changed_sections": ["基本信息"]}
        ]

    monkeypatch.setattr(profile_routes, "get_profile", read)
    monkeypatch.setattr(profile_routes, "list_profile_changes", changes)
    monkeypatch.setattr(profile_routes, "replace_profile", save)
    monkeypatch.setattr(
        profile_routes,
        "schedule_profile_discovery",
        lambda _engine, _identity, saved: scheduled.append(saved),
    )
    body = {
        "request_id": str(uuid4()),
        "expected_revision": 0,
        "content": {"basics": {"summary": "用户自述的经历"}, "experience": []},
    }
    with TestClient(create_app(research_settings())) as client:
        assert client.get("/v1/profile", headers=local_headers).json()["revision"] == 0
        history = client.get("/v1/profile/changes?limit=5", headers=local_headers)
        assert history.status_code == 200
        assert history.json()[0]["changed_sections"] == ["基本信息"]
        assert client.get("/v1/profile/changes?limit=21", headers=local_headers).status_code == 422
        saved = client.put("/v1/profile", json=body, headers=local_headers)
        assert saved.status_code == 200, saved.text
        stale = client.put(
            "/v1/profile", json={**body, "expected_revision": 1}, headers=local_headers
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "PROFILE_REVISION_CONFLICT"
        invalid = client.put(
            "/v1/profile", json={**body, "unexpected": True}, headers=local_headers
        )
        assert invalid.status_code == 422
        rejected = client.put(
            "/v1/profile",
            json=body,
            headers={**local_headers, "Origin": "http://other.invalid"},
        )
        assert rejected.status_code == 403
    assert calls[0][0:1] == ("read",) and calls[0][2] == identity
    assert calls[1] == ("changes", calls[1][1], identity, 5)
    assert calls[2] == ("save", calls[2][1], identity, 0)
    assert calls[3][0] == "save" and calls[3][-1] == 1
    assert len(scheduled) == 1


@pytest.mark.integration
def test_role_profile_comparison_api_uses_saved_owner_versions(db, local_headers, authenticate_as):
    from test_profile import new_identity, profile_request

    owner = new_identity(db)
    database_url = db.app.url.render_as_string(hide_password=False)
    app_settings = research_settings(
        database_url=database_url,
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    role_id = uuid4()
    role_path = f"/v1/roles/{role_id}"
    profile_body = profile_request(
        0,
        content={
            "basics": {"summary": "使用 Python 构建后端服务"},
            "work": [],
            "projects": [],
            "learning": [],
        },
    ).model_dump(mode="json")
    role_body = {
        "role_id": str(role_id),
        "request_id": str(uuid4()),
        "expected_revision": 0,
        "title": "Python 工程师",
        "description": "使用 Python 构建后端服务\n具备 Kubernetes 集群维护经验",
        "source_kind": "manual",
    }
    headers = {**local_headers, **authenticate_as(owner)}

    with TestClient(create_app(app_settings)) as client:
        saved_profile = client.put("/v1/profile", json=profile_body, headers=headers)
        assert saved_profile.status_code == 200
        saved_role = client.put(role_path, json=role_body, headers=headers)
        assert saved_role.status_code == 200
        comparison = client.get(f"{role_path}/profile-comparison", headers=headers)
        assert comparison.status_code == 200
        data = comparison.json()
        assert data["profile_revision"] == saved_profile.json()["revision"]
        assert data["role_revision"] == saved_role.json()["revision"]
        assert [item["status"] for item in data["requirements"]] == [
            "related_background",
            "not_mentioned",
        ]
        assert data["interpretation"] == "not_mentioned_means_unknown"
        context = client.get(f"{role_path}/preparation-context", headers=headers)
        assert context.status_code == 200
        context_data = context.json()
        assert context_data["role"]["revision"] == saved_role.json()["revision"]
        assert context_data["profile"] == {
            "revision": saved_profile.json()["revision"],
            "content_sha256": saved_profile.json()["content_sha256"],
        }
        assert context_data["comparison"]["role_revision"] == context_data["role"]["revision"]
        assert context_data["comparison"]["profile_revision"] == context_data["profile"]["revision"]
        assert "content" not in context_data["profile"]


def test_role_profile_comparison_api_uses_server_identity(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.tenancy import WorkspaceContext

    role_id = uuid4()
    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    calls = []

    def compare(_engine, _identity, requested_role_id):
        calls.append((_identity, requested_role_id))
        return {"role_id": str(requested_role_id), "profile_revision": 3}

    monkeypatch.setattr(main, "get_role_profile_comparison", compare)
    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"/v1/roles/{role_id}/profile-comparison", headers=local_headers)
    assert response.status_code == 200
    assert response.json() == {"role_id": str(role_id), "profile_revision": 3}
    assert calls == [(identity, role_id)]


def test_role_preparation_context_api_uses_server_identity(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.tenancy import WorkspaceContext

    role_id = uuid4()
    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    calls = []

    def read_context(_engine, _identity, requested_role_id):
        calls.append((_identity, requested_role_id))
        return {
            "schema_version": "role-preparation-context-v1",
            "role": {"id": str(requested_role_id)},
        }

    monkeypatch.setattr(main, "get_role_preparation_context", read_context)
    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"/v1/roles/{role_id}/preparation-context", headers=local_headers)
    assert response.status_code == 200
    assert response.json() == {
        "schema_version": "role-preparation-context-v1",
        "role": {"id": str(role_id)},
    }
    assert calls == [(identity, role_id)]


def test_requirement_decision_api_uses_server_identity_and_reports_stale_context(
    monkeypatch, local_headers
):
    from cr_core.requirement_decisions import RequirementDecisionError

    role_id, request_id = uuid4(), uuid4()
    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    calls = []

    def save(_engine, actor, requested_role_id, line, payload):
        calls.append((actor, requested_role_id, line, payload.request_id))
        raise RequirementDecisionError("requirement_decision_context_stale")

    monkeypatch.setattr(main, "save_requirement_decision", save)
    payload = {
        "request_id": str(request_id),
        "expected_revision": 0,
        "role_revision": 1,
        "role_sha256": "a" * 64,
        "profile_revision": 1,
        "profile_sha256": "b" * 64,
        "requirement_sha256": "c" * 64,
        "status": "no_experience",
    }
    with TestClient(create_app(research_settings())) as client:
        response = client.put(
            f"/v1/roles/{role_id}/requirements/1/decision",
            json=payload,
            headers=local_headers,
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "REQUIREMENT_DECISION_CONTEXT_STALE"
    assert calls == [(identity, role_id, 1, request_id)]


def test_interview_preparation_plan_api_uses_server_identity_and_returns_saved_draft(
    monkeypatch, local_headers
):
    from cr_api import main

    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    role_id = uuid4()
    request_id = uuid4()
    calls = []

    def save(_engine, _identity, payload):
        calls.append((_identity, payload))
        return {"id": str(uuid4()), "snapshot": {"role": {"id": str(role_id)}}}

    monkeypatch.setattr(main, "create_preparation_plan", save)
    body = {
        "request_id": str(request_id),
        "role_id": str(role_id),
        "role_revision": 2,
        "role_sha256": "a" * 64,
        "profile_revision": 3,
        "profile_sha256": "b" * 64,
        "deliverables": ["gap_report", "interview_checklist"],
        "time_budget_seconds": 600,
    }
    with TestClient(create_app(research_settings())) as client:
        response = client.post("/v1/interview-preparation-plans", json=body, headers=local_headers)
        invalid = client.post(
            "/v1/interview-preparation-plans",
            json={**body, "time_budget_seconds": 601},
            headers=local_headers,
        )
    assert response.status_code == 201
    assert response.json()["snapshot"]["role"]["id"] == str(role_id)
    assert calls[0][0] == identity
    assert calls[0][1].role_id == role_id
    assert calls[0][1].request_id == request_id
    assert invalid.status_code == 422
    assert len(calls) == 1


def test_interview_preparation_plan_api_maps_stale_snapshot_to_conflict(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.preparation_plans import PreparationPlanError

    def stale(*_args):
        raise PreparationPlanError("preparation_context_stale")

    monkeypatch.setattr(main, "create_preparation_plan", stale)
    body = {
        "request_id": str(uuid4()),
        "role_id": str(uuid4()),
        "role_revision": 1,
        "role_sha256": "a" * 64,
        "profile_revision": 1,
        "profile_sha256": "b" * 64,
        "deliverables": ["gap_report"],
        "time_budget_seconds": 1200,
    }
    with TestClient(create_app(research_settings())) as client:
        response = client.post("/v1/interview-preparation-plans", json=body, headers=local_headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PREPARATION_CONTEXT_STALE"


def test_interview_preparation_draft_catalog_uses_server_identity_and_returns_summaries(
    monkeypatch, local_headers
):
    from cr_api import main

    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    draft_id = uuid4()
    role_id = uuid4()
    created_at = "2026-11-25T08:00:00+00:00"
    calls = []

    def list_drafts(_engine, requested_identity):
        calls.append(requested_identity)
        return [
            {
                "id": draft_id,
                "role_id": role_id,
                "role_company": "示例公司",
                "role_title": "LangGraph 应用工程师",
                "created_at": created_at,
                "owner_id": str(uuid4()),
                "snapshot": {"profile": {"revision": 3}},
            }
        ]

    monkeypatch.setattr(main, "list_preparation_drafts", list_drafts, raising=False)
    path = "/v1/interview-preparation-plans"
    with TestClient(create_app(research_settings())) as client:
        response = client.get(path, headers=local_headers)
        denied = client.get(path)

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": str(draft_id),
            "role_id": str(role_id),
            "role_company": "示例公司",
            "role_title": "LangGraph 应用工程师",
            "created_at": created_at,
        }
    ]
    assert calls == [identity]
    assert denied.status_code == 401


def test_read_preparation_draft_is_owner_scoped(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.preparation_plans import PreparationPlanError

    plan_id = uuid4()
    calls = []

    def read(_engine, identity, requested):
        calls.append((identity, requested))
        if requested != plan_id:
            raise PreparationPlanError("preparation_plan_not_found")
        return {"id": str(plan_id), "digest": "a" * 64}

    monkeypatch.setattr(main, "get_preparation_plan", read)
    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"/v1/interview-preparation-plans/{plan_id}", headers=local_headers)
        missing = client.get(f"/v1/interview-preparation-plans/{uuid4()}", headers=local_headers)
        denied = client.get(f"/v1/interview-preparation-plans/{plan_id}")
    assert response.status_code == 200 and response.json()["id"] == str(plan_id)
    assert len(calls) == 2
    assert all(identity == WorkspaceContext(UUID(int=1), UUID(int=2)) for identity, _ in calls)
    assert calls[0][1] == plan_id and calls[1][1] != plan_id
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "PREPARATION_PLAN_NOT_FOUND"
    assert denied.status_code == 401


def test_convert_preparation_api_binds_digest_and_server_identity(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.preparation_model_policy import PreparationModelPolicy
    from cr_core.preparation_plans import PreparationPlanError
    from test_model_plan_consent import quota
    from test_preparation_model_conversion import config

    draft_id, task_id = uuid4(), uuid4()
    calls = []

    def convert(_engine, identity, requested, digest, **options):
        assert options["model_config"] == config()
        calls.append((identity, requested, digest))
        if digest == "0" * 64:
            raise PreparationPlanError("no_relevant_published_source")
        return {"task_id": str(task_id), "task_status": "waiting_user"}

    monkeypatch.setattr(main, "convert_preparation_plan", convert)
    policy = PreparationModelPolicy(account_id=uuid4(), config=config(), quota=quota())
    monkeypatch.setattr(
        main,
        "load_effective_preparation_model_policy",
        lambda _engine, _identity, _settings: policy,
    )
    endpoint = f"/v1/interview-preparation-plans/{draft_id}/research-plan"
    with TestClient(create_app(research_settings())) as client:
        result = client.post(endpoint, json={"digest": "a" * 64}, headers=local_headers)
        missing = client.post(endpoint, json={"digest": "0" * 64}, headers=local_headers)
        for extra in (
            {"goal": "client goal"},
            {"source_urls": [TEST_SOURCE_URL]},
            {"owner_id": str(uuid4())},
        ):
            assert (
                client.post(
                    endpoint, json={"digest": "a" * 64, **extra}, headers=local_headers
                ).status_code
                == 422
            )
        denied = client.post(
            endpoint,
            json={"digest": "a" * 64},
            headers={**local_headers, "Origin": "https://evil.invalid"},
        )
    assert result.status_code == 201 and result.json()["task_id"] == str(task_id)
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "NO_RELEVANT_PUBLISHED_SOURCE"
    assert denied.status_code == 403 and len(calls) == 2
    assert calls[0] == (WorkspaceContext(UUID(int=1), UUID(int=2)), draft_id, "a" * 64)


def test_convert_preparation_imports_one_reviewed_source_then_revalidates(
    monkeypatch, local_headers
):
    from cr_core import learning_publication
    from cr_core.preparation_execution import PreparationSourceMissing
    from cr_core.preparation_model_policy import PreparationModelPolicy
    from test_model_plan_consent import quota
    from test_preparation_model_conversion import config

    calls = []
    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    draft_id = uuid4()

    def convert(engine, actor, plan, digest, **options):
        assert (actor, plan, digest) == (identity, draft_id, "a" * 64)
        calls.append("convert")
        if calls == ["convert"]:
            raise PreparationSourceMissing("React")
        return {"task_status": "waiting_user"}

    def publish(engine, actor, objects, topic):
        assert actor == identity and topic == "React"
        calls.append("publish")

    monkeypatch.setattr(main, "convert_preparation_plan", convert)
    monkeypatch.setattr(learning_publication, "publish_learning_document", publish)
    policy = PreparationModelPolicy(account_id=uuid4(), config=config(), quota=quota())
    monkeypatch.setattr(
        main,
        "load_effective_preparation_model_policy",
        lambda _engine, _identity, _settings: policy,
    )
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            f"/v1/interview-preparation-plans/{draft_id}/research-plan",
            json={"digest": "a" * 64},
            headers=local_headers,
        )
    assert response.status_code == 201
    assert calls == ["convert", "publish", "convert"]


def test_convert_preparation_tries_each_matching_reviewed_source(monkeypatch, local_headers):
    from cr_core import learning_publication
    from cr_core.preparation_execution import PreparationSourceMissing
    from cr_core.preparation_model_policy import PreparationModelPolicy
    from test_model_plan_consent import quota
    from test_preparation_model_conversion import config

    calls = []
    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    draft_id = uuid4()

    def convert(engine, actor, plan, digest, **options):
        assert (actor, plan, digest) == (identity, draft_id, "a" * 64)
        calls.append("convert")
        if len([call for call in calls if call == "convert"]) == 1:
            raise PreparationSourceMissing("React")
        if len([call for call in calls if call == "convert"]) == 2:
            raise PreparationSourceMissing("Java")
        assert options["allow_source_fallback"] is False
        return {"task_status": "waiting_user"}

    def publish(engine, actor, objects, topic):
        assert actor == identity
        calls.append("publish:" + topic)

    monkeypatch.setattr(main, "convert_preparation_plan", convert)
    monkeypatch.setattr(learning_publication, "publish_learning_document", publish)
    policy = PreparationModelPolicy(account_id=uuid4(), config=config(), quota=quota())
    monkeypatch.setattr(
        main,
        "load_effective_preparation_model_policy",
        lambda _engine, _identity, _settings: policy,
    )
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            f"/v1/interview-preparation-plans/{draft_id}/research-plan",
            json={"digest": "a" * 64},
            headers=local_headers,
        )
    assert response.status_code == 201
    assert calls == ["convert", "publish:React", "convert", "publish:Java", "convert"]


def test_convert_preparation_stops_repeating_and_keeps_honest_fallback(monkeypatch, local_headers):
    from cr_core import learning_publication
    from cr_core.preparation_execution import PreparationSourceMissing
    from cr_core.preparation_model_policy import PreparationModelPolicy
    from test_model_plan_consent import quota
    from test_preparation_model_conversion import config

    calls = []
    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    draft_id = uuid4()

    def convert(engine, actor, plan, digest, **options):
        calls.append(options["allow_source_fallback"])
        if not options["allow_source_fallback"]:
            raise PreparationSourceMissing("React")
        return {"task_status": "waiting_user"}

    def publish(engine, actor, objects, topic):
        assert actor == identity and topic == "React"
        calls.append("publish")

    monkeypatch.setattr(main, "convert_preparation_plan", convert)
    monkeypatch.setattr(learning_publication, "publish_learning_document", publish)
    policy = PreparationModelPolicy(account_id=uuid4(), config=config(), quota=quota())
    monkeypatch.setattr(
        main,
        "load_effective_preparation_model_policy",
        lambda _engine, _identity, _settings: policy,
    )
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            f"/v1/interview-preparation-plans/{draft_id}/research-plan",
            json={"digest": "a" * 64},
            headers=local_headers,
        )
    assert response.status_code == 201
    assert calls == [False, "publish", False, True]


def test_role_profile_comparison_api_requires_saved_profile(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.preparation import PreparationError

    role_id = uuid4()

    def compare(_engine, _identity, requested_role_id):
        assert requested_role_id == role_id
        raise PreparationError("profile_not_found")

    monkeypatch.setattr(main, "get_role_profile_comparison", compare)
    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"/v1/roles/{role_id}/profile-comparison", headers=local_headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PROFILE_NOT_FOUND"


@pytest.mark.integration
def test_role_api_persists_replays_archives_and_isolates_owners(db, local_headers, authenticate_as):
    from test_roles import new_identity

    owner = new_identity(db)
    other = new_identity(db)
    database_url = db.app.url.render_as_string(hide_password=False)

    def settings_for(identity):
        return research_settings(
            database_url=database_url,
            research_workspace_id=str(identity.workspace_id),
            research_actor_id=str(identity.actor_id),
        )

    role_id = uuid4()
    path = f"/v1/roles/{role_id}"
    body = {
        "role_id": str(role_id),
        "request_id": str(uuid4()),
        "expected_revision": 0,
        "title": "合成后端工程师",
        "description": "Python 服务开发与 PostgreSQL",
        "source_kind": "user_url",
        "source_url": "HTTPS://example.invalid/jobs/1",
    }
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings_for(owner))) as client:
        saved = client.put(path, json=body, headers=headers)
        assert saved.status_code == 200
        first = saved.json()
        assert first["source_url"] == "https://example.invalid/jobs/1"
        assert first["archived"] is False and first["revision"] == 1
        assert client.put(path, json=body, headers=headers).json() == first
        assert client.get("/v1/roles", headers=headers).json() == [first]
        assert client.get(path, headers=headers).json() == first
        archive_body = {
            **body,
            "request_id": str(uuid4()),
            "expected_revision": 1,
            "archived": True,
        }
        denied = client.put(
            path, json=archive_body, headers={**headers, "Origin": "https://other.invalid"}
        )
        assert denied.status_code == 403
        assert client.get(path, headers=headers).json() == first
        archived = client.put(path, json=archive_body, headers=headers).json()
        assert archived["archived"] is True and archived["revision"] == 2
        assert client.get("/v1/roles", headers=headers).json() == []
        assert client.get("/v1/roles?archived=true", headers=headers).json() == [archived]
        assert client.put(path, json=archive_body, headers=headers).json() == archived
        stale = client.put(path, json={**body, "request_id": str(uuid4())}, headers=headers)
        assert stale.status_code == 409
        restore = client.put(
            path,
            json={**body, "expected_revision": 2, "request_id": str(uuid4())},
            headers=headers,
        ).json()
        assert restore["revision"] == 3 and restore["archived"] is False

    for identity in (other, db.b.context):
        authenticate_as(identity)
        with TestClient(create_app(settings_for(identity))) as client:
            assert client.get(path, headers=headers).status_code == 404
            assert client.get("/v1/roles", headers=headers).json() == []
            assert client.get("/v1/roles?archived=true", headers=headers).json() == []


def test_role_routes_use_server_identity_and_reject_revision_conflicts(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.roles import RoleError

    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    role_id = uuid4()
    calls = []

    def roles(engine, actor, *, archived=False):
        calls.append(("list", engine, actor))
        return []

    def role(engine, actor, key):
        calls.append(("read", engine, actor, key))
        return {"id": key, "revision": 1}

    def save(engine, actor, payload):
        calls.append(("save", engine, actor, payload.expected_revision))
        if payload.expected_revision != 0:
            raise RoleError("role_revision_conflict")
        return {"id": payload.role_id, "revision": 1}

    monkeypatch.setattr(main, "list_roles", roles)
    monkeypatch.setattr(main, "get_role", role)
    monkeypatch.setattr(main, "save_role", save)
    body = {
        "request_id": str(uuid4()),
        "role_id": str(role_id),
        "expected_revision": 0,
        "title": "后端工程师",
        "company": None,
        "location": None,
        "source_kind": "manual",
        "source_url": None,
        "description": "服务端开发",
    }
    with TestClient(create_app(research_settings())) as client:
        listing = client.get("/v1/roles", headers=local_headers)
        detail = client.get(f"/v1/roles/{role_id}", headers=local_headers)
        saved = client.put(f"/v1/roles/{role_id}", json=body, headers=local_headers)
        assert listing.json() == []
        assert detail.json()["id"] == str(role_id)
        assert saved.status_code == 200
        for response in (listing, detail, saved):
            assert response.headers["cache-control"] == "private, no-store"
            assert response.headers["x-content-type-options"] == "nosniff"
        stale = client.put(
            f"/v1/roles/{role_id}",
            json={**body, "expected_revision": 1},
            headers=local_headers,
        )
        assert stale.status_code == 409
        assert stale.headers["cache-control"] == "private, no-store"
        assert stale.json()["error"]["code"] == "ROLE_REVISION_CONFLICT"
        mismatch = client.put(f"/v1/roles/{uuid4()}", json=body, headers=local_headers)
        assert mismatch.status_code == 422
        writes_before = len(calls)
        forged = client.put(
            f"/v1/roles/{role_id}",
            json={**body, "source_kind": "platform"},
            headers=local_headers,
        )
        assert forged.status_code == 422
        assert len(calls) == writes_before
    assert calls[0][0:1] == ("list",) and calls[0][2] == identity
    assert calls[1] == ("read", calls[1][1], identity, role_id)
    assert calls[2] == ("save", calls[2][1], identity, 0)


@pytest.mark.parametrize("invalid", ["\x00", "\ud800"])
def test_role_invalid_unicode_is_a_validation_error(monkeypatch, local_headers, invalid):
    from cr_api import main

    def forbidden(*args):
        pytest.fail("invalid text reached storage")

    monkeypatch.setattr(main, "save_role", forbidden)
    role_id = uuid4()
    body = {
        "role_id": str(role_id),
        "request_id": str(uuid4()),
        "expected_revision": 0,
        "title": "Backend",
        "source_kind": "manual",
        "description": "private" + invalid,
    }
    with TestClient(create_app(research_settings())) as client:
        response = client.put(
            f"/v1/roles/{role_id}",
            content=json.dumps(body, ensure_ascii=True),
            headers={**local_headers, "Content-Type": "application/json"},
        )
    assert response.status_code == 422
    assert "private" not in response.text


@pytest.fixture
def open_role_parse_limit(monkeypatch):
    async def allow(*_args):
        return None

    monkeypatch.setattr(main, "enforce_sliding_window", allow)


def test_role_url_parse_route_uses_server_operation_and_local_host(
    monkeypatch, local_headers, open_role_parse_limit
):
    from cr_api import main

    calls = []

    def parse(url):
        calls.append(url)
        return {
            "title": "Python 后端",
            "company": "示例公司",
            "location": None,
            "description": "岗位原文",
        }

    monkeypatch.setattr(main, "parse_role_url", parse)
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            "/v1/roles/parse",
            json={"url": "https://www.nowcoder.com/jobs/detail/1"},
            headers=local_headers,
        )
        invalid = client.post("/v1/roles/parse", json={"url": " "}, headers=local_headers)
        unauthenticated = client.post(
            "/v1/roles/parse",
            json={"url": "https://www.nowcoder.com/jobs/detail/1"},
            headers={"Origin": "http://127.0.0.1:3000"},
        )
        cross_site = client.post(
            "/v1/roles/parse",
            json={"url": "https://www.nowcoder.com/jobs/detail/1"},
            headers={**local_headers, "Origin": "https://other.invalid"},
        )
    assert response.status_code == 200
    assert response.json()["title"] == "Python 后端"
    assert invalid.status_code == 422
    assert unauthenticated.status_code == 401
    assert cross_site.status_code == 403
    assert calls == ["https://www.nowcoder.com/jobs/detail/1"]


def test_role_url_parse_rate_limit_is_scoped_and_blocks_fetching(monkeypatch, local_headers):
    from cr_api.rate_limit import RateLimitExceeded, hashed_key

    calls, limits = [], []

    async def limited(redis, key, limit, window_seconds):
        limits.append((key, limit, window_seconds))
        raise RateLimitExceeded(17)

    monkeypatch.setattr(main, "enforce_sliding_window", limited)
    monkeypatch.setattr(main, "parse_role_url", lambda url: calls.append(url))
    settings = research_settings(role_parse_rate_limit=3, role_parse_rate_window_seconds=90)
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/v1/roles/parse",
            json={"url": "https://www.nowcoder.com/jobs/detail/1"},
            headers=local_headers,
        )
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "ROLE_PARSE_RATE_LIMITED"
    assert response.headers["Retry-After"] == "17"
    expected_key = hashed_key("cr:roles:parse-rate", f"{UUID(int=1)}:{UUID(int=2)}")
    assert limits == [(expected_key, 3, 90)]
    assert calls == []


def test_role_url_parse_fails_closed_without_redis(monkeypatch, local_headers):
    calls = []
    monkeypatch.setattr(main, "parse_role_url", lambda url: calls.append(url))
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            "/v1/roles/parse",
            json={"url": "https://www.nowcoder.com/jobs/detail/1"},
            headers=local_headers,
        )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ROLE_PARSE_RATE_LIMIT_UNAVAILABLE"
    assert calls == []


@pytest.mark.integration
def test_role_url_parse_rate_limit_uses_shared_redis_window(
    db, monkeypatch, local_headers, authenticate_as
):
    import redis as redis_sync
    from cr_api.rate_limit import hashed_key
    from test_roles import new_identity

    redis_url = os.getenv("AUTH_TEST_REDIS_URL")
    if not redis_url:
        pytest.skip("AUTH_TEST_REDIS_URL must point to an isolated Redis instance")
    monkeypatch.setattr(main, "parse_role_url", lambda url: {"title": "t"})
    limited, other_identity = new_identity(db), new_identity(db)
    keys = [
        hashed_key(
            "cr:roles:parse-rate",
            f"{identity.workspace_id}:{identity.actor_id}",
        )
        for identity in (limited, other_identity)
    ]
    body = {"url": "https://www.nowcoder.com/jobs/detail/1"}

    settings = research_settings(redis_url=redis_url, role_parse_rate_limit=2)

    with redis_sync.Redis.from_url(redis_url) as cleanup:
        cleanup.delete(*keys)
        try:
            headers = {**local_headers, **authenticate_as(limited)}
            with TestClient(create_app(settings)) as client:
                statuses = [
                    client.post("/v1/roles/parse", json=body, headers=headers) for _ in range(3)
                ]
            authenticate_as(other_identity)
            with TestClient(create_app(settings)) as client:
                other = client.post("/v1/roles/parse", json=body, headers=headers)
            assert [response.status_code for response in statuses] == [200, 200, 429]
            assert 1 <= int(statuses[2].headers["Retry-After"]) <= 60
            assert other.status_code == 200
        finally:
            cleanup.delete(*keys)


def test_role_url_parse_requires_controlled_identity_before_fetching(monkeypatch):
    from cr_api import main

    calls = []
    monkeypatch.setattr(main, "parse_role_url", lambda url: calls.append(url))
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            "/v1/roles/parse",
            json={"url": "https://www.nowcoder.com/jobs/detail/1"},
            headers={"Origin": "http://127.0.0.1:3000"},
        )
    assert response.status_code == 401
    assert calls == []


@pytest.mark.parametrize(
    "code,status",
    [
        ("job_details_not_found", 422),
        ("robots_disallowed", 422),
        ("robots_unavailable", 502),
        ("unsafe_address", 422),
        ("job_unavailable", 422),
        ("source_timeout", 502),
        ("redirect_denied", 502),
        ("multiple_jobs_found", 422),
    ],
)
def test_role_url_errors_are_explainable_and_do_not_echo_input(
    monkeypatch, local_headers, code, status, open_role_parse_limit
):
    from cr_api import main
    from cr_core.role_import import RoleImportError

    def fail(_url):
        raise RoleImportError(code)

    monkeypatch.setattr(main, "parse_role_url", fail)
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            "/v1/roles/parse",
            json={"url": "https://www.nowcoder.com/jobs/detail/1?private=synthetic"},
            headers=local_headers,
        )
    assert response.status_code == status
    assert response.json()["error"]["code"] == code.upper()
    assert "synthetic" not in response.text


@pytest.mark.parametrize(
    "code,status",
    [
        ("plan_not_found", 404),
        ("task_id_conflict", 409),
        ("plan_not_confirmed", 409),
        ("plan_not_editable", 409),
        ("plan_version_conflict", 409),
        ("plan_revision_limit", 409),
    ],
)
def test_profile_plan_errors_are_explainable_and_do_not_echo_input(
    monkeypatch, local_headers, code, status
):
    from cr_api import main

    monkeypatch.setattr(
        main, "decide_research_plan", lambda *args: (_ for _ in ()).throw(ResearchTaskError(code))
    )
    with TestClient(create_app(research_settings())) as client:
        result = client.post(
            f"/v1/research-tasks/{uuid4()}/plan/decision",
            json={"revision": 1, "digest": "a" * 64, "decision": "confirmed"},
            headers=local_headers,
        )
    assert result.status_code == status and result.json()["error"]["code"] == code.upper()
    assert "synthetic" not in result.text


def test_profile_plan_validation_and_all_write_guards(monkeypatch, local_headers):
    from cr_api import main
    from cr_core.research.planning import ProfileInput, generate_plan
    from test_research_planning import profile_input

    for name in ("create_plan", "revise_research_plan", "decide_research_plan"):
        monkeypatch.setattr(main, name, lambda *args: pytest.fail("unauthorized service call"))
    task = str(uuid4())
    bodies = [
        ("/v1/research-plans", {"task_id": task, "input": profile_input()}),
        (
            f"/v1/research-tasks/{task}/plan",
            {
                "revision": 1,
                "content": generate_plan(ProfileInput.model_validate(profile_input())).model_dump(
                    mode="json"
                ),
            },
        ),
        (
            f"/v1/research-tasks/{task}/plan/decision",
            {"revision": 1, "digest": "a" * 64, "decision": "confirmed"},
        ),
    ]
    with TestClient(create_app(research_settings())) as client:
        for path, body in bodies:
            rejected = client.post(
                path,
                json=body,
                headers={**local_headers, "Origin": "http://other.invalid"},
            )
            assert rejected.status_code == 403
        for bad in (
            {},
            {"task_id": task, "input": {**profile_input(), "profile": []}},
            {
                "task_id": task,
                "input": {**profile_input(), "job": {"title": "x", "text": "x" * 12001}},
            },
            {
                "task_id": task,
                "input": {**profile_input(), "source_urls": ["http://localhost/private"]},
            },
        ):
            result = client.post("/v1/research-plans", json=bad, headers=local_headers)
            assert result.status_code == 422 and result.json()["error"]["code"] == "INVALID_REQUEST"
            assert "x" * 100 not in result.text
        detail = result.json()["error"]["message"]
        assert json.loads(detail) == [{"field": "body.input.source_urls", "type": "value_error"}], (
            detail
        )
        rejected = client.post(
            "/v1/research-plans",
            json={"task_id": task, "input": profile_input()},
            headers={**local_headers, "Origin": "http://evil.invalid"},
        )
        assert rejected.status_code == 403
        assert rejected.json()["error"] == {
            "code": "ORIGIN_REJECTED",
            "message": "Request origin rejected",
        }
        assert (
            client.post(
                bodies[-1][0],
                json={"revision": True, "digest": "bad", "decision": "confirmed"},
                headers=local_headers,
            ).status_code
            == 422
        )


def test_profile_plan_inactive_membership_is_403(monkeypatch, local_headers):
    from cr_api import main

    monkeypatch.setattr(
        main,
        "get_research_plan",
        lambda *args: (_ for _ in ()).throw(PermissionError("private text must not echo")),
    )
    with TestClient(create_app(research_settings())) as client:
        result = client.get(f"/v1/research-tasks/{uuid4()}/plan", headers=local_headers)
    assert result.status_code == 403 and result.json()["error"]["code"] == "ACCESS_DENIED"
    assert "private text" not in result.text


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        database_url="postgresql://synthetic:synthetic@127.0.0.1:1/cr_test",
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )


def research_settings(**overrides):
    values = {
        "_env_file": None,
        "database_url": "postgresql://synthetic:synthetic@127.0.0.1:1/cr_test",
        "redis_url": "redis://127.0.0.1:1",
        "minio_endpoint": "http://127.0.0.1:1",
        "minio_access_key": "synthetic",
        "minio_secret_key": "synthetic",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def local_headers():
    return {
        "Origin": "http://127.0.0.1:3000",
        "Sec-Fetch-Site": "same-site",
        "Host": "127.0.0.1:8000",
        "Cookie": "cr-session=" + "t" * 43,
    }


def test_missing_settings_fail_without_echoing_secrets(monkeypatch):
    for key in (
        "database_url",
        "redis_url",
        "minio_endpoint",
        "minio_access_key",
        "minio_secret_key",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None)
    assert "Field required" in str(exc.value)
    assert "input_value" not in str(exc.value)


def test_health_and_database_failure_contract(settings, caplog, monkeypatch):

    monkeypatch.setattr(
        operations_routes, "database_health", lambda _: (_ for _ in ()).throw(RuntimeError())
    )
    request_id = str(uuid4())
    with TestClient(create_app(settings)) as client:
        live = client.get("/health/live", headers={"X-Request-ID": request_id})
        assert live.status_code == 200
        assert live.headers["x-request-id"] == request_id
        failed = client.get("/health/ready", headers={"X-Request-ID": "unsafe-input"})
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "DATABASE_NOT_READY"
        assert str(UUID(failed.json()["request_id"])) == failed.headers["x-request-id"]
        assert "synthetic" not in failed.text
        assert "synthetic" not in caplog.text
        missing = client.get("/missing")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "HTTP_ERROR"
        schema = client.get("/openapi.json").json()
        assert "503" in schema["paths"]["/health/ready"]["get"]["responses"]


def test_readiness_rejects_unprepared_recovery_keys(settings, monkeypatch):
    from cr_api import operations_routes
    from cr_api.recovery_keys import LocalRecoveryKeys

    monkeypatch.setattr(operations_routes, "database_health", lambda _: {"ok": True})
    monkeypatch.setattr(
        LocalRecoveryKeys,
        "ensure_ready",
        lambda self: (_ for _ in ()).throw(RuntimeError("synthetic key outage")),
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "RECOVERY_KEY_NOT_READY"


def test_research_routes_require_authenticated_identity(settings):
    with TestClient(create_app(settings)) as client:
        response = client.get(f"/v1/research-tasks/{uuid4()}", headers={"Host": "127.0.0.1:8000"})
        assert response.status_code == 401
        assert client.get("/health/live").status_code == 200


def test_research_api_rejects_untrusted_or_missing_origin(monkeypatch, local_headers):

    monkeypatch.setattr(
        research_routes, "create_task", lambda *args, **kwargs: pytest.fail("unexpected call")
    )
    payload = {"task_id": str(uuid4()), "goal": "研究主题", "source_urls": [TEST_SOURCE_URL]}
    with TestClient(create_app(research_settings())) as client:
        rejected_origin = client.post(
            "/v1/research-tasks",
            json=payload,
            headers={**local_headers, "Origin": "https://attacker.invalid"},
        )
    assert rejected_origin.status_code == 403
    with TestClient(create_app(research_settings())) as client:
        missing_origin = client.post(
            "/v1/research-tasks",
            json=payload,
            headers={"Host": "127.0.0.1:8000", "Sec-Fetch-Site": "cross-site"},
        )
    assert missing_origin.status_code == 403


def test_research_api_uses_only_server_identity_and_replays_idempotently(
    monkeypatch, local_headers
):

    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    calls = []
    task_id = uuid4()
    stored = {}

    def create(*args, **kwargs):
        calls.append((args, kwargs))
        identity_arg, goal = args[1], args[2]
        payload = (goal, kwargs["budget"], kwargs["input_snapshot"])
        if task_id in stored:
            old_payload, old_handle = stored[task_id]
            if old_payload != payload:
                raise ResearchTaskError("task_id_conflict")
            return old_handle
        handle = TaskHandle(task_id, uuid4(), 1)
        stored[task_id] = (payload, handle)
        assert identity_arg == identity
        return handle

    monkeypatch.setattr(research_routes, "create_task", create)
    body = {
        "task_id": str(task_id),
        "goal": "研究主题",
        "source_urls": [TEST_SOURCE_URL],
        "budget": {"max_results": 4},
    }
    with TestClient(create_app(research_settings())) as client:
        first = client.post("/v1/research-tasks", json=body, headers=local_headers)
        replay = client.post("/v1/research-tasks", json=body, headers=local_headers)
        forged = client.post(
            "/v1/research-tasks",
            json=body,
            headers={
                **local_headers,
                "X-Workspace-ID": str(UUID(int=99)),
                "X-Actor-ID": str(UUID(int=98)),
            },
        )
        different_goal = client.post(
            "/v1/research-tasks",
            json={**body, "goal": "different"},
            headers=local_headers,
        )
        different_budget = client.post(
            "/v1/research-tasks",
            json={**body, "budget": {"max_results": 5}},
            headers=local_headers,
        )
        different_sources = client.post(
            "/v1/research-tasks",
            json={**body, "source_urls": [TEST_SOURCE_URL.replace("README.md", "CONTRIBUTING.md")]},
            headers=local_headers,
        )
        reordered_sources = client.post(
            "/v1/research-tasks",
            json={
                **body,
                "source_urls": [
                    TEST_SOURCE_URL.replace("README.md", "CONTRIBUTING.md"),
                    TEST_SOURCE_URL,
                ],
            },
            headers=local_headers,
        )
    assert first.status_code == replay.status_code == 201
    expected = stored[task_id][1]
    assert (
        first.json()
        == replay.json()
        == {
            "task_id": str(expected.task_id),
            "run_id": str(expected.run_id),
            "generation": 1,
        }
    )
    assert len(calls) == 7
    assert calls[0][0][1] == identity
    assert calls[0][1]["budget"] == {"max_rounds": 1, "max_results": 4, "timeout_seconds": 1200}
    assert forged.status_code == 201
    assert forged.json() == first.json()
    assert (
        different_goal.status_code
        == different_budget.status_code
        == different_sources.status_code
        == reordered_sources.status_code
        == 409
    )
    assert calls[0][1]["input_snapshot"] == {"goal": "研究主题", "source_urls": [TEST_SOURCE_URL]}


def test_research_api_maps_idempotency_conflict_to_409(monkeypatch, local_headers):
    monkeypatch.setattr(
        research_routes,
        "create_task",
        lambda *args, **kwargs: (_ for _ in ()).throw(ResearchTaskError("task_id_conflict")),
    )
    payload = {
        "task_id": str(uuid4()),
        "goal": "different payload",
        "source_urls": [TEST_SOURCE_URL],
    }
    with TestClient(create_app(research_settings())) as client:
        response = client.post("/v1/research-tasks", json=payload, headers=local_headers)
    assert response.status_code == 409
    assert response.json()["error"]["message"] == "Task id conflicts with an existing request"


def test_research_api_cors_is_exact_and_allows_cookie_credentials(local_headers):
    with TestClient(create_app(research_settings())) as client:
        allowed = client.options(
            "/v1/research-tasks",
            headers={
                **local_headers,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        rejected = client.options(
            "/v1/research-tasks",
            headers={
                **local_headers,
                "Origin": "https://attacker.invalid",
                "Access-Control-Request-Method": "POST",
            },
        )
        exposed = client.get("/v1/saved-resources?limit=0", headers=local_headers)
    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
    assert allowed.headers.get("access-control-allow-credentials") == "true"
    assert exposed.status_code == 422
    assert exposed.headers["access-control-expose-headers"] == "Content-Disposition, X-File-SHA256"
    assert "access-control-allow-origin" not in rejected.headers


@pytest.mark.integration
def test_saved_file_api_previews_validates_and_downloads_private_attachment(
    db, local_headers, authenticate_as
):
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    path = f"/v1/saved-resources/{uuid4()}"
    content = b"# Interview notes\nReview the project timeline.\n"
    payload = {
        "file_format": "md",
        "file_name": "notes.md",
        "content_base64": base64.b64encode(content).decode(),
    }
    headers = {**local_headers, **authenticate_as(db.a.context)}
    with TestClient(create_app(settings)) as client:
        preview = client.post(path + "/file-preview", json=payload, headers=headers)
        assert preview.status_code == 200
        assert "Review the project timeline" in preview.json()["preview_text"]
        digest = hashlib.sha256(content).hexdigest()
        assert preview.json()["file_sha256"] == digest
        assert client.get(path, headers=headers).status_code == 404
        save = {
            **payload,
            "title": "Study notes",
            "expected_revision": 0,
            "expected_sha256": digest,
        }
        stale = client.put(
            path + "/file", json={**save, "expected_sha256": "0" * 64}, headers=headers
        )
        assert stale.status_code == 409
        assert client.put(path + "/file", json=save, headers=headers).status_code == 200
        downloaded = client.get(path + "/file", headers=headers)
        assert downloaded.content == content
        assert downloaded.headers["x-file-sha256"] == digest
        assert downloaded.headers["x-content-type-options"] == "nosniff"
        assert "attachment" in downloaded.headers["content-disposition"]
        assert client.delete(path + "?revision=1", headers=headers).status_code == 409
        assert client.delete(path + "/file?revision=1", headers=headers).status_code == 204
        assert client.get(path + "/file", headers=headers).status_code == 404
        assert client.get(path, headers=headers).json()["file_available"] is False


@pytest.mark.parametrize(
    "body",
    [
        {"task_id": str(uuid4()), "goal": "   "},
        {"task_id": str(uuid4()), "goal": "x" * 4001},
        {"task_id": str(uuid4()), "goal": "ok", "budget": {"max_rounds": 2}},
        {"task_id": str(uuid4()), "goal": "ok", "budget": {"max_results": 11}},
        {"task_id": str(uuid4()), "goal": "ok", "budget": {"timeout_seconds": 1201}},
        {"task_id": str(uuid4()), "goal": "ok", "source_urls": []},
        {"task_id": str(uuid4()), "goal": "ok", "source_urls": [TEST_SOURCE_URL] * 4},
        {"task_id": str(uuid4()), "goal": "ok", "source_urls": ["http://127.0.0.1/private"]},
        {"task_id": str(uuid4()), "goal": "ok", "source_urls": ["https://example.com/file.md"]},
        {"task_id": str(uuid4()), "goal": "ok", "source_urls": [TEST_SOURCE_URL, TEST_SOURCE_URL]},
        {"task_id": str(uuid4()), "goal": "ok", "source_urls": ["x" * 2049]},
    ],
)
def test_research_api_validates_goal_and_budget(monkeypatch, local_headers, body):

    monkeypatch.setattr(
        research_routes, "create_task", lambda *args, **kwargs: pytest.fail("unexpected call")
    )
    with TestClient(create_app(research_settings())) as client:
        response = client.post("/v1/research-tasks", json=body, headers=local_headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_REQUEST"


def test_reconciling_status_is_read_only_and_exposes_no_recovery_action(monkeypatch, local_headers):

    calls = []

    def status(*args):
        calls.append(args)
        return {
            "id": str(args[2]),
            "goal": "goal",
            "status": "reconciling",
            "current_run_id": str(uuid4()),
            "version": 4,
            "cancel_requested": False,
            "pause_requested": False,
            "generation": 1,
            "run_status": "reconciling",
            "error_code": "model_result_unknown",
        }

    monkeypatch.setattr(research_routes, "get_task", status)
    task_id = uuid4()
    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"/v1/research-tasks/{task_id}", headers=local_headers)
        methods = client.get("/openapi.json").json()["paths"]["/v1/research-tasks/{task_id}"]
    assert response.status_code == 200
    assert response.json()["status"] == response.json()["run_status"] == "reconciling"
    assert response.json()["error_code"] == "model_result_unknown"
    # Only a read: the projection never mutates or resumes the run.
    assert len(calls) == 1 and calls[0][2] == task_id
    assert set(methods) == {"get"}


def test_research_api_maps_task_and_report_not_found(monkeypatch, local_headers):
    monkeypatch.setattr(
        research_routes,
        "get_task",
        lambda *args: (_ for _ in ()).throw(ResearchTaskError("task_not_found")),
    )
    monkeypatch.setattr(
        research_routes,
        "load_task_report",
        lambda *args: (_ for _ in ()).throw(ReportError("report_not_found")),
    )
    task_id = uuid4()
    with TestClient(create_app(research_settings())) as client:
        task = client.get(f"/v1/research-tasks/{task_id}", headers=local_headers)
        report = client.get(f"/v1/research-tasks/{task_id}/report", headers=local_headers)
    assert task.status_code == report.status_code == 404
    assert task.json()["error"]["message"] == "Research task not found"
    assert report.json()["error"]["message"] == "Research report not found"


def test_research_api_reads_report_through_task_dispatch(monkeypatch, local_headers):

    task_id = uuid4()
    calls = []

    def read_report(*args):
        calls.append(args)
        return {"task_id": str(task_id), "schema_version": "research-report-v1"}

    monkeypatch.setattr(research_routes, "load_task_report", read_report)
    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"/v1/research-tasks/{task_id}/report", headers=local_headers)

    assert response.status_code == 200
    assert response.json()["task_id"] == str(task_id)
    assert len(calls) == 1 and calls[0][2] == task_id


def test_research_api_preserves_v2_publication_report_contract(monkeypatch, local_headers):

    task_id = uuid4()
    run_id = uuid4()
    report_id = uuid4()
    operation_id = uuid4()
    claim_id = uuid4()
    chunk_id = uuid4()
    result = {
        "id": str(report_id),
        "task_id": str(task_id),
        "run_id": str(run_id),
        "operation_id": str(operation_id),
        "result_sha256": "a" * 64,
        "readback_sha256": "b" * 64,
        "revision": 1,
        "schema_version": "research-report-v1",
        "body_json": {
            "schema_version": "research-report-v1",
            "adapter": "deterministic-copy-v1",
            "goal": "Synthetic API contract",
            "claims": [
                {
                    "id": str(claim_id),
                    "type": "fact",
                    "review_status": "verified",
                    "text": "Synthetic verified text",
                    "citation_ids": [str(chunk_id)],
                }
            ],
            "unknowns": [],
        },
        "claims": [],
        "citations": [
            {
                "claim_id": str(claim_id),
                "ordinal": 0,
                "source_id": str(uuid4()),
                "source_version_id": str(uuid4()),
                "chunk_id": str(chunk_id),
                "quote": "Synthetic verified text",
                "locator_json": {"line_start": 2, "line_end": 2},
            }
        ],
    }
    monkeypatch.setattr(research_routes, "load_task_report", lambda *_args: result)

    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"/v1/research-tasks/{task_id}/report", headers=local_headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload == result
    assert payload["operation_id"] == str(operation_id)
    assert payload["result_sha256"] == "a" * 64
    assert payload["readback_sha256"] == "b" * 64
    assert payload["body_json"]["claims"][0]["citation_ids"]
    assert payload["citations"][0]["locator_json"] == {"line_start": 2, "line_end": 2}


@pytest.mark.parametrize(
    ("task_model", "run_model", "graph_version", "input_schema", "expected_path"),
    [
        (False, False, "research-v1", "legacy", "v1"),
        (False, True, "research-v1", "legacy", "v2"),
        (False, False, "research-model-v2", "legacy", "v2"),
        (False, False, "research-v1", "profile-plan-v2", "v2"),
    ],
)
def test_load_task_report_dispatches_by_current_run_markers(
    monkeypatch, task_model, run_model, graph_version, input_schema, expected_path
):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from cr_core.research import report

    run_id, task_id = uuid4(), uuid4()
    row = {
        "current_run_id": run_id,
        "task_model": task_model,
        "run_model": run_model,
        "graph_version": graph_version,
        "input_schema": input_schema,
    }

    class Result:
        def __init__(self, value):
            self.value = value

        def mappings(self):
            return self

        def one_or_none(self):
            return self.value or None

        def all(self):
            return []

    class Session:
        def execute(self, statement, *_args, **_kwargs):
            # The dispatch query returns the run markers; the task-context
            # reads that follow return nothing so only dispatch is asserted.
            sql = str(statement)
            return Result(row if "t.current_run_id,t.model_ledger_required" in sql else [])

        def scalar(self, *_args, **_kwargs):
            return None

    @contextmanager
    def fake_workspace_session(*_args, **_kwargs):
        yield Session()

    calls = []
    monkeypatch.setattr(report, "workspace_session", fake_workspace_session)
    monkeypatch.setattr(
        report, "load_report", lambda *args: calls.append(("v1", args)) or {"kind": "v1"}
    )
    monkeypatch.setattr(
        report,
        "load_published_report",
        lambda *args: calls.append(("v2", args)) or {"kind": "v2"},
    )

    result = report.load_task_report(
        object(), SimpleNamespace(workspace_id=uuid4(), actor_id=uuid4()), task_id
    )

    assert result["kind"] == expected_path
    assert result["task"] is None and result["revisions"] == []
    assert len(calls) == 1 and calls[0][0] == expected_path
    assert calls[0][1][2] == (task_id if expected_path == "v1" else run_id)


def test_load_task_report_returns_not_found_when_model_run_is_missing(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from cr_core.research import report

    class Result:
        def mappings(self):
            return self

        def one_or_none(self):
            return {
                "current_run_id": None,
                "task_model": True,
                "run_model": False,
                "graph_version": None,
                "input_schema": None,
            }

    class Session:
        def execute(self, *_args, **_kwargs):
            return Result()

    @contextmanager
    def fake_workspace_session(*_args, **_kwargs):
        yield Session()

    monkeypatch.setattr(report, "workspace_session", fake_workspace_session)

    with pytest.raises(ReportError, match="report_not_found"):
        report.load_task_report(
            object(), SimpleNamespace(workspace_id=uuid4(), actor_id=uuid4()), uuid4()
        )


def _plan_read_counts(db):
    """Count rows a read-only plan API request must never change."""
    tables = (
        "research_tasks",
        "research_runs",
        "research_task_events",
        "research_outbox_events",
        "model_run_consents",
        "model_run_budgets",
        "tool_operations",
        "tool_attempts",
        "usage_ledger",
    )
    with db.owner.connect() as conn:
        return {
            table: conn.scalar(
                text(f"SELECT count(*) FROM {table} WHERE workspace_id=:workspace"),
                {"workspace": db.a.w},
            )
            for table in tables
        }


@pytest.mark.integration
def test_model_plan_read_api_is_owner_bound_and_read_only(db, local_headers, authenticate_as):
    from cr_core.research.model_plans import create_model_plan, get_model_plan
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan
    from test_model_plan_consent import add_account, quota
    from test_model_planning import synthetic_config
    from test_research_planning import profile_input

    request = ProfileInput.model_validate(profile_input())
    request.goal = "Sensitive v2 plan goal for owner only"
    request.job.text = "Sensitive synthetic v2 job description"
    account_id = add_account(db)
    task_id = uuid4()
    draft = create_model_plan(
        db.app,
        db.a.context,
        task_id,
        request,
        account_id,
        synthetic_config(),
        quota(),
    )

    v1_task_id = uuid4()
    v1_request = ProfileInput.model_validate(profile_input())
    v1_request.goal = "Sensitive v1 plan goal for owner only"
    create_plan(db.app, db.a.context, v1_task_id, v1_request)

    with db.owner.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO memberships(id,workspace_id,user_id,role)
                VALUES (:id,:workspace,:user,'member')
                ON CONFLICT (workspace_id,user_id) DO UPDATE
                  SET status='active',version=memberships.version+1
                """
            ),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )

    direct = get_model_plan(db.app, db.a.context, task_id)
    assert direct["digest"] == draft["digest"]
    assert direct["revision"] == direct["generation"] == 1
    assert direct["plan_status"] == "pending_confirmation"
    assert direct["snapshot"]["schema_version"] == "profile-plan-v2"
    assert direct["snapshot"]["request"]["goal"] == request.goal
    assert direct["snapshot"]["request"]["job"]["text"] == request.job.text
    consent = direct["snapshot"]["plan"]["model_consent"]
    assert consent["data_categories"] == [
        "profile_facts",
        "job_description",
        "research_questions",
        "sealed_source_evidence",
    ]
    assert consent["processing"]["provider"] == "deepseek"
    assert consent["authorization"]["account_id"] == str(account_id)
    assert consent["limits"]["request_limit"] == 1
    assert consent["quota"] == quota().model_dump(mode="json")
    assert direct["history"]
    assert direct["history"][-1]["payload"]["plan_digest"] == draft["digest"]

    database_url = db.app.url.render_as_string(hide_password=False)
    owner_settings = research_settings(
        database_url=database_url,
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    before = _plan_read_counts(db)
    denied = []
    headers = {**local_headers, **authenticate_as(db.a.context)}

    with TestClient(create_app(owner_settings)) as client:
        response = client.get(f"/v1/research-tasks/{task_id}/model-plan", headers=headers)
        assert response.status_code == 200, response.text
        api_plan = response.json()
        assert api_plan == jsonable_encoder(direct)
        assert api_plan["task_id"] == str(task_id)
        assert api_plan["run_id"] == draft["run_id"]
        assert api_plan["digest"] == draft["digest"]
        assert api_plan["snapshot"] == direct["snapshot"]
        assert api_plan["history"] == jsonable_encoder(direct["history"])

        serialized = json.dumps(api_plan, ensure_ascii=False).lower()
        for forbidden in ("api_key", "password", "minio_secret_key", "bearer_token"):
            assert forbidden not in serialized

        v1 = client.get(f"/v1/research-tasks/{v1_task_id}/model-plan", headers=headers)
        missing = client.get(f"/v1/research-tasks/{uuid4()}/model-plan", headers=headers)
        denied.extend((v1, missing))

    same_workspace_settings = research_settings(
        database_url=database_url,
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.b.u),
    )
    authenticate_as(db.b.context)
    with TestClient(create_app(same_workspace_settings)) as client:
        non_owner = client.get(f"/v1/research-tasks/{task_id}/model-plan", headers=headers)
        denied.append(non_owner)

    other_workspace_settings = research_settings(
        database_url=database_url,
        research_workspace_id=str(db.b.w),
        research_actor_id=str(db.b.u),
    )
    with TestClient(create_app(other_workspace_settings)) as client:
        other_workspace = client.get(f"/v1/research-tasks/{task_id}/model-plan", headers=headers)
        denied.append(other_workspace)

    signatures = {
        (
            item.status_code,
            item.json()["error"]["code"],
            item.json()["error"]["message"],
        )
        for item in (v1, missing, non_owner, other_workspace)
    }
    assert signatures == {(404, "PLAN_NOT_FOUND", "Research plan not found")}
    for item in (v1, missing, non_owner, other_workspace):
        assert str(task_id) not in item.text
        assert request.goal not in item.text
        assert request.job.text not in item.text
    assert _plan_read_counts(db) == before


@pytest.mark.integration
def test_shared_plan_read_route_dispatches_v1_and_v2_by_stored_schema(
    db, local_headers, authenticate_as
):
    from cr_core.research.model_plans import create_model_plan, get_model_plan
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan, get_plan
    from test_model_plan_consent import add_account, quota
    from test_model_planning import synthetic_config
    from test_research_planning import profile_input

    v1_task_id = uuid4()
    v1_request = ProfileInput.model_validate(profile_input())
    v1_request.goal = "Synthetic v1 dispatch goal"
    v1_draft = create_plan(db.app, db.a.context, v1_task_id, v1_request)

    v2_task_id = uuid4()
    v2_request = ProfileInput.model_validate(profile_input())
    v2_request.goal = "Synthetic v2 dispatch goal"
    account_id = add_account(db)
    v2_draft = create_model_plan(
        db.app,
        db.a.context,
        v2_task_id,
        v2_request,
        account_id,
        synthetic_config(),
        quota(),
    )

    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    before = _plan_read_counts(db)
    headers = {**local_headers, **authenticate_as(db.a.context)}
    with TestClient(create_app(settings)) as client:
        v1 = client.get(f"/v1/research-tasks/{v1_task_id}/plan", headers=headers)
        assert v1.status_code == 200, v1.text
        assert v1.json() == jsonable_encoder(get_plan(db.app, db.a.context, v1_task_id))
        assert v1.json()["snapshot"]["schema_version"] == "profile-plan-v1"
        assert v1.json()["digest"] == v1_draft["digest"]

        v2 = client.get(f"/v1/research-tasks/{v2_task_id}/plan", headers=headers)
        assert v2.status_code == 200, v2.text
        assert v2.json() == jsonable_encoder(get_model_plan(db.app, db.a.context, v2_task_id))
        assert v2.json()["snapshot"]["schema_version"] == "profile-plan-v2"
        assert v2.json()["snapshot"]["plan"]["model_consent"]
        assert v2.json()["digest"] == v2_draft["digest"]

        model_route = client.get(f"/v1/research-tasks/{v2_task_id}/model-plan", headers=headers)
        assert model_route.status_code == 200
        assert model_route.json() == v2.json()

        missing = client.get(f"/v1/research-tasks/{uuid4()}/plan", headers=headers)
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "PLAN_NOT_FOUND"

    with db.owner.begin() as conn:
        conn.execute(
            text("""
            UPDATE research_runs
            SET input_snapshot=jsonb_set(input_snapshot,'{schema_version}','"profile-plan-v9"')
            WHERE workspace_id=:workspace AND task_id=:task
            """),
            {"workspace": db.a.w, "task": v1_task_id},
        )
    with TestClient(create_app(settings)) as client:
        unknown = client.get(f"/v1/research-tasks/{v1_task_id}/plan", headers=headers)
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "PLAN_NOT_FOUND"
        assert "profile-plan-v9" not in unknown.text
    assert _plan_read_counts(db) == before


@pytest.mark.integration
def test_shared_plan_write_route_dispatches_v2_and_confirms_after_follow_up(
    db, artifact, local_headers, tmp_path, authenticate_as, monkeypatch
):
    from cr_core.research.model_plans import create_model_plan, get_model_plan
    from cr_core.research.planning import PreparationBinding, ProfileInput
    from test_model_plan_consent import add_account, quota
    from test_preparation_execution import convert, preparation, source
    from test_preparation_model_conversion import config as v3_config
    from test_preparation_model_policy import active_config, policy_file

    task_id = uuid4()
    # A v3 preparation plan carries the reviewed binding the snapshot requires; the
    # batch v5 config would demand a follow-up batch the draft does not have yet.
    identity, original = preparation(db, identity=db.a.context)
    source(db, identity, artifact)
    reviewed = convert(db, identity, original)["snapshot"]
    request = ProfileInput.model_validate(reviewed["request"])
    binding = PreparationBinding.model_validate(reviewed["preparation"])
    # The policy loader and consent assembly both reject the retired deepseek route,
    # so the account, the plan config and the policy must share one SiliconFlow config.
    model_config = active_config(v3_config)
    account_id = add_account(db, provider=model_config.provider, model=model_config.model)
    create_model_plan(
        db.app,
        db.a.context,
        task_id,
        request,
        account_id,
        model_config,
        quota(),
        preparation=binding,
    )
    path, policy = policy_file(tmp_path, lambda: model_config)
    policy["account_id"] = str(account_id)
    path.write_text(json.dumps(policy), encoding="utf-8")
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
        preparation_model_policy_file=str(path),
    )
    plan_path = f"/v1/research-tasks/{task_id}/plan"
    interaction_path = f"/v1/research-tasks/{task_id}/interaction"
    headers = {**local_headers, **authenticate_as(db.a.context)}

    def answer(client, view):
        return {
            "run_id": view["run_id"],
            "expected_version": view["task_version"],
            "expected_revision": view["interaction"]["revision"],
            "batch_no": view["interaction"]["batch_no"],
            "questions_digest": view["interaction"]["questions_digest"],
            "answers": [
                {"question_id": q["id"], "status": "has_experience", "detail": "synthetic"}
                for q in view["interaction"]["questions"]
            ],
        }

    with TestClient(create_app(settings)) as client:
        current = client.get(plan_path, headers=headers).json()
        assert current["snapshot"]["schema_version"] == "profile-plan-v2"
        original = current["snapshot"]["plan"]["content"]
        first = original["research_questions"][0]
        # PlanContent forbids extra keys, so the edit must land on an existing field.
        edited_first = f"{first[:470].rstrip()} [synthetic edit]"
        content = {
            **original,
            "research_questions": [edited_first, *original["research_questions"][1:]],
        }
        edited = client.post(plan_path, json={"revision": 1, "content": content}, headers=headers)
        assert edited.status_code == 200, edited.text
        assert edited.json()["revision"] == 2
        # Write routes return the plan view; only the read route appends task history.
        stored = jsonable_encoder(get_model_plan(db.app, db.a.context, task_id))
        assert edited.json() == {key: value for key, value in stored.items() if key != "history"}
        assert [item["event_type"] for item in stored["history"]] == [
            "plan_pending_confirmation",
            "plan_pending_confirmation",
        ]

        for _ in range(3):
            view = client.get(interaction_path, headers=headers).json()
            if view["interaction"] is None or view["interaction"]["submitted_at"] is not None:
                break
            body = answer(client, view)
            drafted = client.put(f"{interaction_path}/draft", json=body, headers=headers)
            assert drafted.status_code == 200, drafted.text
            submitted = client.post(
                f"{interaction_path}/submit",
                json={**body, "request_id": uuid4()},
                headers=headers,
            )
            assert submitted.status_code == 200, submitted.text

        latest = client.get(plan_path, headers=headers).json()
        confirmed = client.post(
            f"{plan_path}/decision",
            json={
                "revision": latest["revision"],
                "digest": latest["digest"],
                "decision": "confirmed",
            },
            headers=headers,
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["plan_status"] == "confirmed"
        # The decision route returns the full read view, history included.
        stored = jsonable_encoder(get_model_plan(db.app, db.a.context, task_id))
        assert confirmed.json() == stored
        assert stored["history"][-1]["event_type"] == "plan_confirmed"

import os
from uuid import UUID, uuid4

import pytest
from cr_api import learning_routes, main
from cr_core.learning_discovery import LearningDiscoveryError
from cr_core.preparation import PreparationError
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity


def context():
    return {
        "role": {"revision": 3},
        "profile": {"revision": 2},
        "comparison": {
            "requirements": [
                {"status": "not_mentioned", "text": "FastAPI and Redis, private client name"},
            ]
        },
    }


def test_reviewed_snapshot_routes_bind_topic_to_owned_role(monkeypatch, local_headers):
    from cr_core import learning_publication

    role, version = uuid4(), uuid4()
    writes = []
    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: context())
    monkeypatch.setattr(learning_publication, "reviewed_snapshot_status", lambda *_: None)
    monkeypatch.setattr(
        learning_publication, "publish_learning_document", lambda *args: writes.append(args)
    )
    with TestClient(main.create_app(research_settings())) as client:
        path = f"/v1/learning-resources/context/{role}/snapshot"
        assert client.get(path + "?topic=FastAPI", headers=local_headers).json() is None
        assert client.post(path + "?topic=React", headers=local_headers).status_code == 422
        assert client.post(path + "?topic=FastAPI", headers=local_headers).status_code == 422
        assert (
            client.post(
                path + "?topic=FastAPI", headers={**local_headers, "Origin": "https://evil.invalid"}
            ).status_code
            == 403
        )
        assert writes == []
        react = context()
        react["comparison"]["requirements"][0]["text"] = "React components"
        monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: react)
        status = {
            "url": "https://github.com/react/react/blob/" + "a" * 40 + "/README.md",
            "source_version_id": None,
        }
        monkeypatch.setattr(learning_publication, "reviewed_snapshot_status", lambda *_: status)

        def publish(engine, identity, objects, topic):
            writes.append((identity.actor_id, topic))
            status["source_version_id"] = version

        monkeypatch.setattr(learning_publication, "publish_learning_document", publish)
        response = client.post(path + "?topic=React", headers=local_headers)
        assert response.status_code == 200
        assert response.json()["source_version_id"] == str(version)
        assert client.post(path + "?topic=React", headers=local_headers).json() == response.json()
    assert writes == [(UUID(int=2), "React")]


def test_discovery_guards_context_and_provider_quota(
    learning_cooldowns, monkeypatch, local_headers
):
    calls = []
    reads = []
    role = uuid4()

    def read(engine, identity, role_id):
        reads.append((identity, role_id))
        return context()

    def search(topic):
        calls.append(topic)
        return {"provider": "github-public-repositories", "topic": topic, "items": []}

    monkeypatch.setattr(learning_routes, "get_role_preparation_context", read)
    monkeypatch.setattr(learning_routes, "search_learning_repositories", search)
    monkeypatch.setattr(learning_routes, "latest_learning_results", lambda *args: {}, raising=False)
    monkeypatch.setattr(learning_routes, "save_learning_result", lambda *args: {}, raising=False)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.get(f"/v1/learning-resources/context/{role}", headers=local_headers)
        assert response.status_code == 200
        assert response.json()["topics"] == ["FastAPI", "Redis"]
        assert "private" not in response.text
        assert response.headers["cache-control"] == "private, no-store"
        path = "/v1/learning-resources/discover"
        payload = {"role_id": str(role)}
        missing_origin = client.post(path, json=payload)
        assert missing_origin.status_code == 403
        assert missing_origin.json()["error"]["code"] == "ORIGIN_REJECTED"
        assert (
            client.post(path, json=payload, headers={"Origin": "http://testserver"}).status_code
            == 401
        )
        assert (
            client.post(
                path,
                json=payload,
                headers={**local_headers, "Origin": "https://evil.invalid"},
            ).status_code
            == 403
        )
        assert calls == [] and len(reads) == 1
        for extra in ({"topic": "private resume text"}, {"owner_id": str(uuid4())}):
            assert (
                client.post(path, json={**payload, **extra}, headers=local_headers).status_code
                == 422
            )
        response = client.post(path, json=payload, headers=local_headers)
        assert response.status_code == 200 and calls == ["FastAPI"]
        assert response.json()["role_revision"] == 3 and response.json()["profile_revision"] == 2
        assert reads[-1][0].actor_id == UUID(int=2) and reads[-1][1] == role
        response = client.post(path, json=payload, headers=local_headers)
        assert response.status_code == 429 and response.headers["retry-after"] == "10"
        assert calls == ["FastAPI"]


def test_refresh_explains_missing_profile_or_role_context(monkeypatch, local_headers):
    monkeypatch.setattr(learning_routes, "refresh_context_status", lambda *_: "profile_missing")
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post("/v1/learning-resources/refresh", headers=local_headers)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "LEARNING_PROFILE_MISSING"


def test_learning_context_returns_saved_results_for_current_role_and_profile(
    monkeypatch, local_headers
):
    role = uuid4()
    recent = {
        "provider": "github-public-repositories",
        "role_id": str(role),
        "role_revision": 3,
        "profile_revision": 2,
        "topic": "FastAPI",
        "checked_at": "2026-11-25T10:00:00+00:00",
        "incomplete": False,
        "items": [],
    }
    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: context())
    monkeypatch.setattr(
        learning_routes,
        "latest_learning_results",
        lambda *_: {"FastAPI": recent},
        raising=False,
    )

    with TestClient(main.create_app(research_settings())) as client:
        response = client.get(f"/v1/learning-resources/context/{role}", headers=local_headers)

    assert response.status_code == 200
    assert response.json()["recent_results"] == [recent]


def test_manual_learning_search_persists_the_version_bound_result(
    learning_cooldowns, monkeypatch, local_headers
):
    role = uuid4()
    saved = []
    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: context())
    monkeypatch.setattr(
        learning_routes,
        "search_learning_repositories",
        lambda topic: {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": "2026-11-25T10:00:00+00:00",
            "incomplete": False,
            "items": [],
        },
    )

    def persist(engine, identity, result):
        saved.append((identity.actor_id, result.copy()))
        return {"saved_urls": [], "dismissed_urls": []}

    monkeypatch.setattr(learning_routes, "save_learning_result", persist, raising=False)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post(
            "/v1/learning-resources/discover",
            json={"role_id": str(role), "topic": "FastAPI"},
            headers=local_headers,
        )

    assert response.status_code == 200
    assert len(saved) == 1
    assert saved[0][0].int == 2
    assert saved[0][1]["role_revision"] == 3
    assert saved[0][1]["profile_revision"] == 2
    assert saved[0][1]["role_id"] == role


def test_manual_learning_search_returns_paginated_visible_results(
    learning_cooldowns, monkeypatch, local_headers
):
    role = uuid4()
    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: context())
    monkeypatch.setattr(
        learning_routes,
        "search_learning_repositories",
        lambda topic: {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": "2026-11-25T10:00:00+00:00",
            "incomplete": False,
            "items": [
                {
                    "title": f"example/repo-{index}",
                    "url": f"https://github.com/example/repo-{index}",
                    "description": "",
                    "language": None,
                    "updated_at": "2026-11-25T10:00:00Z",
                }
                for index in range(5)
            ],
        },
    )
    monkeypatch.setattr(learning_routes, "save_learning_result", lambda *args: {})
    monkeypatch.setattr(learning_routes, "dismissed_learning_urls", lambda *args: set())
    monkeypatch.setattr(
        learning_routes,
        "learning_bookmarks",
        lambda engine, identity, items: [{**item, "saved": False} for item in items],
    )

    with TestClient(main.create_app(research_settings())) as client:
        response = client.post(
            "/v1/learning-resources/discover",
            json={"role_id": str(role), "topic": "FastAPI", "page": 2, "page_size": 2},
            headers=local_headers,
        )
    assert response.status_code == 200, response.text
    data = response.json()
    assert [item["title"] for item in data["items"]] == [
        "example/repo-2",
        "example/repo-3",
    ]
    assert {key: data[key] for key in ("page", "page_size", "total", "total_pages")} == {
        "page": 2,
        "page_size": 2,
        "total": 5,
        "total_pages": 3,
    }


def test_automatic_learning_forwards_bounded_pagination(monkeypatch, local_headers):
    calls = []

    def read(_engine, _identity, *, page, page_size):
        calls.append((page, page_size))
        return {"status": "waiting", "result": None, "new_count": 0}

    monkeypatch.setattr(learning_routes, "read_refresh", read)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.get(
            "/v1/learning-resources/automatic?page=2&page_size=3",
            headers=local_headers,
        )
        invalid = client.get(
            "/v1/learning-resources/automatic?page=0&page_size=9",
            headers=local_headers,
        )
    assert response.status_code == 200
    assert calls == [(2, 3)]
    assert invalid.status_code == 422


@pytest.mark.parametrize("candidate_origin", ["recent", "automatic", "stale", "missing"])
def test_readme_preview_only_opens_current_candidates(
    learning_cooldowns, monkeypatch, local_headers, candidate_origin
):
    role = uuid4()
    repository = "example/fastapi-guide"
    result = {
        "role_id": str(role),
        "role_revision": 3,
        "profile_revision": 1 if candidate_origin == "stale" else 2,
        "topic": "FastAPI",
        "items": [{"title": repository}],
    }
    calls = []
    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: context())
    monkeypatch.setattr(
        learning_routes,
        "latest_learning_results",
        lambda *_: {"FastAPI": result} if candidate_origin == "recent" else {},
    )
    monkeypatch.setattr(
        learning_routes,
        "read_refresh",
        lambda *_: {"result": result if candidate_origin in {"automatic", "stale"} else None},
    )

    def preview(name):
        calls.append(name)
        return {
            "repository": name,
            "blob_sha": "a" * 40,
            "markdown": "# Guide",
            "source_url": f"https://github.com/{name}/blob/main/README.md",
        }

    monkeypatch.setattr(learning_routes, "read_learning_preview", preview)
    with TestClient(main.create_app(research_settings())) as client:
        path = "/v1/learning-resources/preview"
        data = {"role_id": str(role), "topic": "FastAPI", "repository": repository}
        assert (
            client.post(
                path,
                json=data,
                headers={
                    **local_headers,
                    "Origin": "https://untrusted.invalid",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(path, json={**data, "topic": "React"}, headers=local_headers).status_code
            == 422
        )
        assert calls == []
        response = client.post(path, json=data, headers=local_headers)
        if candidate_origin in {"recent", "automatic"}:
            assert response.status_code == 200
            assert response.json()["markdown"] == "# Guide"
            assert response.headers["cache-control"] == "private, no-store"
            assert client.post(path, json=data, headers=local_headers).status_code == 429
            assert calls == [repository]
        else:
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "LEARNING_CANDIDATE_MISSING"
            assert calls == []


@pytest.mark.parametrize(
    "code,status",
    [
        ("learning_search_rate_limited", 429),
        ("learning_search_invalid_response", 502),
        ("learning_search_unavailable", 503),
        ("learning_readme_too_large", 422),
    ],
)
def test_provider_failures_are_classified_and_safe(
    learning_cooldowns, monkeypatch, local_headers, code, status
):
    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *args: context())

    def fail(topic):
        raise LearningDiscoveryError(code)

    monkeypatch.setattr(learning_routes, "search_learning_repositories", fail)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post(
            "/v1/learning-resources/discover", json={"role_id": str(uuid4())}, headers=local_headers
        )
        assert response.status_code == status and response.json()["error"]["code"] == code.upper()
        assert response.headers["cache-control"] == "private, no-store"
        assert "private" not in response.text


def test_missing_context_never_calls_provider(monkeypatch, local_headers):
    monkeypatch.setattr(
        learning_routes, "search_learning_repositories", lambda _: pytest.fail("provider reached")
    )

    def missing(*args):
        raise PreparationError("profile_not_found")

    monkeypatch.setattr(learning_routes, "get_role_preparation_context", missing)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post(
            "/v1/learning-resources/discover", json={"role_id": str(uuid4())}, headers=local_headers
        )
        assert response.status_code == 409


@pytest.mark.integration
def test_refresh_learning_route_re_searches_and_persists(
    learning_cooldowns, db, monkeypatch, local_headers, authenticate_as
):
    from cr_core.learning_refresh import refresh_learning_now
    from cr_core.profile import ReplaceProfile, replace_profile
    from cr_core.roles import SaveRole, save_role

    owner = new_identity(db)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "Python development"}},
        ),
    )
    role = save_role(
        db.app,
        owner,
        SaveRole(
            request_id=uuid4(),
            role_id=uuid4(),
            expected_revision=0,
            title="Synthetic role",
            source_kind="manual",
            description="FastAPI backend",
        ),
    )
    calls = []

    def search(topic):
        calls.append(topic)
        return {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": "2026-11-25T10:00:00+00:00",
            "incomplete": False,
            "items": [
                {
                    "title": "example/fresh",
                    "url": "https://github.com/example/fresh",
                    "description": "",
                    "language": None,
                    "updated_at": "2026-11-25T10:00:00Z",
                }
            ],
        }

    monkeypatch.setattr("cr_core.learning_refresh.search_learning_repositories", search)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(main.create_app(settings)) as client:
        response = client.post("/v1/learning-resources/refresh", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ready"
        assert calls == ["FastAPI"]
        assert payload["result"]["role_id"] == str(role["id"])
        assert [item["title"] for item in payload["result"]["items"]] == ["example/fresh"]
        stored = refresh_learning_now(db.app, owner)
        assert stored["result"]["items"] == payload["result"]["items"]
        assert calls == ["FastAPI", "FastAPI"]


@pytest.mark.integration
def test_dismissed_learning_resources_stay_hidden_across_reads(
    learning_cooldowns, db, monkeypatch, local_headers, authenticate_as
):
    from cr_core.profile import ReplaceProfile, replace_profile
    from cr_core.roles import SaveRole, save_role

    owner = new_identity(db)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "Python development"}},
        ),
    )
    role = save_role(
        db.app,
        owner,
        SaveRole(
            request_id=uuid4(),
            role_id=uuid4(),
            expected_revision=0,
            title="Synthetic role",
            source_kind="manual",
            description="FastAPI backend",
        ),
    )
    keep_url = "https://github.com/example/keep"
    drop_url = "https://github.com/example/drop"

    def search(topic):
        return {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": "2026-11-25T10:00:00+00:00",
            "incomplete": False,
            "items": [
                {
                    "title": url.removeprefix("https://github.com/"),
                    "url": url,
                    "description": "",
                    "language": None,
                    "updated_at": "2026-11-25T10:00:00Z",
                }
                for url in (keep_url, drop_url)
            ],
        }

    monkeypatch.setattr(learning_routes, "search_learning_repositories", search)
    monkeypatch.setattr("cr_core.learning_refresh.search_learning_repositories", search)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(main.create_app(settings)) as client:
        discover = client.post(
            "/v1/learning-resources/discover",
            json={"role_id": str(role["id"])},
            headers=headers,
        )
        assert discover.status_code == 200
        assert [item["url"] for item in discover.json()["items"]] == [keep_url, drop_url]
        dismissed = client.post(
            "/v1/learning-resources/dismissals",
            json={"url": drop_url, "dismissed": True},
            headers=headers,
        )
        assert dismissed.status_code == 204
    from cr_core.preferences import SavePreferences, save_preferences

    save_preferences(
        db.app,
        owner,
        SavePreferences(
            expected_revision=1,
            time_budget_seconds=600,
            timezone="UTC",
            learning_updates={"enabled": True, "notify_new": True},
        ),
    )
    learning_cooldowns.clear()  # Advance past the previous search window.
    with TestClient(main.create_app(settings)) as client:
        refresh = client.post("/v1/learning-resources/refresh", headers=headers)
        assert refresh.status_code == 200
        assert [item["url"] for item in refresh.json()["result"]["items"]] == [keep_url]
        automatic = client.get("/v1/learning-resources/automatic", headers=headers)
        assert automatic.status_code == 200
        assert [item["url"] for item in automatic.json()["result"]["items"]] == [keep_url]
        context = client.get(f"/v1/learning-resources/context/{role['id']}", headers=headers)
        assert context.status_code == 200
        recent = context.json()["recent_results"][0]
        assert [item["url"] for item in recent["items"]] == [keep_url]


@pytest.mark.integration
def test_real_role_profile_context_is_owner_scoped(
    learning_cooldowns, db, monkeypatch, local_headers, authenticate_as
):
    from cr_core.profile import ReplaceProfile, replace_profile
    from cr_core.roles import SaveRole, save_role
    from cr_core.saved_resources import SaveResource, remove_resource, save_resource

    owner, other = new_identity(db), new_identity(db)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "Python development"}},
        ),
    )
    role = save_role(
        db.app,
        owner,
        SaveRole(
            request_id=uuid4(),
            role_id=uuid4(),
            expected_revision=0,
            title="Synthetic role",
            source_kind="manual",
            description="FastAPI backend and Redis",
        ),
    )
    saved_url = "https://github.com/example/saved"
    removed_url = "https://github.com/example/removed"
    foreign_url = "https://github.com/example/foreign"
    removed_id = uuid4()
    for identity, identifier, url in (
        (owner, uuid4(), "HTTPS://GITHUB.COM:443/example/saved"),
        (owner, removed_id, removed_url),
        (other, uuid4(), foreign_url),
    ):
        save_resource(
            db.app, identity, identifier, SaveResource(expected_revision=0, title="Guide", url=url)
        )
    remove_resource(db.app, owner, removed_id, 1)
    calls = []
    previews = []
    monkeypatch.setattr(
        learning_routes,
        "search_learning_repositories",
        lambda topic: (
            calls.append(topic)
            or {
                "provider": "github-public-repositories",
                "topic": topic,
                "checked_at": "2026-11-25T10:00:00+00:00",
                "incomplete": False,
                "items": [
                    {
                        "title": url.removeprefix("https://github.com/"),
                        "url": url,
                        "description": "",
                        "language": None,
                        "updated_at": "2026-11-25T10:00:00Z",
                    }
                    for url in (saved_url, removed_url, foreign_url)
                ],
            }
        ),
    )

    def preview(repository):
        previews.append(repository)
        return {
            "repository": repository,
            "blob_sha": "a" * 40,
            "markdown": "# Guide",
            "source_url": f"https://github.com/{repository}/blob/main/README.md",
        }

    monkeypatch.setattr(learning_routes, "read_learning_preview", preview)
    for identity, expected_status in ((owner, 200), (other, 404), (db.b.context, 404)):
        settings = research_settings(
            database_url=db.app.url.render_as_string(hide_password=False),
            research_workspace_id=str(identity.workspace_id),
            research_actor_id=str(identity.actor_id),
        )
        headers = {**local_headers, **authenticate_as(identity)}
        with TestClient(main.create_app(settings)) as client:
            if expected_status == 200:
                path = "/v1/learning-resources/dismissals"
                payload = {"url": removed_url, "dismissed": True}
                assert (
                    client.post(
                        path,
                        json=payload,
                        headers={**headers, "Origin": "https://evil.invalid"},
                    ).status_code
                    == 403
                )
                assert (
                    client.post(
                        path,
                        json={**payload, "url": removed_url + "?token=invalid"},
                        headers=headers,
                    ).status_code
                    == 422
                )
                assert client.post(path, json=payload, headers=headers).status_code == 204
            response = client.post(
                "/v1/learning-resources/discover",
                json={"role_id": str(role["id"])},
                headers=headers,
            )
            assert response.status_code == expected_status
            if expected_status == 200:
                assert [(item["url"], item["saved"]) for item in response.json()["items"]] == [
                    (saved_url, True),
                    (foreign_url, False),
                ]
                saved_item, unsaved_item = response.json()["items"]
                assert UUID(saved_item["saved_resource_id"])
                assert saved_item["source_version_id"] is None
                assert "saved_resource_id" not in unsaved_item
                assert response.headers["cache-control"] == "private, no-store"
            preview_response = client.post(
                "/v1/learning-resources/preview",
                json={
                    "role_id": str(role["id"]),
                    "topic": "FastAPI",
                    "repository": "example/saved",
                },
                headers=headers,
            )
            assert preview_response.status_code == expected_status
    assert calls == ["FastAPI"]
    assert previews == ["example/saved"]


@pytest.mark.integration
def test_learning_search_quota_is_per_owner_and_shared_across_api_instances(
    db, monkeypatch, local_headers, authenticate_as
):
    import redis
    from cr_api.rate_limit import hashed_key

    redis_url = os.getenv("AUTH_TEST_REDIS_URL")
    if not redis_url:
        pytest.skip("AUTH_TEST_REDIS_URL must point to an isolated Redis instance")
    owner, other = new_identity(db), new_identity(db)
    keys = [
        hashed_key("cr:rate-limit:learning:search", f"{item.workspace_id}:{item.actor_id}")
        for item in (owner, other)
    ]
    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: context())
    monkeypatch.setattr(learning_routes, "save_learning_result", lambda *_: None)
    calls = []

    def search(topic):
        calls.append(topic)
        return {"provider": "github-public-repositories", "topic": topic, "items": []}

    monkeypatch.setattr(learning_routes, "search_learning_repositories", search)
    settings = research_settings(redis_url=redis_url)
    apps = [main.create_app(settings), main.create_app(settings)]
    path = "/v1/learning-resources/discover"
    payload = {"role_id": str(uuid4()), "topic": "FastAPI"}
    with redis.Redis.from_url(redis_url) as cleanup:
        try:
            with TestClient(apps[0]) as first, TestClient(apps[1]) as second:
                headers = {**local_headers, **authenticate_as(owner)}
                assert first.post(path, json=payload, headers=headers).status_code == 200
                limited = second.post(path, json=payload, headers=headers)
                assert limited.status_code == 429 and 1 <= int(limited.headers["Retry-After"]) <= 10
                authenticate_as(other)
                assert second.post(path, json=payload, headers=headers).status_code == 200
                assert calls == ["FastAPI", "FastAPI"]
        finally:
            cleanup.delete(*keys)

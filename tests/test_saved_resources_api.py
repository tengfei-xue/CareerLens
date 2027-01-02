"""Bookmark API with server-controlled identity and local-origin mutation guards."""

import base64
from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.saved_resources import SavedResourceError
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity


def test_saved_resource_routes_enforce_guards_and_identity(monkeypatch, local_headers):
    from cr_api import saved_resource_routes

    calls = []
    filters = []

    def save(engine, identity, resource_id, payload):
        calls.append((identity, resource_id, payload))
        return {"id": str(resource_id), "revision": 1}

    monkeypatch.setattr(saved_resource_routes, "save_resource", save)
    monkeypatch.setattr(saved_resource_routes, "remove_resource", lambda *args: calls.append(args))
    monkeypatch.setattr(saved_resource_routes, "get_saved_resource", lambda *args: None)
    monkeypatch.setattr(
        saved_resource_routes,
        "list_saved_resources",
        lambda *args, **kwargs: filters.append(kwargs) or {},
    )
    settings = research_settings()
    resource_id = uuid4()
    path = f"/v1/saved-resources/{resource_id}"
    payload = {"expected_revision": 0, "title": "合成笔记", "note": "纯文本"}
    with TestClient(create_app(settings)) as client:
        assert client.put(path, json=payload, headers=local_headers).status_code == 200
        identity, called_id, _ = calls[0]
        assert identity == WorkspaceContext(UUID(int=1), UUID(int=2))
        assert called_id == resource_id
        assert (
            client.put(
                path, json={**payload, "owner_id": str(uuid4())}, headers=local_headers
            ).status_code
            == 422
        )
        assert client.get(path, headers=local_headers).status_code == 404
        assert client.get("/v1/saved-resources?tag=RAG", headers=local_headers).status_code == 200
        assert filters[-1]["tag"] == "RAG"
        assert filters[-1]["sort"] == "updated_desc"
        assert (
            client.get(
                "/v1/saved-resources?tag=RAG&sort=title_asc", headers=local_headers
            ).status_code
            == 200
        )
        assert filters[-1]["tag"] == "RAG"
        assert filters[-1]["sort"] == "title_asc"
        assert (
            client.get("/v1/saved-resources?sort=unknown", headers=local_headers).status_code == 422
        )
        assert client.get("/v1/saved-resources?kind=file", headers=local_headers).status_code == 200
        assert filters[-1]["kind"] == "file"
        assert client.put(path, json=payload).status_code == 403
        assert client.delete(path + "?revision=1").status_code == 403
        assert (
            client.put(
                path,
                json=payload,
                headers={**local_headers, "Origin": "https://evil.invalid"},
            ).status_code
            == 403
        )
        assert len(calls) == 1
        assert client.delete(path + "?revision=1", headers=local_headers).status_code == 204
        preflight = client.options(
            path, headers={**local_headers, "Access-Control-Request-Method": "DELETE"}
        )
        assert (
            preflight.status_code == 200
            and "DELETE" in preflight.headers["access-control-allow-methods"]
        )
        for params in ("limit=0", "offset=-1", "q=" + "x" * 161, "tag=" + "x" * 33):
            assert (
                client.get("/v1/saved-resources?" + params, headers=local_headers).status_code
                == 422
            )


def test_create_saved_resource_route_combines_link_note_and_file(monkeypatch, local_headers):
    from cr_api import saved_resource_routes

    captured = {}

    def create(engine, identity, resource_id, request, **file_fields):
        captured["identity"] = identity
        captured["resource_id"] = resource_id
        captured["request"] = request
        captured["file_fields"] = file_fields
        return {"id": str(resource_id), "revision": 1}

    monkeypatch.setattr(saved_resource_routes, "create_saved_resource", create)
    settings = research_settings()
    resource_id = uuid4()
    content = "# 合成笔记\n".encode("utf-8")
    payload = {
        "resource_id": str(resource_id),
        "expected_revision": 0,
        "title": "合成资料",
        "url": "https://example.invalid/guide",
        "note": "面试笔记",
        "file_name": "notes.md",
        "file_content_type": "text/markdown",
        "file_content_base64": base64.b64encode(content).decode("ascii"),
    }
    with TestClient(create_app(settings)) as client:
        response = client.post("/v1/saved-resources", json=payload, headers=local_headers)
        assert response.status_code == 200 and response.json() == {
            "id": str(resource_id),
            "revision": 1,
        }
        assert captured["identity"] == WorkspaceContext(UUID(int=1), UUID(int=2))
        assert captured["resource_id"] == resource_id
        assert captured["request"].url == "https://example.invalid/guide"
        assert captured["request"].note == "面试笔记"
        assert captured["file_fields"]["content"] == content
        assert captured["file_fields"]["file_name"] == "notes.md"
        bad = client.post(
            "/v1/saved-resources",
            json={**payload, "file_content_base64": "!!!not base64!!!"},
            headers=local_headers,
        )
        assert bad.status_code == 422


@pytest.mark.integration
def test_saved_resource_batch_delete_and_source_filter(db, local_headers, authenticate_as):
    owner = new_identity(db)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    ids = [uuid4(), uuid4(), uuid4()]
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings)) as client:
        for resource_id, origin in zip(ids, ("manual", "discover", "report")):
            response = client.put(
                f"/v1/saved-resources/{resource_id}",
                json={
                    "expected_revision": 0,
                    "title": "合成来源",
                    "note": "数据",
                    "origin": origin,
                },
                headers=headers,
            )
            assert response.status_code == 200 and response.json()["source"] == origin
        filtered = client.get("/v1/saved-resources?source=discover", headers=headers).json()
        assert [item["id"] for item in filtered["items"]] == [str(ids[1])]
        response = client.post(
            "/v1/saved-resources/batch-delete",
            json={"ids": [str(ids[0]), str(ids[1])], "expected_revision": 1},
            headers=headers,
        )
        assert response.status_code == 200 and response.json() == {"removed": 2}
        assert client.get(f"/v1/saved-resources/{ids[0]}", headers=headers).status_code == 404
        conflict = client.post(
            "/v1/saved-resources/batch-delete",
            json={"ids": [str(ids[2])], "expected_revision": 0},
            headers=headers,
        )
        assert conflict.status_code == 409


@pytest.mark.parametrize(
    "code,status",
    [
        ("saved_resource_not_found", 404),
        ("saved_resource_duplicate_url", 409),
        ("saved_resource_revision_conflict", 409),
        ("saved_resource_source_unavailable", 422),
    ],
)
def test_saved_resource_errors_do_not_echo_input(monkeypatch, local_headers, code, status):
    from cr_api import saved_resource_routes

    def fail(*args):
        raise SavedResourceError(code)

    monkeypatch.setattr(saved_resource_routes, "save_resource", fail)
    with TestClient(create_app(research_settings())) as client:
        response = client.put(
            f"/v1/saved-resources/{uuid4()}",
            json={
                "expected_revision": 0,
                "title": "private synthetic value",
                "note": "private note",
            },
            headers=local_headers,
        )
        assert response.status_code == status
        assert response.json()["error"]["code"] == code.upper()
        assert "private" not in response.text


@pytest.mark.integration
def test_saved_resource_api_sorts_before_paginating(db, local_headers, authenticate_as):
    owner = new_identity(db)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings)) as client:
        for title in ("Alpha", "Zulu", "Middle"):
            response = client.put(
                f"/v1/saved-resources/{uuid4()}",
                json={
                    "expected_revision": 0,
                    "title": title,
                    "note": "合成排序数据",
                    "tags": ["test"],
                },
                headers=headers,
            )
            assert response.status_code == 200
        for sort, titles in (
            ("updated_desc", ["Middle", "Zulu", "Alpha"]),
            ("title_asc", ["Alpha", "Middle", "Zulu"]),
            ("title_desc", ["Zulu", "Middle", "Alpha"]),
        ):
            for offset, expected in enumerate(titles):
                response = client.get(
                    "/v1/saved-resources",
                    params={"sort": sort, "limit": 1, "offset": offset, "tag": "test"},
                    headers=headers,
                )
                assert response.status_code == 200
                assert response.json()["total"] == 3
                assert [item["title"] for item in response.json()["items"]] == [expected]


@pytest.mark.integration
def test_saved_resource_api_real_roundtrip_and_owner_isolation(db, local_headers, authenticate_as):
    owner, other = new_identity(db), new_identity(db)

    def settings(identity):
        return research_settings(
            database_url=db.app.url.render_as_string(hide_password=False),
            research_workspace_id=str(identity.workspace_id),
            research_actor_id=str(identity.actor_id),
        )

    resource_id = uuid4()
    path = f"/v1/saved-resources/{resource_id}"
    body = {
        "expected_revision": 0,
        "title": "合成收藏",
        "url": "https://example.invalid/api",
        "category": "检索评估",
        "tags": ["RAG", "面试准备"],
    }
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings(owner))) as client:
        first = client.put(path, json=body, headers=headers)
        assert first.status_code == 200 and first.json()["revision"] == 1
        assert client.put(path, json=body, headers=headers).json() == first.json()
        assert client.get("/v1/saved-resources?category=检索评估", headers=headers).json()[
            "items"
        ] == [first.json()]
        assert client.get("/v1/saved-resources?tag=RAG", headers=headers).json()["items"] == [
            first.json()
        ]
        assert client.get("/v1/saved-resources?q=面试准备", headers=headers).json()["items"] == [
            first.json()
        ]
        assert (
            client.put(path, json={**body, "note": "old edit"}, headers=headers).status_code == 409
        )
        assert client.get(path, headers=headers).json() == first.json()
    for identity in (other, db.b.context):
        authenticate_as(identity)
        with TestClient(create_app(settings(identity))) as client:
            assert client.get(path, headers=headers).status_code == 404
            assert client.get("/v1/saved-resources", headers=headers).json()["total"] == 0
            assert client.get("/v1/saved-resources?tag=RAG", headers=headers).json()["total"] == 0
            assert client.delete(path + "?revision=1", headers=headers).status_code == 404
            assert (
                client.put(path, json={**body, "expected_revision": 1}, headers=headers).status_code
                == 409
            )
    authenticate_as(owner)
    with TestClient(create_app(settings(owner))) as client:
        assert client.delete(path + "?revision=1", headers=headers).status_code == 204
        assert client.delete(path + "?revision=1", headers=headers).status_code == 204
        assert client.put(path, json=body, headers=headers).status_code == 404
        assert client.get("/v1/saved-resources", headers=headers).json()["total"] == 0


@pytest.mark.integration
def test_mixed_revision_delete_and_file_erasure_are_one_owner_transaction(
    db, local_headers, authenticate_as
):
    owner = new_identity(db)
    other = new_identity(db)
    settings = research_settings(database_url=db.app.url.render_as_string(hide_password=False))
    first, second = str(uuid4()), str(uuid4())
    payload = {
        "expected_revision": 0,
        "resource_id": first,
        "title": "附件",
        "origin": "discover",
        "file_name": "notes.md",
        "file_content_type": "text/markdown",
        "file_content_base64": base64.b64encode(b"# Synthetic notes").decode("ascii"),
    }
    path = "/v1/saved-resources"
    with TestClient(
        create_app(settings), headers={**local_headers, **authenticate_as(owner)}
    ) as client:
        receipt = client.post(path, json=payload).raise_for_status().json()
        assert receipt["source"] == "discover"
        assert client.post(path, json=payload).raise_for_status().json() == receipt
        assert client.post(path, json={**payload, "file_content_base64": "YWJj"}).status_code == 409
        for revision in range(2):
            client.put(
                f"{path}/{second}",
                json={"expected_revision": revision, "title": "note", "note": str(revision)},
            ).raise_for_status()
        items = [{"id": first, "revision": 1, "delete_file": True}, {"id": second, "revision": 2}]

        def remove(entries):
            return client.post(path + "/batch-delete", json={"items": entries})

        assert remove([items[0], items[0]]).status_code == 422
        assert remove([items[0], {**items[1], "revision": 1}]).status_code == 409
        assert remove([{**items[0], "delete_file": False}, items[1]]).status_code == 409
        authenticate_as(other)
        assert remove(items).status_code == 404
        authenticate_as(owner)
        assert client.get(f"{path}/{first}").raise_for_status().json() == receipt
        assert client.get(f"{path}/{first}/file").raise_for_status().content == b"# Synthetic notes"
        for _ in range(2):
            assert remove(items).raise_for_status().json() == {"removed": 2}
        assert client.get(f"{path}/{second}").status_code == 404
        assert client.get(f"{path}/{first}/file").status_code == 404
    with db.owner.connect() as connection:
        assert connection.scalar(
            text(
                "SELECT file_bytes IS NULL AND file_deleted_at IS NOT NULL AND revision=2 FROM saved_resources WHERE id=:id"
            ),
            {"id": first},
        )

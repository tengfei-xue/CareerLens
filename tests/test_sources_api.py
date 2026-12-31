"""Source library route validates filters and uses the controlled identity."""

from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.models import Source, SourceVersion
from cr_core.sources.library import SourceLibraryError, list_sources
from cr_core.tenancy import WorkspaceContext, workspace_session
from fastapi.testclient import TestClient
from sqlalchemy import insert
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity


def test_source_list_passes_filters_to_owner_scoped_service(monkeypatch, local_headers):
    from cr_api import saved_resource_routes

    calls = []

    def listing(engine, identity, **filters):
        calls.append((identity, filters))
        return {"items": [], "total": 0, "limit": 10, "offset": 5, "kinds": []}

    monkeypatch.setattr(saved_resource_routes, "list_sources", listing)
    with TestClient(create_app(research_settings())) as client:
        response = client.get(
            "/v1/sources?q=FastAPI&kind=repository&access_scope=private&limit=10&offset=5",
            headers=local_headers,
        )
        assert response.status_code == 200
        assert response.json()["offset"] == 5
        identity, filters = calls[0]
        assert isinstance(identity, WorkspaceContext)
        assert filters == {
            "query": "FastAPI",
            "kind": "repository",
            "access_scope": "private",
            "status": "active",
            "sort": "updated_desc",
            "limit": 10,
            "offset": 5,
        }
        for params in (
            "kind=video",
            "access_scope=invalid",
            "status=deleted",
            "sort=random",
            "limit=0",
            "offset=-1",
            "q=" + "x" * 161,
        ):
            assert client.get("/v1/sources?" + params, headers=local_headers).status_code == 422


def test_source_list_requires_authentication_and_maps_service_errors(monkeypatch, local_headers):
    from cr_api import saved_resource_routes

    monkeypatch.setattr(
        saved_resource_routes,
        "list_sources",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            SourceLibraryError("source_filter_invalid")
        ),
    )
    with TestClient(create_app(research_settings())) as client:
        rejected = client.get("/v1/sources")
        assert rejected.status_code == 401
        response = client.get("/v1/sources", headers=local_headers)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "SOURCE_FILTER_INVALID"


@pytest.mark.integration
def test_source_library_filters_owner_and_excludes_storage_secrets(db):
    owner, other = new_identity(db), new_identity(db)
    own_source, shared_source, hidden_source = uuid4(), uuid4(), uuid4()
    own_version, shared_version = uuid4(), uuid4()
    with workspace_session(db.app, owner) as session:
        session.execute(
            insert(Source).values(
                id=own_source,
                workspace_id=owner.workspace_id,
                owner_id=owner.actor_id,
                kind="repository",
                canonical_uri="https://github.com/acme/private?secret=private-query#README.md",
                credential_ref="synthetic-secret-ref",
                access_scope="private",
                status="active",
            )
        )
        session.execute(
            insert(Source).values(
                id=shared_source,
                workspace_id=owner.workspace_id,
                kind="repository",
                canonical_uri="https://github.com/acme/shared#README.md",
                credential_ref="synthetic-secret-ref",
                access_scope="workspace",
                status="active",
            )
        )
        session.execute(
            insert(SourceVersion).values(
                id=own_version,
                workspace_id=owner.workspace_id,
                source_id=own_source,
                content_hash="a" * 64,
                object_key="synthetic/private-object-key",
                parser_version="test-v1",
                index_config_version="test-v1",
                index_status="ready",
                commit_sha="c" * 40,
            )
        )
        session.execute(
            insert(SourceVersion).values(
                id=shared_version,
                workspace_id=owner.workspace_id,
                source_id=shared_source,
                content_hash="b" * 64,
                object_key="synthetic/shared-object-key",
                parser_version="test-v1",
                index_config_version="test-v1",
                index_status="ready",
            )
        )
    with workspace_session(db.app, db.b.context) as session:
        session.execute(
            insert(Source).values(
                id=hidden_source,
                workspace_id=db.b.w,
                owner_id=db.b.u,
                kind="repository",
                canonical_uri="https://github.com/acme/hidden#README.md",
                access_scope="private",
                status="active",
            )
        )

    page = list_sources(db.app, owner, query="acme", kind="repository", limit=1)
    assert page["total"] == 2 and len(page["items"]) == 1
    assert "credential_ref" not in page["items"][0] and "object_key" not in str(page)
    assert list_sources(db.app, other, query="private")["total"] == 0
    private = list_sources(db.app, owner, access_scope="private")
    assert private["total"] == 1
    assert private["items"][0]["url"] == "https://github.com/acme/private"
    assert private["items"][0]["display_name"] == "README.md"
    assert "private-query" not in str(private)

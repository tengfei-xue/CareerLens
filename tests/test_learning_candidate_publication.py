"""Collected learning candidates become citable publications; all records are synthetic."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from cr_api import learning_routes, main
from cr_core import learning_publication
from cr_core.learning_discovery import LearningDiscoveryError
from cr_core.preparation_execution import _select_sources
from cr_core.saved_resources import (
    SavedResourceError,
    SaveResource,
    bind_saved_source,
    get_saved_resource,
    save_resource,
)
from cr_core.sources.acquire import parse_github_raw_url, validate_url
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.snapshot import (
    AcquisitionConfig,
    Snapshot,
    SnapshotMetadata,
    SourceError,
    sha256,
)
from cr_core.tenancy import workspace_session
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity
from test_source_publication import SyntheticS3

REPOSITORY = "xkcoding/spring-boot-demo"
COMMIT = "a" * 40
RAW_URL = f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/README.md"
SECOND_REPOSITORY = "xkcoding/spring-boot-demo-guide"
SECOND_RAW_URL = f"https://raw.githubusercontent.com/{SECOND_REPOSITORY}/{COMMIT}/README.md"
README = (
    b"# spring-boot-demo\n\n"
    b"Java Spring Boot MyBatis PostgreSQL Kafka Redis \xe9\xab\x98\xe5\xb9\xb6\xe5\x8f\x91 "
    b"\xe9\x99\x90\xe6\xb5\x81\xe5\xae\x9e\xe6\x88\x98\xe7\xa4\xba\xe4\xbe\x8b\xe3\x80\x82\n"
)


def github_readme(repository=REPOSITORY, commit=COMMIT, name="README.md"):
    return json.dumps(
        {
            "type": "file",
            "name": name,
            "path": name,
            "download_url": f"https://raw.githubusercontent.com/{repository}/{commit}/{name}",
        }
    ).encode()


def synthetic_snapshot(url=RAW_URL):
    return Snapshot(
        raw=README,
        metadata=SnapshotMetadata(
            source=parse_github_raw_url(url),
            request_url=url,
            final_url=url,
            fetched_at=datetime.now(UTC),
            content_sha256=sha256(README),
            byte_count=len(README),
            acquisition=AcquisitionConfig(max_attempts=1, max_bytes=262144, body_timeout=5.0),
        ),
    )


def test_candidate_url_shape_is_separate_from_the_reviewed_allowlist():
    source = parse_github_raw_url(RAW_URL)
    assert source.repository_uri == f"https://github.com/{REPOSITORY}"
    assert source.commit_sha == COMMIT
    assert source.path == "README.md"
    with pytest.raises(SourceError, match="source_not_allowed"):
        validate_url(RAW_URL)
    for bad in (
        f"https://raw.githubusercontent.com/{REPOSITORY}/main/README.md",
        f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/README.md?raw=1",
        f"https://raw.githubusercontent.com/../evil/{COMMIT}/README.md",
        f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/../secret.md",
        f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/README.txt",
    ):
        with pytest.raises(SourceError, match="source_not_allowed"):
            parse_github_raw_url(bad)


def test_candidate_readme_url_requires_a_pinned_blob_identity(monkeypatch):
    targets = []

    def read(target):
        targets.append(target)
        if "/commits/" in target:
            return json.dumps({"sha": COMMIT}).encode()
        return github_readme(commit="main")

    monkeypatch.setattr(learning_publication, "_read_github_json", read)
    assert learning_publication.candidate_readme_url(REPOSITORY) == RAW_URL
    assert targets == [f"/repos/{REPOSITORY}/readme", f"/repos/{REPOSITORY}/commits/main"]
    for payload in (
        github_readme(name="readme.markdown"),
        json.dumps({"type": "dir"}).encode(),
        b"not json",
    ):
        monkeypatch.setattr(learning_publication, "_read_github_json", lambda _target: payload)
        with pytest.raises(SourceError, match="learning_search_invalid_response"):
            learning_publication.candidate_readme_url(REPOSITORY)

    def invalid_commit(target):
        if "/commits/" in target:
            return json.dumps({"sha": "not-a-commit"}).encode()
        return github_readme(commit="main")

    monkeypatch.setattr(learning_publication, "_read_github_json", invalid_commit)
    with pytest.raises(SourceError, match="learning_search_invalid_response"):
        learning_publication.candidate_readme_url(REPOSITORY)

    def foreign_host(_target):
        return github_readme(commit="main").replace(
            b"https://raw.githubusercontent.com/", b"https://evil.invalid/"
        )

    monkeypatch.setattr(learning_publication, "_read_github_json", foreign_host)
    with pytest.raises(SourceError, match="learning_search_invalid_response"):
        learning_publication.candidate_readme_url(REPOSITORY)

    def missing(_target):
        raise LearningDiscoveryError("learning_readme_missing")

    monkeypatch.setattr(learning_publication, "_read_github_json", missing)
    with pytest.raises(SourceError, match="learning_readme_missing"):
        learning_publication.candidate_readme_url(REPOSITORY)


@pytest.mark.integration
def test_published_candidate_is_pinned_and_selectable_for_the_role(db, monkeypatch):
    identity = new_identity(db)
    monkeypatch.setattr(
        learning_publication,
        "_read_github_json",
        lambda target: (
            json.dumps({"sha": COMMIT}).encode() if "/commits/" in target else github_readme()
        ),
    )
    acquired = []

    def acquire(url, config):
        acquired.append((url, config.max_attempts))
        return synthetic_snapshot(url)

    monkeypatch.setattr(learning_publication, "acquire_markdown", acquire)
    client = SyntheticS3(db.app)
    objects = SnapshotObjects(client, "synthetic-private-bucket")
    resource_id = uuid4()
    save_resource(
        db.app,
        identity,
        resource_id,
        SaveResource.model_validate(
            {
                "expected_revision": 0,
                "title": REPOSITORY,
                "url": f"https://github.com/{REPOSITORY}",
                "category": "开源资料",
                "source_id": None,
                "source_version_id": None,
            }
        ),
    )
    role = {
        "title": "Java 后端开发工程师",
        "description": "Spring Boot MyBatis PostgreSQL Kafka 高并发 限流",
    }
    result = learning_publication.publish_candidate_document(db.app, identity, objects, REPOSITORY)
    assert acquired == [(RAW_URL, 1)]
    assert not result.reused
    for rid, revision in ((uuid4(), 1), (resource_id, 2)):
        with pytest.raises(SavedResourceError, match="revision_conflict"):
            bind_saved_source(
                db.app,
                identity,
                f"https://github.com/{REPOSITORY}",
                result.source_id,
                result.source_version_id,
                resource_id=rid,
                expected_revision=revision,
            )
    assert get_saved_resource(db.app, identity, resource_id)["source_version_id"] is None
    bind_saved_source(
        db.app,
        identity,
        f"https://github.com/{REPOSITORY}",
        result.source_id,
        result.source_version_id,
    )
    stored = get_saved_resource(db.app, identity, resource_id)
    assert stored["source_version_id"] == result.source_version_id
    assert stored["revision"] == 2
    with workspace_session(db.app, identity, read_only=True) as session:
        urls, versions = _select_sources(session, identity, role)
    assert urls == [RAW_URL]
    assert versions == [result.source_version_id]
    repeated = learning_publication.publish_candidate_document(
        db.app, identity, objects, REPOSITORY
    )
    assert repeated.reused
    assert repeated.source_version_id == result.source_version_id
    bind_saved_source(
        db.app,
        identity,
        f"https://github.com/{REPOSITORY}",
        result.source_id,
        result.source_version_id,
    )
    assert get_saved_resource(db.app, identity, resource_id)["revision"] == 2


@pytest.mark.integration
def test_binding_is_owner_scoped_and_one_way(db, monkeypatch):
    identity = new_identity(db)
    other = new_identity(db)
    monkeypatch.setattr(
        learning_publication,
        "_read_github_json",
        lambda target: (
            json.dumps({"sha": COMMIT}).encode()
            if "/commits/" in target
            else github_readme(SECOND_REPOSITORY)
        ),
    )

    def acquire(url, config):
        if url == SECOND_RAW_URL:
            return synthetic_snapshot(url)
        raw = b"# Java\n\nA technical reference for Java interview preparation.\n"
        return Snapshot(
            raw=raw,
            metadata=SnapshotMetadata(
                source=parse_github_raw_url(url),
                request_url=url,
                final_url=url,
                fetched_at=datetime.now(UTC),
                content_sha256=sha256(raw),
                byte_count=len(raw),
                acquisition=config,
            ),
        )

    monkeypatch.setattr(learning_publication, "acquire_markdown", acquire)
    objects = SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")
    url = f"https://github.com/{SECOND_REPOSITORY}"
    resource_id = uuid4()
    save_resource(
        db.app,
        identity,
        resource_id,
        SaveResource.model_validate(
            {
                "expected_revision": 0,
                "title": SECOND_REPOSITORY,
                "url": url,
                "source_id": None,
                "source_version_id": None,
            }
        ),
    )
    result = learning_publication.publish_candidate_document(
        db.app, identity, objects, SECOND_REPOSITORY
    )
    with pytest.raises(SavedResourceError, match="saved_resource_not_found"):
        bind_saved_source(db.app, other, url, result.source_id, result.source_version_id)
    with pytest.raises(SavedResourceError, match="saved_resource_source_unavailable"):
        bind_saved_source(db.app, identity, url, result.source_id, uuid4())
    bind_saved_source(db.app, identity, url, result.source_id, result.source_version_id)
    from cr_core.learning_publication import publish_learning_document

    reviewed = publish_learning_document(db.app, identity, objects, "Java")
    with pytest.raises(SavedResourceError, match="saved_resource_source_immutable"):
        bind_saved_source(db.app, identity, url, reviewed.source_id, reviewed.source_version_id)
    stored = get_saved_resource(db.app, identity, resource_id)
    assert stored["source_version_id"] == result.source_version_id


@pytest.mark.integration
def test_pinned_candidate_url_passes_the_model_url_contract(db):
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT public.cr_model_url_json(CAST(:url AS jsonb))"),
                {"url": json.dumps(RAW_URL)},
            ).scalar_one()
            is True
        )
        for bad in (
            f"https://raw.githubusercontent.com/{REPOSITORY}/main/README.md",
            f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/docs/guide.md",
            f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/README.md?raw=1",
            f"https://raw.githubusercontent.com/../evil/{COMMIT}/README.md",
            f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/README%2emd",
        ):
            assert (
                conn.execute(
                    text("SELECT public.cr_model_url_json(CAST(:url AS jsonb))"),
                    {"url": json.dumps(bad)},
                ).scalar_one()
                is False
            )


def test_publish_endpoint_guards_candidate_membership_and_binds_the_bookmark(
    monkeypatch, local_headers, learning_cooldowns
):
    role = uuid4()
    context = {
        "role": {"revision": 3},
        "profile": {"revision": 2},
        "comparison": {"requirements": [{"status": "not_mentioned", "text": "Spring Boot Kafka"}]},
    }
    source_id, version_id = uuid4(), uuid4()
    published = []
    bound = []

    class Result:
        pass

    result = Result()
    result.source_id = source_id
    result.source_version_id = version_id
    result.reused = False

    def publish(engine, identity, objects, repository):
        published.append((identity.actor_id, repository))
        return result

    monkeypatch.setattr(learning_routes, "get_role_preparation_context", lambda *_: context)
    monkeypatch.setattr(
        learning_routes,
        "latest_learning_results",
        lambda *_: {"Spring": {"items": [{"title": REPOSITORY}]}},
    )
    monkeypatch.setattr(learning_routes, "read_refresh", lambda *_: {"result": None})
    monkeypatch.setattr(learning_publication, "publish_candidate_document", publish, raising=False)
    row = {
        "id": uuid4(),
        "url": f"https://github.com/{REPOSITORY}",
        "revision": 1,
        "source_version_id": None,
    }
    monkeypatch.setattr(learning_routes, "saved_resource_for_url", lambda *_: dict(row))

    def bind(engine, identity, url, sid, vid, *, resource_id, expected_revision):
        assert (resource_id, expected_revision) == (row["id"], 1)
        bound.append((url, sid, vid))
        return {**row, "source_id": sid, "source_version_id": vid}

    monkeypatch.setattr(learning_routes, "bind_saved_source", bind)
    app = main.create_app(research_settings())
    payload = {"role_id": str(role), "topic": "Spring", "repository": REPOSITORY}
    with TestClient(app) as client:
        path = "/v1/learning-resources/publish"
        assert (
            client.post(
                path, json=payload, headers={**local_headers, "Origin": "https://evil.invalid"}
            ).status_code
            == 403
        )
        assert published == []
        assert (
            client.post(path, json={**payload, "topic": "React"}, headers=local_headers).status_code
            == 422
        )
        assert (
            client.post(
                path, json={**payload, "repository": "other/repo"}, headers=local_headers
            ).status_code
            == 404
        )
        assert published == []
        response = client.post(path, json=payload, headers=local_headers)
        assert response.status_code == 200
        assert response.json() == {
            "repository": REPOSITORY,
            "source_id": str(source_id),
            "source_version_id": str(version_id),
            "reused": False,
        }
        assert published == [(UUID(int=2), REPOSITORY)]
        assert bound == [(f"https://github.com/{REPOSITORY}", source_id, version_id)]
        assert client.post(path, json=payload, headers=local_headers).status_code == 429
        assert published == [(UUID(int=2), REPOSITORY)]


def test_saved_resource_publish_endpoint_rejects_non_github_links(monkeypatch, local_headers):
    resource_id = uuid4()

    def missing(engine, identity, resource_id):
        return None

    monkeypatch.setattr(learning_routes, "get_saved_resource", missing)
    with TestClient(main.create_app(research_settings())) as client:
        path = f"/v1/saved-resources/{resource_id}/publish"
        assert (
            client.post(
                path, headers={**local_headers, "Origin": "https://evil.invalid"}
            ).status_code
            == 403
        )
        response = client.post(path, headers=local_headers)
        assert response.status_code == 404
        monkeypatch.setattr(
            learning_routes,
            "get_saved_resource",
            lambda *_: {"url": "https://example.invalid/guide"},
        )
        assert client.post(path, headers=local_headers).status_code == 422


def test_saved_resource_publish_endpoint_publishes_a_saved_github_link(
    monkeypatch, local_headers, learning_cooldowns
):
    resource_id, source_id, version_id = uuid4(), uuid4(), uuid4()
    row = {
        "id": str(resource_id),
        "revision": 1,
        "url": f"https://github.com/{REPOSITORY}",
        "source_id": None,
        "source_version_id": None,
    }
    published = []

    class Result:
        pass

    result = Result()
    result.source_id = source_id
    result.source_version_id = version_id
    result.reused = False

    monkeypatch.setattr(learning_routes, "get_saved_resource", lambda *_: dict(row))
    monkeypatch.setattr(
        learning_publication,
        "publish_candidate_document",
        lambda *args: published.append(args) or result,
    )

    def bind(*args, **kwargs):
        published.append(("bind",) + args)
        assert kwargs == {"resource_id": row["id"], "expected_revision": 1}
        row.update(source_id=str(source_id), source_version_id=str(version_id), revision=2)
        return dict(row)

    monkeypatch.setattr(learning_routes, "bind_saved_source", bind)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post(f"/v1/saved-resources/{resource_id}/publish", headers=local_headers)
        assert response.status_code == 200
        assert published[0][3] == REPOSITORY
        assert published[1][3] == f"https://github.com/{REPOSITORY}"
        assert response.json() == row
        assert (
            client.post(f"/v1/saved-resources/{resource_id}/publish", headers=local_headers).json()
            == row
        )
        assert len(published) == 2

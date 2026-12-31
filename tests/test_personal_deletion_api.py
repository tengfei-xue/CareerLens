"""Private deletion impact endpoint; never accepts a client-selected identity."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID, uuid4

import pytest
from cr_api import main, privacy_routes
from cr_core.personal_deletion import PersonalDeletionError, personal_deletion_scope_binding
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_personal_export import profile
from test_personal_export_api import assert_private
from test_roles import new_identity


def deletion_body(request_id, identity=None):
    identity = identity or WorkspaceContext(UUID(int=1), UUID(int=2))
    return {
        "request_id": str(request_id),
        "scope_binding": personal_deletion_scope_binding(identity),
    }


def test_preview_identity_origin_and_enablement(monkeypatch, local_headers):
    calls = []

    def preview(engine, identity):
        calls.append(identity)
        return {"counts": {}, "blockers": []}

    monkeypatch.setattr(privacy_routes, "preview_personal_deletion", preview)
    settings = research_settings()
    path = "/v1/privacy/deletion/preview"
    with TestClient(main.create_app(settings)) as client:
        response = client.post(path, headers=local_headers, json={"actor_id": str(uuid4())})
        assert response.status_code == 200
        assert calls[0] == WorkspaceContext(UUID(int=1), UUID(int=2))
        assert_private(response)
        denied = client.post(path)
        assert denied.status_code == 403
        assert_private(denied)
        rejected = client.post(path, headers={**local_headers, "Origin": "https://evil.invalid"})
        assert rejected.status_code == 403
        assert_private(rejected)
        assert len(calls) == 1
        assert client.get(path, headers=local_headers).status_code == 405


def test_delete_identity_origin_validation_and_receipt(monkeypatch, local_headers):
    calls = []
    request_id = uuid4()

    def erase(engine, identity, received_id):
        calls.append((identity, received_id))
        return {
            "request_id": str(received_id),
            "state": "completed",
            "requested_at": "2026-11-17T07:00:00+00:00",
            "completed_at": "2026-11-17T07:00:01+00:00",
        }

    monkeypatch.setattr(privacy_routes, "erase_personal_data", erase)
    settings = research_settings()
    path = "/v1/privacy/deletion"
    with TestClient(main.create_app(settings)) as client:
        response = client.post(path, headers=local_headers, json=deletion_body(request_id))
        assert response.status_code == 200
        assert response.json()["request_id"] == str(request_id)
        assert response.json()["state"] == "completed"
        assert len(calls) == 1
        assert calls[0][0] == WorkspaceContext(UUID(int=1), UUID(int=2))
        assert calls[0][1] == request_id
        assert_private(response)
        mismatch = client.post(
            path,
            headers=local_headers,
            json={**deletion_body(request_id), "scope_binding": "0" * 64},
        )
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "PERSONAL_DELETION_SCOPE_CHANGED"
        assert len(calls) == 1
        for body in (
            {},
            {"request_id": "invalid"},
            {"request_id": str(uuid4()), "actor_id": str(uuid4())},
        ):
            invalid = client.post(path, headers=local_headers, json=body)
            assert invalid.status_code == 422
            assert_private(invalid)
        for headers in (
            {},
            {**local_headers, "Origin": "https://evil.invalid"},
        ):
            denied = client.post(path, headers=headers, json=deletion_body(uuid4()))
            assert denied.status_code == 403
            assert_private(denied)
        assert client.get(path, headers=local_headers).status_code == 405


@pytest.mark.parametrize(
    ("blocker", "status"),
    (
        ("tasks_must_stop", 409),
        ("model_usage_requires_reconciliation", 409),
        ("linked_records_require_ownership_review", 409),
        ("personal_deletion_busy", 409),
        ("personal_deletion_unavailable", 503),
    ),
)
def test_delete_errors_are_sanitized(monkeypatch, local_headers, blocker, status):
    def fail(*args):
        raise PersonalDeletionError(blocker)

    monkeypatch.setattr(privacy_routes, "erase_personal_data", fail)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post(
            "/v1/privacy/deletion", headers=local_headers, json=deletion_body(uuid4())
        )
        assert response.status_code == status
        assert response.json()["error"]["code"] == blocker.upper()
        assert blocker not in response.text
        assert_private(response)


@pytest.mark.integration
def test_real_delete_endpoint_erases_only_controlled_actor(db, local_headers, authenticate_as):
    from sqlalchemy import text

    owner, other = new_identity(db), new_identity(db)
    profile(db, owner, summary="本人的合成背景")
    profile(db, other, summary="其他用户的合成背景")
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    request_id = uuid4()
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(main.create_app(settings)) as client:
        response = client.post(
            "/v1/privacy/deletion", headers=headers, json=deletion_body(request_id, owner)
        )
        assert response.status_code == 200
        assert response.json()["request_id"] == str(request_id)
        assert response.json()["state"] == "completed"
        assert_private(response)
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM profile_versions WHERE owner_id=:u"),
                {"u": owner.actor_id},
            )
            == 0
        )
        assert (
            connection.scalar(
                text("SELECT count(*) FROM profile_versions WHERE owner_id=:u"),
                {"u": other.actor_id},
            )
            == 1
        )


def test_preview_errors_are_sanitized(monkeypatch, local_headers):
    def fail(*args):
        raise PersonalDeletionError("private secret must not leak")

    monkeypatch.setattr(privacy_routes, "preview_personal_deletion", fail)
    with TestClient(main.create_app(research_settings())) as client:
        response = client.post("/v1/privacy/deletion/preview", headers=local_headers)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "PERSONAL_DELETION_PREVIEW_UNAVAILABLE"
        assert "secret" not in response.text
        assert_private(response)


def test_preview_admission_rejects_instead_of_queuing(monkeypatch, local_headers):
    entered, release = Event(), Event()

    def slow(*args):
        entered.set()
        # reason=test simultaneous requests; dependency=second request; timeout=5s;
        # poll=event notification; critical_path=true; fallback=fail.
        assert release.wait(5)
        return {"counts": {}}

    monkeypatch.setattr(privacy_routes, "preview_personal_deletion", slow)
    path = "/v1/privacy/deletion/preview"
    with TestClient(main.create_app(research_settings())) as client:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(client.post, path, headers=local_headers)
            try:
                assert entered.wait(3)
                response = client.post(path, headers=local_headers)
                assert response.status_code == 429
                assert response.headers["retry-after"] == "3"
                assert_private(response)
            finally:
                release.set()
            assert pending.result(timeout=3).status_code == 200
        assert client.post(path, headers=local_headers).status_code == 200


@pytest.mark.integration
def test_real_preview_counts_own_records_and_denies_revoked_member(
    db, local_headers, authenticate_as
):
    from sqlalchemy import text

    owner, other = new_identity(db), new_identity(db)
    profile(db, owner)
    profile(db, other)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(main.create_app(settings)) as client:
        response = client.post("/v1/privacy/deletion/preview", headers=headers)
        assert response.status_code == 200
        assert response.json()["counts"]["profile_versions"] == 1
        assert_private(response)
        with db.owner.begin() as connection:
            connection.execute(
                text(
                    "UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"
                ),
                {"w": owner.workspace_id, "u": owner.actor_id},
            )
        response = client.post("/v1/privacy/deletion/preview", headers=headers)
        assert response.status_code == 403
        assert_private(response)

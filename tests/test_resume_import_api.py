"""Local preview API guards and real parser; no database writes are necessary."""

from uuid import UUID

import pytest
from cr_api.main import create_app
from cr_core.resume_import import MAX_FILE_BYTES
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_resume_import import TEXT, pdf_bytes


def reviewed_body():
    from uuid import uuid4

    return {
        "request_id": str(uuid4()),
        "expected_revision": 0,
        "content": {
            "basics": {"city": "杭州", "target": "后端", "summary": "Python"},
            "work": [],
            "projects": [],
            "learning": [],
        },
    }


def test_review_confirmation_has_strict_shape_and_server_identity(monkeypatch, local_headers):
    from cr_api import profile_routes

    calls = []
    scheduled = []

    def confirm(engine, identity, payload):
        calls.append(identity)
        return {"revision": 1, "content": payload.content.model_dump()}

    monkeypatch.setattr(profile_routes, "confirm_resume", confirm)
    monkeypatch.setattr(
        profile_routes,
        "schedule_profile_discovery",
        lambda _engine, _identity, saved: scheduled.append(saved),
    )
    with TestClient(create_app(research_settings())) as client:
        body = reviewed_body()
        saved = client.post("/v1/profile/import-resume", json=body, headers=local_headers)
        assert saved.status_code == 200
        assert saved.headers["cache-control"] == "private, no-store"
        assert calls[0] == WorkspaceContext(UUID(int=1), UUID(int=2))
        assert len(scheduled) == 1
        for patch in (
            {"owner_id": "fake"},
            {"expected_revision": True},
            {"content": {**body["content"], "unassigned": []}},
            {
                "content": {
                    **body["content"],
                    "basics": {**body["content"]["basics"], "city": "x" * 81},
                }
            },
        ):
            response = client.post(
                "/v1/profile/import-resume", json={**body, **patch}, headers=local_headers
            )
            assert response.status_code == 422
        assert len(calls) == 1
        assert (
            client.post(
                "/v1/profile/import-resume",
                json=body,
                headers={**local_headers, "Origin": "https://evil.invalid"},
            ).status_code
            == 403
        )


def test_review_confirmation_rejects_duplicate_ids_and_keeps_version_guards():
    from cr_core.resume_profile import ConfirmResume
    from pydantic import ValidationError

    body = reviewed_body()
    entry = {
        "id": "same",
        "title": "project",
        "description": "Python",
        "organization": "",
        "period": "",
    }
    body["content"]["work"] = [entry]
    body["content"]["projects"] = [entry]
    with pytest.raises(ValidationError):
        ConfirmResume.model_validate(body)


def test_preview_is_read_only_and_rejects_untrusted_origins(monkeypatch, local_headers):
    from cr_api import profile_routes

    def forbidden(*args, **kwargs):
        raise AssertionError("preview must not access profile persistence")

    monkeypatch.setattr(profile_routes, "get_profile", forbidden)
    monkeypatch.setattr(profile_routes, "replace_profile", forbidden)
    headers = {**local_headers, "Content-Type": "text/plain"}
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            "/v1/profile/parse-resume?file_format=md", content=TEXT.encode(), headers=headers
        )
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert response.json()["basics"]["city"] == "杭州"
        assert "workspace_id" not in response.json()
        assert (
            client.post(
                "/v1/profile/parse-resume?file_format=md",
                content=TEXT.encode(),
                headers={**headers, "Origin": "https://evil.invalid"},
            ).status_code
            == 403
        )


@pytest.mark.parametrize(
    "body,kind,mime,status,code",
    [
        (b"x", "pdf", "text/plain", 422, "RESUME_UNSUPPORTED_FORMAT"),
        (b"private", "pdf", "application/pdf", 422, "RESUME_INVALID_PDF"),
        (b"", "txt", "text/plain", 422, "RESUME_EMPTY"),
        (b"x" * (MAX_FILE_BYTES + 1), "txt", "text/plain", 413, "RESUME_FILE_TOO_LARGE"),
    ],
    ids=["mime", "malformed", "empty", "size"],
)
def test_preview_errors_are_bounded_and_do_not_echo_input(
    local_headers, body, kind, mime, status, code
):
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            f"/v1/profile/parse-resume?file_format={kind}",
            content=body,
            headers={**local_headers, "Content-Type": mime},
        )
        assert response.status_code == status
        assert response.json()["error"]["code"] == code
        assert "private" not in response.text


def test_pdf_preview(local_headers):
    with TestClient(create_app(research_settings())) as client:
        result = client.post(
            "/v1/profile/parse-resume?file_format=pdf",
            content=pdf_bytes(),
            headers={**local_headers, "Content-Type": "application/pdf"},
        )
        assert result.status_code == 200
        assert "Built Python services" in result.json()["text"]

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cr_api.main import create_app
from cr_core.account_settings import (
    MAX_AVATAR_BYTES,
    AccountSettingsError,
    ChangePassword,
    RequestEmailChange,
    _normalize_avatar,
    _validate_avatar,
    account_settings_capabilities,
    email_service_configured,
)
from cr_core.config import Settings
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError
from redis.exceptions import RedisError
from test_api import research_settings

LOCAL_HEADERS = {
    "Origin": "http://127.0.0.1:3000",
    "Sec-Fetch-Site": "same-site",
    "Host": "127.0.0.1:8000",
    "Cookie": "cr-session=" + "t" * 43,
}


def test_account_deletion_requires_an_explicit_confirmation(monkeypatch):
    from cr_api import account_routes

    calls = []

    def delete(engine, identity):
        calls.append(identity)
        return {"state": "deleted", "workspaces_erased": 1}

    monkeypatch.setattr(account_routes, "delete_account", delete)
    monkeypatch.setattr(account_routes.AuthSessions, "revoke_session", AsyncMock())
    with TestClient(create_app(research_settings()), headers=LOCAL_HEADERS) as client:
        for body in (None, {}, {"confirmation": "no"}, {"confirmation": "DELETE", "extra": True}):
            assert client.request("DELETE", "/v1/settings/account", json=body).status_code == 422
        assert not calls
        response = client.request("DELETE", "/v1/settings/account", json={"confirmation": "DELETE"})
        assert response.json() == {"state": "deleted", "workspaces_erased": 1}
        assert len(calls) == 1


def test_model_usage_route_is_private_and_paginated(monkeypatch):
    from cr_api import privacy_routes

    def usage(engine, identity, *, limit, offset):
        assert identity.actor_id.int == 2
        return {"limit": limit, "offset": offset}

    monkeypatch.setattr(privacy_routes, "list_model_usage", usage)
    with TestClient(create_app(research_settings())) as client:
        path = "/v1/privacy/model-usage"
        assert client.get(path).status_code == 401
        assert client.get(path + "?limit=51", headers=LOCAL_HEADERS).status_code == 422
        response = client.get(path + "?limit=5&offset=10", headers=LOCAL_HEADERS)
        assert response.headers["cache-control"] == "private, no-store"
        assert response.json() == {"limit": 5, "offset": 10}


def _image_bytes(fmt: str, *, mode: str = "RGB", color=(32, 120, 210)) -> bytes:
    image = Image.new(mode, (32, 32), color)
    output = BytesIO()
    image.save(output, format=fmt)
    return output.getvalue()


def _animated_gif_bytes() -> bytes:
    first = Image.new("RGB", (32, 32), (220, 40, 40))
    second = Image.new("RGB", (32, 32), (40, 40, 220))
    output = BytesIO()
    first.save(output, format="GIF", save_all=True, append_images=[second], duration=50)
    return output.getvalue()


def test_avatar_normalization_accepts_common_formats_as_jpeg():
    images = {
        "JPEG": _image_bytes("JPEG"),
        "PNG": _image_bytes("PNG", mode="RGBA", color=(32, 120, 210, 128)),
        "WEBP": _image_bytes("WEBP"),
        "BMP": _image_bytes("BMP"),
        "GIF": _animated_gif_bytes(),
    }
    for image_format, content in images.items():
        normalized = _normalize_avatar(content)
        assert normalized.startswith(b"\xff\xd8\xff"), image_format
        with Image.open(BytesIO(normalized)) as decoded:
            assert decoded.format == "JPEG"
            assert decoded.size == (32, 32)
    assert _validate_avatar("text/plain", images["JPEG"], filename="avatar.txt") == "image/jpeg"


def test_avatar_normalization_rejects_invalid_and_oversized_files():
    with pytest.raises(AccountSettingsError, match="avatar_type_invalid"):
        _normalize_avatar(b"<script>not an image</script>")
    with pytest.raises(AccountSettingsError, match="avatar_type_invalid"):
        _normalize_avatar(b"")
    with pytest.raises(AccountSettingsError, match="avatar_size_invalid"):
        _normalize_avatar(b"x" * (MAX_AVATAR_BYTES + 1))


def test_avatar_upload_uses_bytes_not_reported_mime_or_filename(monkeypatch):
    from cr_api import account_routes

    captured = {}
    jpeg = _image_bytes("JPEG")

    def save(_engine, _identity, content, *, expected_revision=None):
        normalized = _normalize_avatar(content)
        captured["content"] = normalized
        return {
            "display_name": "测试用户",
            "has_avatar": True,
            "email": None,
            "pending_email": None,
            "email_verification_pending": False,
            "revision": 1,
            "updated_at": None,
        }

    monkeypatch.setattr(account_routes, "save_account_avatar", save)
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            "/v1/settings/account/avatar",
            headers=LOCAL_HEADERS,
            files={"file": ("photo.txt", jpeg, "text/plain")},
        )
    assert response.status_code == 200
    assert response.json()["has_avatar"] is True
    assert captured["content"].startswith(b"\xff\xd8\xff")


def test_avatar_upload_returns_specific_invalid_image_and_size_errors(monkeypatch):
    from cr_api import account_routes

    def save(_engine, _identity, content, *, expected_revision=None):
        _normalize_avatar(content)
        return {
            "display_name": "测试用户",
            "has_avatar": True,
            "email": None,
            "pending_email": None,
            "email_verification_pending": False,
            "revision": 1,
            "updated_at": None,
        }

    monkeypatch.setattr(account_routes, "save_account_avatar", save)
    with TestClient(create_app(research_settings())) as client:
        invalid = client.post(
            "/v1/settings/account/avatar",
            headers=LOCAL_HEADERS,
            files={"file": ("photo.jpg", b"not an image", "image/jpeg")},
        )
        oversized = client.post(
            "/v1/settings/account/avatar",
            headers=LOCAL_HEADERS,
            files={
                "file": (
                    "photo.jpg",
                    b"x" * (MAX_AVATAR_BYTES + 1),
                    "image/jpeg",
                )
            },
        )
    assert invalid.status_code == 422
    assert "无法识别为图片" in invalid.json()["error"]["message"]
    assert oversized.status_code == 413
    assert "头像文件过大" in oversized.json()["error"]["message"]


def test_email_change_is_unavailable_and_password_must_be_strong():
    settings = Settings(
        _env_file=None,
        database_url="postgresql://synthetic.invalid/cr",
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    assert email_service_configured(settings) is False
    assert RequestEmailChange(email="Person@Example.COM").email == "Person@example.com"
    assert (
        ChangePassword(current_password="old-value", new_password="New-Password-2026!").new_password
        == "New-Password-2026!"
    )
    with pytest.raises(ValidationError):
        ChangePassword(current_password="old-value", new_password="only-lowercase-123")
    assert account_settings_capabilities(settings) == {
        "email_verification_available": False,
        "password_change_mode": "local",
        "password_change_available": True,
    }


def test_account_settings_view_exposes_verification_and_password_capabilities(monkeypatch):
    from cr_api import account_routes

    monkeypatch.setattr(
        account_routes,
        "get_account_settings",
        lambda *_args: {
            "display_name": "测试用户",
            "email": None,
            "pending_email": None,
            "email_verification_pending": False,
            "has_avatar": False,
            "revision": 0,
            "updated_at": None,
        },
    )
    settings = research_settings()
    with TestClient(create_app(settings)) as client:
        body = client.get("/v1/settings/account", headers=LOCAL_HEADERS).json()
    assert body["email_verification_available"] is False
    assert body["password_change_mode"] == "local"
    assert body["password_change_available"] is True


@pytest.mark.parametrize("session_available", [True, False])
def test_remembered_password_change_keeps_the_route_cookie(monkeypatch, session_available):
    from uuid import UUID

    from cr_api import account_routes, main
    from cr_api.auth_sessions import AuthSession, AuthSessions
    from cr_core.tenancy import WorkspaceContext

    identity = WorkspaceContext(UUID(int=1), UUID(int=2))
    session = AuthSession(identity, remember_me=True, auth_version=1, username="synthetic")
    monkeypatch.setattr(main, "load_or_create_local_auth_secret", lambda _: b"synthetic" * 4)
    monkeypatch.setattr(AuthSessions, "get_session", AsyncMock(return_value=session))
    monkeypatch.setattr(AuthSessions, "revoke_session", AsyncMock())
    open_session = AsyncMock(return_value="n" * 43)
    if not session_available:
        open_session.side_effect = RedisError("unavailable")
    monkeypatch.setattr(AuthSessions, "open_session", open_session)
    record = SimpleNamespace(active=True, auth_version=1, password_hash="synthetic")
    monkeypatch.setattr(account_routes, "read_local_auth", lambda *_args: record)
    monkeypatch.setattr(account_routes, "verify_password", lambda *_args: True)
    monkeypatch.setattr(account_routes, "change_local_password", lambda *_args: ("updated", 2))
    monkeypatch.setattr(account_routes, "get_account_settings", lambda *_args: {})
    with TestClient(create_app(research_settings())) as client:
        response = client.post(
            "/v1/settings/account/password",
            headers=LOCAL_HEADERS,
            json={"current_password": "old-value", "new_password": "New-Password-2026!"},
        )
    assert response.status_code == 200
    assert response.json()["session_created"] is session_available
    assert open_session.await_args.kwargs["auth_version"] == 2
    (cookie,) = response.headers.get_list("set-cookie")
    assert "t" * 43 not in cookie
    assert ("n" * 43 in cookie) if session_available else ("Max-Age=0" in cookie)

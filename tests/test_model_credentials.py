import base64
from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.config import Settings
from cr_core.model_credentials import (
    ModelCredentialError,
    _master_key,
    delete_model_credential,
    load_model_credential,
    model_credential_status,
    save_model_credential,
    validate_model_api_key,
)
from cr_core.personal_deletion import erase_personal_data, preview_personal_deletion
from cr_core.research.generation import GenerationError
from cr_core.research.model_v2_runtime import _generation_config, _identity_model_api_key
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from test_database import db as db
from test_roles import new_identity

pytestmark = pytest.mark.integration

_MASTER_KEY = base64.urlsafe_b64encode(b"m" * 32).decode("ascii")
_OTHER_MASTER_KEY = base64.urlsafe_b64encode(b"n" * 32).decode("ascii")
_SYNTHETIC_KEY = "sk-synthetic-personal-key-0123456789"


def _settings(db, *, master_key=_MASTER_KEY, provider="qiniu", identity=None):
    identity = identity or db.a
    return Settings(
        _env_file=None,
        environment="local",
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        research_workspace_id=str(identity.w),
        research_actor_id=str(identity.u),
        model_credential_key=master_key,
        chat_provider=provider,
    )


def _headers():
    return {
        "Origin": "http://127.0.0.1:3000",
        "Sec-Fetch-Site": "same-site",
        "Host": "127.0.0.1:8000",
    }


@pytest.mark.parametrize(
    "value",
    ["", "short", "has space value", "line\nbreak-value", "x" * 513],
)
def test_model_key_format_rejects_unsafe_or_unbounded_values(value):
    with pytest.raises(ModelCredentialError, match="model_api_key_invalid"):
        validate_model_api_key(value)


def test_master_key_accepts_unpadded_urlsafe_base64():
    settings = Settings(
        _env_file=None,
        database_url="postgresql://synthetic.invalid/cr",
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        model_credential_key=_MASTER_KEY.rstrip("="),
    )
    assert _master_key(settings) == b"m" * 32


def test_credentials_are_encrypted_owner_scoped_and_erasable(db, monkeypatch):
    monkeypatch.delenv("chat_api_key", raising=False)
    owner = new_identity(db)
    other = new_identity(db)
    settings = _settings(db)

    assert model_credential_status(db.app, owner, settings)["source"] == "missing"
    saved = save_model_credential(db.app, owner, settings, _SYNTHETIC_KEY)
    assert saved["configured"] is True
    assert saved["source"] == "user"
    assert _SYNTHETIC_KEY not in str(saved)
    assert load_model_credential(db.app, owner, settings, "qiniu") == _SYNTHETIC_KEY
    assert load_model_credential(db.app, other, settings, "qiniu") is None
    assert model_credential_status(db.app, other, settings)["source"] == "missing"

    with db.owner.begin() as connection:
        ciphertext = connection.scalar(
            text(
                "SELECT ciphertext FROM user_model_credentials "
                "WHERE workspace_id=:workspace AND owner_id=:owner"
            ),
            {"workspace": owner.workspace_id, "owner": owner.actor_id},
        )
    assert ciphertext != _SYNTHETIC_KEY
    assert _SYNTHETIC_KEY not in ciphertext
    with pytest.raises(ModelCredentialError, match="model_credential_unreadable"):
        load_model_credential(
            db.app,
            owner,
            _settings(db, master_key=_OTHER_MASTER_KEY),
            "qiniu",
        )

    other_key = "sk-synthetic-other-owner-key-9876543210"
    save_model_credential(db.app, other, settings, other_key)
    assert load_model_credential(db.app, owner, settings, "qiniu") == _SYNTHETIC_KEY
    assert load_model_credential(db.app, other, settings, "qiniu") == other_key
    assert delete_model_credential(db.app, owner, settings)["source"] == "missing"
    assert load_model_credential(db.app, owner, settings, "qiniu") is None
    assert load_model_credential(db.app, other, settings, "qiniu") == other_key

    settings.chat_api_key = SecretStr("environment-fallback-key")
    assert model_credential_status(db.app, owner, settings)["source"] == "environment"

    assert preview_personal_deletion(db.app, other)["counts"]["model_credentials"] == 1
    erase_personal_data(db.app, other, uuid4())
    assert preview_personal_deletion(db.app, other)["counts"]["model_credentials"] == 0
    assert model_credential_status(db.app, other, settings)["source"] == "environment"


def test_model_credential_api_never_returns_the_secret_and_requires_write_origin(
    db, monkeypatch, authenticate_as
):
    monkeypatch.delenv("chat_api_key", raising=False)
    settings = _settings(db)
    headers = {**_headers(), **authenticate_as(db.a.context)}
    with TestClient(create_app(settings)) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        access = client.get("/v1/admin/access", headers=headers)
        assert access.status_code == 200
        assert access.json()["workspace_name"] == "synthetic"
        assert access.json()["role"] == "owner"

        rejected = client.put(
            "/v1/settings/model-credential",
            json={"api_key": _SYNTHETIC_KEY},
            headers={"Host": "127.0.0.1:8000"},
        )
        assert rejected.status_code == 403

        saved = client.put(
            "/v1/settings/model-credential",
            json={"api_key": _SYNTHETIC_KEY},
            headers=headers,
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["configured"] is True
        assert saved.json()["source"] == "user"
        assert _SYNTHETIC_KEY not in saved.text

        bad = client.put(
            "/v1/settings/model-credential",
            json={"api_key": "sk-sensitive-value-with-newline\n"},
            headers=headers,
        )
        assert bad.status_code == 422
        assert "sk-sensitive-value" not in bad.text

        read = client.get("/v1/settings/model-credential", headers=headers)
        assert read.status_code == 200
        assert read.json()["source"] == "user"
        assert _SYNTHETIC_KEY not in read.text
        assert load_model_credential(db.app, db.a.context, settings, "qiniu") == _SYNTHETIC_KEY

        removed = client.delete("/v1/settings/model-credential", headers=headers)
        assert removed.status_code == 200
        assert removed.json()["source"] == "missing"
        assert load_model_credential(db.app, db.a.context, settings, "qiniu") is None


def test_runtime_prefers_the_users_encrypted_key_and_rejects_an_unreadable_one(db, monkeypatch):
    monkeypatch.delenv("chat_api_key", raising=False)
    owner = new_identity(db)
    settings = _settings(db)
    save_model_credential(db.app, owner, settings, _SYNTHETIC_KEY)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)

    loaded = _identity_model_api_key(db.app, owner, "qiniu")
    assert loaded.get_secret_value() == _SYNTHETIC_KEY
    config = {
        "allow_network": True,
        "provider": "qiniu",
        "model": "deepseek/deepseek-v4.1-flash-1017",
        "max_tokens": 128,
        "max_request_bytes": 4096,
        "max_response_bytes": 131072,
        "max_evidence": 10,
        "max_evidence_bytes": 16000,
        "max_total_evidence_bytes": 48000,
        "connect_timeout_ms": 5000,
        "io_timeout_ms": 10000,
        "total_timeout_ms": 30000,
    }
    settings.chat_api_key = SecretStr("environment-fallback-key")
    assert _generation_config(config).api_key.get_secret_value() == "environment-fallback-key"
    assert _generation_config(config, api_key=loaded).api_key.get_secret_value() == _SYNTHETIC_KEY

    wrong = _settings(db, master_key=_OTHER_MASTER_KEY)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: wrong)
    with pytest.raises(GenerationError, match="model_key_invalid") as error:
        _identity_model_api_key(db.app, owner, "qiniu")
    assert error.value.outcome == "not_sent"

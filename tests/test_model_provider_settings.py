import json
import socket
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.model_credentials import model_api_key_masked
from cr_core.model_provider_probe import ModelProviderProbeError, validate_provider_base_url
from cr_core.model_provider_settings import SaveModelProvider
from cr_core.research.model_v2_runtime import _generation_config
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_api import research_settings

LOCAL_HEADERS = {
    "Origin": "http://127.0.0.1:3000",
    "Sec-Fetch-Site": "same-site",
    "Host": "127.0.0.1:8000",
    "Cookie": "cr-session=" + "t" * 43,
}


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "https://user:secret@example.com/v1",
        "https://example.com/v1?target=http://127.0.0.1",
        "http://127.0.0.1:8000/v1",
        "http://[::1]/v1",
    ],
)
def test_provider_url_rejects_non_http_credentials_and_local_targets(url):
    with pytest.raises(ModelProviderProbeError):
        validate_provider_base_url(url, resolve_dns=False)


def test_provider_url_rejects_a_hostname_resolving_to_private_addresses(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 443))],
    )
    with pytest.raises(ModelProviderProbeError, match="model_base_url_blocked"):
        validate_provider_base_url("https://models.example.com/v1")


def test_openai_compatible_root_url_is_normalized_to_the_v1_base():
    assert (
        validate_provider_base_url("https://models.example.com", resolve_dns=False)
        == "https://models.example.com/v1"
    )
    assert (
        validate_provider_base_url("https://models.example.com/v1", resolve_dns=False)
        == "https://models.example.com/v1"
    )


def test_provider_key_can_be_blank_to_keep_the_stored_secret_and_is_always_masked():
    payload = SaveModelProvider(enabled=True, api_key="", active_model="example-model")
    assert payload.api_key.get_secret_value() == ""
    assert model_api_key_masked("sk-example-1234567890") == "sk-••••7890"
    assert model_api_key_masked("short") == "••••••••"


def test_byok_generation_uses_the_selected_model_and_endpoint_behind_the_reviewed_route():
    config = {
        "allow_network": True,
        "provider": "custom",
        "model": "byok-openai-compatible",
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
    built = _generation_config(
        config,
        api_key=SecretStr("sk-synthetic-byok-key"),
        runtime_target={
            "base_url": "https://8.8.8.8/v1",
            "model": "selected-model",
        },
    )
    assert built.model == "selected-model"
    assert built.route_model == "byok-openai-compatible"
    assert built.endpoint_url == "https://8.8.8.8/v1/chat/completions"
    assert "thinking" not in built.tool_options()
    root = _generation_config(
        config,
        api_key=SecretStr("sk-synthetic-byok-key"),
        runtime_target={
            "base_url": "https://8.8.8.8",
            "model": "selected-model",
        },
    )
    assert root.endpoint_url == "https://8.8.8.8/v1/chat/completions"


def test_platform_provider_is_enabled_when_it_is_the_active_fallback(monkeypatch):
    import cr_core.model_provider_settings as module
    import cr_core.model_provider_store as store

    class EmptyRows:
        def mappings(self):
            return self

        def all(self):
            return []

    class EmptySession:
        def execute(self, *_args, **_kwargs):
            return EmptyRows()

    @contextmanager
    def fake_session(*_args, **_kwargs):
        yield EmptySession()

    monkeypatch.setattr(module, "workspace_session", fake_session)
    monkeypatch.setattr(store, "workspace_session", fake_session)
    monkeypatch.setattr(module, "_environment_key", lambda *_args: None)

    view = module.get_model_providers(object(), WorkspaceContext(uuid4(), uuid4()), object())
    platform = next(item for item in view["providers"] if item["provider"] == "platform")
    assert view["active_provider"] == "platform"
    assert platform["enabled"] is True
    assert all(not item["enabled"] for item in view["providers"] if item["provider"] != "platform")


def test_model_provider_validation_errors_are_readable_chinese():
    body = {
        "enabled": True,
        "base_url": "https://8.8.8.8/v1",
        "models": ["gpt-5.6-sol"],
        "active_model": "gpt-6-astra",
        "expected_revision": 0,
    }
    with TestClient(create_app(research_settings())) as client:
        response = client.put(
            "/v1/settings/model-providers/custom", json=body, headers=LOCAL_HEADERS
        )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "MODEL_PROVIDER_INVALID"
    assert "当前模型必须位于模型列表中" in error["message"]


def test_saving_an_enabled_custom_provider_without_a_selected_model_discovers_models(
    monkeypatch,
):
    import cr_core.model_provider_probe as probe_module
    import cr_core.model_provider_settings as module
    import cr_core.model_provider_store as store

    class Result:
        def __init__(self, row=None):
            self.row = row

        def mappings(self):
            return self

        def all(self):
            return []

        def one_or_none(self):
            return self.row

        def one(self):
            return self.row

    class Session:
        def execute(self, statement, params=None):
            sql = str(statement)
            if "FULL JOIN user_model_credentials" in sql:
                return Result()
            if "SELECT revision" in sql:
                return Result()
            if "INSERT INTO user_model_provider_settings" in sql:
                return Result(
                    {
                        "provider": "custom",
                        "enabled": True,
                        "base_url": params["base_url"],
                        "models": json.loads(params["models"]),
                        "active_model": params["active_model"],
                        "revision": 1,
                        "updated_at": datetime.now(timezone.utc),
                    }
                )
            return Result()

    @contextmanager
    def fake_session(*_args, **_kwargs):
        yield Session()

    monkeypatch.setattr(module, "workspace_session", fake_session)
    monkeypatch.setattr(store, "workspace_session", fake_session)
    monkeypatch.setattr(module, "save_provider_credential_in_session", lambda *_args: None)
    monkeypatch.setattr(
        probe_module,
        "list_model_provider_models",
        lambda *_args: ["model-a", "model-b"],
    )

    saved = module.save_model_provider(
        object(),
        WorkspaceContext(uuid4(), uuid4()),
        object(),
        "custom",
        SaveModelProvider(
            enabled=True,
            base_url="https://8.8.8.8/v1/",
            api_key=SecretStr("sk-synthetic-provider-key"),
            expected_revision=0,
        ),
    )
    assert saved["base_url"] == "https://8.8.8.8/v1"
    assert saved["models"] == ["model-a", "model-b"]
    assert saved["active_model"] == "model-a"
    assert saved["enabled"] is True


def test_provider_url_preserves_public_ipv6_host_and_port():
    url = "https://[2606:4700:4700::1111]:8443/v1"
    assert validate_provider_base_url(url, resolve_dns=False) == url

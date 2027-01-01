"""Synthetic contract tests for configuration-driven remote embeddings; no network by default."""

import json
import os

import httpx
import pytest
from cr_core.sources.embedding import (
    REMOTE_PRESETS,
    LocalEmbedding,
    RemoteEmbedding,
    create_embedding_backend,
    embed_bundle,
    embed_query,
    model_config_id,
)
from cr_core.sources.snapshot import SourceError
from test_source_publication import artifact as artifact

KEY = "synthetic-key-for-tests"
PROVIDERS = sorted(REMOTE_PRESETS)
ENV_NAMES = (
    "embedding_provider",
    "embedding_api_key",
    "embedding_proxy",
    "embedding_model",
    "embedding_dimension",
    "embedding_base_url",
    "research_model_dir",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "")


def unit(dimension, index=0):
    result = [0.0] * dimension
    result[index] = 1.0
    return result


def response(count, dimension, *, vectors=None, status=200, raw=None):
    if status != 200:
        return httpx.Response(status, json={"code": 20015, "message": "secret-body"})
    if raw is not None:
        return httpx.Response(200, content=raw)
    if vectors is None:
        vectors = [unit(dimension, i) for i in range(count)]
    return httpx.Response(
        200,
        content=json.dumps(
            {"data": [{"index": i, "embedding": value} for i, value in enumerate(vectors)]}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )


def capture(monkeypatch, dimension):
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return response(len(kwargs["json"]["input"]), dimension)

    monkeypatch.setattr("cr_core.sources.embedding.httpx.post", post)
    return calls


def test_remote_providers_are_the_named_presets():
    assert PROVIDERS == ["jina", "openai"]
    for provider in PROVIDERS:
        assert REMOTE_PRESETS[provider].endpoint.startswith("https://")


@pytest.mark.parametrize("provider", PROVIDERS)
def test_config_reflects_preset(provider):
    preset = REMOTE_PRESETS[provider]
    backend = RemoteEmbedding(provider, KEY)
    assert backend.dimension == backend.config["dimension"] == preset.dimension
    assert backend.config["name"] == preset.model
    assert backend.config["provider"] == provider
    assert model_config_id(backend.config).startswith("embedding-v1:")
    assert backend.token_count("中文") == 2
    assert backend.token_count("abcd") == 1


def test_model_or_dimension_change_registers_a_new_identity():
    ids = {
        model_config_id(RemoteEmbedding("jina", KEY, **overrides).config)
        for overrides in ({}, {"model": "jina-embeddings-v3"}, {"dimension": 512})
    }
    assert len(ids) == 3


def test_jina_request_shape_and_asymmetric_tasks(monkeypatch):
    backend = RemoteEmbedding("jina", KEY)
    calls = capture(monkeypatch, backend.dimension)
    backend.embed_many(["passage one", "passage two"])
    backend.embed_query("query")
    passage, query = calls[0][1]["json"], calls[1][1]["json"]
    assert calls[0][0] == "https://api.jina.ai/v1/embeddings"
    assert passage["model"] == "jina-embeddings-v5-text-small"
    assert passage["task"] == "retrieval.passage" and query["task"] == "retrieval.query"
    for payload in (passage, query):
        assert payload["dimensions"] == 1024
        assert payload["normalized"] is True and payload["truncate"] is False
        assert payload["embedding_type"] == "float"
    assert calls[0][1]["headers"]["Authorization"] == "Bearer " + KEY
    assert calls[0][1]["trust_env"] is False and calls[0][1]["proxy"] is None
    assert backend.config["query_params"]["task"] == "retrieval.query"


def test_environment_overrides_model_dimension_and_base_url(monkeypatch):
    monkeypatch.setenv("embedding_api_key", KEY)
    monkeypatch.setenv("embedding_provider", "jina")
    monkeypatch.setenv("embedding_model", "jina-embeddings-v3")
    monkeypatch.setenv("embedding_dimension", "512")
    monkeypatch.setenv("embedding_base_url", "https://embeddings.example.invalid/v1")
    backend = create_embedding_backend()
    calls = capture(monkeypatch, 512)
    assert len(backend.embed("x")) == 512
    url, kwargs = calls[0]
    assert url == "https://embeddings.example.invalid/v1/embeddings"
    assert kwargs["json"]["model"] == "jina-embeddings-v3"
    assert kwargs["json"]["dimensions"] == 512
    assert backend.config["dimension"] == 512


@pytest.mark.parametrize("value", ["0", "16001", "-1", "abc", "1.5"])
def test_invalid_dimension_override_is_rejected(monkeypatch, value):
    monkeypatch.setenv("embedding_api_key", KEY)
    monkeypatch.setenv("embedding_dimension", value)
    with pytest.raises(SourceError, match="^embedding_dimension_invalid$"):
        create_embedding_backend("jina")


def test_credential_is_read_from_embedding_api_key(monkeypatch):
    monkeypatch.setenv("embedding_api_key", KEY)
    backend = RemoteEmbedding("jina")
    calls = capture(monkeypatch, backend.dimension)
    backend.embed("x")
    assert calls[0][1]["headers"]["Authorization"] == "Bearer " + KEY


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("endpoint", "http://insecure.invalid", "embedding_endpoint_invalid"),
        ("proxy", "socks5://127.0.0.1:1", "embedding_proxy_invalid"),
        ("model", "bad\nmodel", "embedding_model_invalid"),
    ],
)
def test_unsafe_overrides_are_rejected(field, value, code):
    with pytest.raises(SourceError, match=f"^{code}$"):
        RemoteEmbedding("jina", KEY, **{field: value})


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("shape", ["empty", "extra", "short", "zero", "nan", "text"])
def test_invalid_response_is_rejected_without_echo(monkeypatch, provider, shape):
    dimension = REMOTE_PRESETS[provider].dimension
    vectors = {
        "empty": [],
        "extra": [unit(dimension), unit(dimension)],
        "short": [[1.0] * (dimension - 1)],
        "zero": [[0.0] * dimension],
        "nan": [[float("nan")] * dimension],
        "text": [["x"] * dimension],
    }[shape]
    monkeypatch.setattr(
        "cr_core.sources.embedding.httpx.post",
        lambda *a, **k: response(1, dimension, vectors=vectors),
    )
    with pytest.raises(SourceError, match="^embedding_api_invalid_response$") as caught:
        RemoteEmbedding(provider, KEY, dimension=dimension)._post(["x"])
    assert "secret-body" not in str(caught.value)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_unconfigured_dimension_is_resolved_from_first_response(monkeypatch, provider):
    backend = RemoteEmbedding(provider, KEY)
    resolved = 256
    capture(monkeypatch, resolved)
    assert backend.embed("x")
    assert backend.dimension == backend.config["dimension"] == resolved


def test_non_json_success_and_out_of_order_index_rejected(monkeypatch):
    backend = RemoteEmbedding("jina", KEY)
    monkeypatch.setattr(
        "cr_core.sources.embedding.httpx.post",
        lambda *a, **k: response(0, 0, raw=b"secret-body"),
    )
    with pytest.raises(SourceError, match="^embedding_api_invalid_response$"):
        backend._post(["x"])
    swapped = {
        "data": [
            {"index": 1, "embedding": unit(backend.dimension)},
            {"index": 0, "embedding": unit(backend.dimension)},
        ]
    }
    monkeypatch.setattr(
        "cr_core.sources.embedding.httpx.post", lambda *a, **k: httpx.Response(200, json=swapped)
    )
    with pytest.raises(SourceError, match="^embedding_api_invalid_response$"):
        backend._post(["a", "b"])


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize(
    ("status", "code", "retried"),
    [
        (429, "embedding_rate_limited", True),
        (500, "embedding_api_unavailable", True),
        (400, "embedding_api_rejected", False),
        (401, "embedding_api_rejected", False),
    ],
)
def test_http_error_classification_and_bounded_retry(monkeypatch, provider, status, code, retried):
    calls, sleeps = [], []

    def post(*args, **kwargs):
        calls.append(1)
        return response(0, 0, status=status)

    monkeypatch.setattr("cr_core.sources.embedding.httpx.post", post)
    backend = RemoteEmbedding(provider, KEY, sleep=sleeps.append)
    with pytest.raises(SourceError, match=code):
        backend._post(["x"])
    attempts = REMOTE_PRESETS[provider].max_attempts if retried else 1
    assert len(calls) == attempts
    assert sleeps == list(REMOTE_PRESETS[provider].retry_delays[: attempts - 1])


def test_network_failure_is_bounded_and_sanitized(monkeypatch):
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        raise httpx.ConnectError("synthetic connect detail")

    monkeypatch.setattr("cr_core.sources.embedding.httpx.post", post)
    backend = RemoteEmbedding("jina", KEY, sleep=lambda _: None)
    with pytest.raises(SourceError, match="^embedding_api_unavailable$") as caught:
        backend.embed("synthetic")
    assert len(calls) == REMOTE_PRESETS["jina"].max_attempts
    assert KEY not in str(caught.value)


def test_missing_credentials_and_input_limits():
    with pytest.raises(SourceError, match="^embedding_credentials_missing$"):
        RemoteEmbedding("jina")
    with pytest.raises(SourceError, match="^embedding_credentials_missing$"):
        RemoteEmbedding("jina", "")
    with pytest.raises(SourceError, match="^embedding_provider_invalid$"):
        RemoteEmbedding("unknown", KEY)
    backend = RemoteEmbedding("jina", KEY)
    with pytest.raises(SourceError, match="^embedding_input_too_long_or_empty$"):
        backend.embed("")
    with pytest.raises(SourceError, match="^embedding_input_too_long_or_empty$"):
        backend.embed("x" * (backend.max_tokens * 4 + 1))


def test_provider_selection(monkeypatch, tmp_path):
    with pytest.raises(SourceError, match="^model_unavailable$"):
        create_embedding_backend()
    monkeypatch.setenv("embedding_api_key", KEY)
    for selected in (create_embedding_backend(), create_embedding_backend("jina")):
        assert isinstance(selected, RemoteEmbedding) and selected.provider == "jina"
    # An explicit local model directory wins over the default remote provider.
    with pytest.raises(SourceError, match="^embedding_model_missing$"):
        create_embedding_backend(model_dir=tmp_path)
    monkeypatch.setenv("embedding_api_key", "")
    monkeypatch.setenv("research_model_dir", str(tmp_path))
    with pytest.raises(SourceError, match="^embedding_model_missing$"):
        create_embedding_backend()
    for removed in ("siliconflow", "auto", "other"):
        with pytest.raises(SourceError, match="^embedding_provider_invalid$"):
            create_embedding_backend(removed)
    with pytest.raises(SourceError, match="^embedding_model_missing$"):
        create_embedding_backend("local", model_dir=tmp_path)
    monkeypatch.setenv("research_model_dir", "")
    with pytest.raises(SourceError, match="^embedding_model_missing$"):
        create_embedding_backend("local")
    monkeypatch.setenv("embedding_provider", "jina")
    with pytest.raises(SourceError, match="^embedding_credentials_missing$"):
        create_embedding_backend()


def test_local_backend_dimension_contract_is_unchanged():
    assert LocalEmbedding.dimension == 384
    assert LocalEmbedding.max_tokens == 128


@pytest.mark.parametrize("provider", PROVIDERS)
def test_remote_bundle_windows_and_query(monkeypatch, artifact, provider):
    backend = RemoteEmbedding(provider, KEY)
    calls = capture(monkeypatch, backend.dimension)
    _, snapshot, bundle = artifact("中文合成资料😀\r\n" * 900, max_chars=1600)
    embedded = embed_bundle(snapshot, bundle, backend)
    assert embedded and all(len(item.vector) == backend.dimension for item in embedded)
    assert "".join(w.text for item in embedded for w in item.windows) == "".join(
        c.text for c in bundle.chunks if c.text and not c.text.isspace()
    )
    inputs = [text for _, kwargs in calls for text in kwargs["json"]["input"]]
    assert all(backend.token_count(text) <= backend.max_tokens for text in inputs)
    assert len(embed_query("合成查询", backend)) == backend.dimension


def test_remote_query_is_still_character_bounded():
    with pytest.raises(SourceError, match="^invalid_embedding_query$"):
        embed_query("x" * 513, RemoteEmbedding("jina", KEY))


@pytest.mark.skipif(
    os.getenv("run_embedding_live") != "1",
    reason="set run_embedding_live=1 with real credentials to call the provider",
)
def test_live_provider_round_trip():
    live_key = os.environ.get("LIVE_EMBEDDING_API_KEY")
    provider = os.environ.get("LIVE_EMBEDDING_PROVIDER", "jina")
    backend = RemoteEmbedding(
        provider, live_key, proxy=os.environ.get("LIVE_EMBEDDING_PROXY") or None
    )
    passages = backend.embed_many(["PostgreSQL 向量检索", "今天天气晴朗"])
    query = backend.embed_query("pgvector 相似度搜索")
    scores = [sum(q * p for q, p in zip(query, passage, strict=True)) for passage in passages]
    assert all(len(vector) == backend.dimension for vector in [*passages, query])
    assert scores[0] > scores[1]


@pytest.mark.parametrize("suffix", ["/v1", "/v1/", "/v1/embeddings"])
def test_worker_reads_dotenv_without_export_or_endpoint_duplication(monkeypatch, tmp_path, suffix):
    from cr_core.config import EmbeddingSettings

    monkeypatch.chdir(tmp_path)
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text(
        f"embedding_provider=openai\nembedding_base_url=https://api.jina.ai{suffix}\n"
        f"embedding_api_key={KEY}\nembedding_model=jina-embeddings-v5-text-small\n",
        encoding="utf-8",
    )
    assert KEY not in repr(EmbeddingSettings())
    backend = create_embedding_backend()
    calls = capture(monkeypatch, 1024)
    assert len(backend.embed("sample")) == 1024
    url, kwargs = calls[0]
    assert url == "https://api.jina.ai/v1/embeddings"
    assert kwargs["headers"]["Authorization"] == "Bearer " + KEY
    assert kwargs["json"]["model"] == "jina-embeddings-v5-text-small"
    assert "embedding_api_key" not in os.environ
    monkeypatch.setenv("embedding_model", "override")
    assert create_embedding_backend().model == "override"
    monkeypatch.setenv("embedding_api_key", "")
    with pytest.raises(SourceError, match="embedding_credentials_missing"):
        create_embedding_backend()
    with pytest.raises(SourceError, match="embedding_model_missing"):
        create_embedding_backend(model_dir=tmp_path)


def test_invalid_first_response_does_not_bind_dimension(monkeypatch):
    backend = RemoteEmbedding("openai", KEY)
    monkeypatch.setattr(
        "cr_core.sources.embedding.httpx.post", lambda *a, **k: response(1, 3, vectors=[[0, 0, 0]])
    )
    with pytest.raises(SourceError, match="embedding_api_invalid_response"):
        backend.embed("first")
    assert backend.needs_dimension
    capture(monkeypatch, 6)
    assert len(backend.embed("second")) == backend.dimension == 6


@pytest.mark.parametrize(
    "url",
    [
        "https://user:secret@example.test/v1",
        "https://example.test/v1?token=bad",
        "https://example.test:bad/v1",
    ],
)
def test_embedding_configuration_does_not_store_credentials_in_endpoint(monkeypatch, url):
    monkeypatch.setenv("embedding_base_url", url)
    monkeypatch.setenv("embedding_api_key", KEY)
    with pytest.raises(SourceError, match="^embedding_endpoint_invalid$"):
        create_embedding_backend()


@pytest.mark.parametrize(
    ("provider", "key", "expected"),
    [("openai", "", "missing"), ("unsupported", KEY, "invalid"), ("local", "", "missing")],
)
def test_retrieval_status_uses_worker_validation_and_omits_credentials(provider, key, expected):
    from cr_core.config import EmbeddingSettings
    from cr_core.sources.embedding import embedding_summary

    settings = EmbeddingSettings(_env_file=None, embedding_provider=provider, embedding_api_key=key)
    assert embedding_summary(settings) == {"status": expected, "model": None}


@pytest.mark.parametrize("proxy", ["", "system", "http://127.0.0.1:9001"])
def test_embedding_proxy_only_changes_transport(monkeypatch, proxy):
    monkeypatch.setattr("cr_core.sources.embedding._windows_proxy_fallback", lambda _: None)
    monkeypatch.setenv("embedding_provider", "openai")
    monkeypatch.setenv("embedding_api_key", KEY)
    monkeypatch.setenv("embedding_proxy", proxy)
    calls = capture(monkeypatch, 256)
    backend = create_embedding_backend()
    backend.embed("fixture")
    _, request = calls[0]
    assert request["trust_env"] is (proxy == "system")
    assert request["proxy"] == (proxy if proxy.startswith("http") else None)
    assert backend.config == RemoteEmbedding("openai", KEY, dimension=256).config


@pytest.mark.parametrize("proxy", ["http://", "system-wide", "https://localhost:invalid"])
def test_invalid_embedding_proxy_fails_before_sending(monkeypatch, proxy):
    monkeypatch.setenv("embedding_api_key", KEY)
    monkeypatch.setenv("embedding_proxy", proxy)
    with pytest.raises(SourceError, match="^embedding_proxy_invalid$"):
        create_embedding_backend()


@pytest.mark.parametrize(
    "environment, bypass, expected",
    [
        ({"embedding": "system"}, False, "http://proxy.example.org:8080"),
        ({"live_embedding": "system"}, False, "http://proxy.example.org:8080"),
        ({"embedding": "system", "https": "http://env.example.org"}, False, None),
        ({"embedding": "system", "no": "api.jina.ai"}, False, None),
        ({"embedding": "system"}, True, None),
        ({}, False, None),
    ],
)
def test_windows_system_proxy_is_not_hidden_by_embedding_environment(
    monkeypatch, environment, bypass, expected
):
    from urllib import request

    monkeypatch.setattr(request, "getproxies_environment", lambda: environment)
    monkeypatch.setattr(
        request,
        "getproxies_registry",
        lambda: {"https": "http://proxy.example.org:8080"},
        raising=False,
    )
    monkeypatch.setattr(request, "proxy_bypass_registry", lambda host: bypass, raising=False)
    calls = capture(monkeypatch, 256)
    backend = RemoteEmbedding(
        "openai", KEY, endpoint="https://api.jina.ai/v1/embeddings", proxy="system"
    )
    backend.embed("fixture")
    assert calls[0][1]["proxy"] == expected
